"""RigorousView — Phase 5: Rg computation + auto-start optimization + live 4-panel monitor.

Receives an already-upgraded Decomposition from UpgradedView (Phase 4).
Transitions: computing Rg → scoring → running → done.
"""
import os
import gc
import traceback
import threading
import time
import tkinter as tk
from tkinter import ttk

from molass_gui.model_names import model_display_name
from molass_gui.params_dialog import show_parameters_lazy
from molass_gui.plot_components_dialog import show_plot_components_lazy
from molass_gui.kratky_shape_match_dialog import show_kratky_shape_match_lazy
from molass_gui.homogeneity_dialog import show_homogeneity_lazy
from molass_gui.continuity_dialog import show_continuity_lazy
from molass_gui.mass_dialog import show_mass_lazy
from molass_gui.denss_view import show_denss_lazy
from molass_gui.ranks_dialog import show_set_ranks_lazy
from molass_gui.window_tree import register_window_cleanup, register_close_guard
from molass_gui.trimming_info import fmt_fronting
from molass_gui import busy, diagnostics, fork_dialog, fork_logic, notices

_NUM_JOBS_DEFAULT = 10  # matches upgraded_view.py's New Analysis default


def _write_launch_breadcrumb(analysis_folder, method):
    """Append one line to ~/.molass/gui_launches.log before optimize_rigorously() starts.

    If the process then dies hard (e.g. Tcl_AsyncDelete) before the library writes its own
    RUN_MANIFEST.json / runs.jsonl entry, this still shows that a launch was attempted
    (molass-gui#9). Kept outside the analysis folder so it cannot interfere with the
    library's folder handling. Never raises.
    """
    try:
        import datetime
        folder = os.path.join(os.path.expanduser("~"), ".molass")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "gui_launches.log"), "a", encoding="utf-8") as f:
            f.write("%s pid=%d method=%s folder=%s\n"
                    % (datetime.datetime.now().isoformat(timespec="seconds"), os.getpid(), method, analysis_folder))
    except Exception:
        pass


def _count_jobs(analysis_folder):
    """Number of job folders (``optimized/jobs/000``, ...) of an analysis folder; 0 if there is none."""
    jobs = os.path.join(analysis_folder, "optimized", "jobs")
    try:
        return sum(1 for name in os.listdir(jobs) if name.isdigit() and os.path.isdir(os.path.join(jobs, name)))
    except OSError:
        return 0


class RigorousView:
    def __init__(self, decomp, trimmed, est_kwargs, analysis_folder, ctx=None, parent=None,
                 app_root=None, session_tag=None, score=None):
        """
        Parameters
        ----------
        decomp : Decomposition
            EGH decomposition; Rg curve already cached by QuickView.
        trimmed : SecSaxsData
            Trimmed (uncorrected) SSD, passed to score().
        est_kwargs : dict
            Keys: pipeline_recipe.
        analysis_folder : str
            Output folder for optimization results.
        ctx : SessionContext or None
            Accumulated GUI choices, for "Export to Notebook…".
        parent : tk widget or None
        app_root : App or None
            Root window; its close_session() tears down the whole session.
        session_tag : str or None
            Data folder name, shown in the title to distinguish concurrent sessions.
        score : Score or None
            Already-built Score (from UpgradedView), if any -- reused instead of
            rebuilding in _prep_main.
        """
        self._decomp = decomp
        self._trimmed = trimmed
        self._est_kwargs = est_kwargs
        self._analysis_folder = analysis_folder
        self._ctx = ctx
        self._parent = parent
        self._app_root = app_root
        self._session_tag = session_tag
        self._decomp_for_opt = None
        self._score = score
        self._run_info = None
        self._stopped = False
        self._niter = 0
        self._round_base_n = 0  # cumulative evals that existed before this batch of jobs started
        self._method = 'BH'
        self._num_jobs = max(1, int(est_kwargs.get('num_jobs', 1)))
        self._job_round = 0
        self._last_sv_len = 0
        self._redraw_event = threading.Event()
        self._result_mode = False
        self._result_best_params = None
        # Ephemeral per-component rank override (see ranks_dialog.py) -- applied
        # to whichever result Plot Components/Kratky Shape Match/Run DENSS next
        # (re)loads; not written back to recipe.json.
        self._xr_ranks = None
        self._fork_dlg = None
        self._on_load_progress = None
        self._on_load_done = None
        # An independent window closes alone (its close button does not end the session); see _make_independent.
        self._independent = False
        self._closed = False
        self._after_ids = set()

    def _after(self, ms, fn):
        """``self._win.after`` for a window that may close while the process goes on (an independent window):
        nothing is scheduled once it is closed, and what is pending is cancelled by ``_on_window_closed``.
        Also safe to call from a worker thread whose window has been closed meanwhile."""
        if self._closed:
            return
        token = [None]

        def run():
            self._after_ids.discard(token[0])
            if not self._closed:
                fn()
        try:
            token[0] = self._win.after(ms, run)
        except (tk.TclError, RuntimeError):
            return
        self._after_ids.add(token[0])

    def _on_window_closed(self):
        """Cleanup before the window is destroyed (``window_tree.close_window``)."""
        self._closed = True
        self._stopped = True
        for after_id in list(self._after_ids):
            try:
                self._win.after_cancel(after_id)
            except Exception:
                pass
        self._after_ids.clear()
        try:
            import matplotlib.pyplot as plt
            plt.close(self._fig)
        except Exception:
            pass

    def _make_independent(self):
        """From now on the close button of this window closes this window (and what it opened) only, not the
        whole session: it started, or is, a branch of its own (a fork, a loaded result) that must not end
        with its neighbours."""
        self._independent = True
        if getattr(self, '_win', None) is not None:
            self._win.protocol("WM_DELETE_WINDOW", self._close_own)

    def _close_own(self):
        """Close this window alone, after the usual confirmation if its own run is going on."""
        from molass_gui.window_tree import confirm_and_close
        parent = self._parent
        if not confirm_and_close(self._win):
            return
        # The Open Existing dialog stays withdrawn behind its result window: gone with it when nothing else is left
        # (the dialog has no other window of its own, since forks hang from the root, not from it).
        try:
            root = parent._root()
            if (parent is not root and parent.state() == "withdrawn"
                    and not [c for c in parent.winfo_children() if isinstance(c, tk.Toplevel)]):
                from molass_gui.window_tree import close_window
                close_window(parent)
        except Exception:
            pass
        gc.collect()    # on the main thread: see _optimize()
        self._end_session_if_nothing_is_left()

    def _end_session_if_nothing_is_left(self):
        """Open Existing Analysis withdraws the launcher (the Tk root) and this window closes alone, so the last one to
        close would leave a process with no window on screen: ``mainloop()`` never returns and the console needs a
        Ctrl+C (KeyboardInterrupt inside ``tk.mainloop``). When the root is hidden and no window is left, the session ends."""
        try:
            root = self._app_root
            tk_root = root if isinstance(root, tk.Tk) else self._parent._root()
            if tk_root.state() == "withdrawn" and not [c for c in tk_root.winfo_children() if isinstance(c, tk.Toplevel)]:
                end = getattr(self._app_root, "close_session", None)
                if callable(end):
                    end()
        except tk.TclError:
            pass

    @classmethod
    def open_existing(cls, analysis_folder, parent=None, app_root=None, session_tag=None,
                      on_progress=None, on_done=None):
        """Build a RigorousView showing the best completed result for an
        already-existing analysis_folder (Open Existing Analysis path), with
        a Resume button in place of the usual auto-start.

        decomp/trimmed/est_kwargs are not known yet at construction time --
        they get rebuilt from recipe.json inside _prep_main_result().

        Loading takes minutes on large data, on the main thread, so nothing is repainted meanwhile. With
        ``on_done`` the window stays hidden until the result is drawn and the caller (the Open Existing
        Analysis dialog) keeps itself on screen, saying what is going on:

        on_progress(message) : the step that starts now ("Rebuilding the analysis...").
        on_done(error) : ``None`` once the result is drawn (the window is then still hidden: the caller shows it),
            or a one-line message if loading failed. Called once.
        """
        view = cls(None, None, {}, analysis_folder, ctx=None,
                   parent=parent, app_root=app_root, session_tag=session_tag)
        view._result_mode = True
        view._on_load_progress = on_progress
        view._on_load_done = on_done
        return view

    def _load_progress(self, message):
        if self._on_load_progress is not None:
            self._on_load_progress(message)

    def _load_finished(self, error=None):
        callback, self._on_load_done = self._on_load_done, None
        if callback is not None:
            callback(error)

    def show(self):
        import matplotlib.pyplot as plt
        import matplotlib.gridspec as gridspec
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

        win = tk.Toplevel(self._parent)
        if self._result_mode and self._on_load_done is not None:
            win.withdraw()      # shown by the caller when the result is drawn: until then it would be a blank shell
        recipe = (self._est_kwargs.get('pipeline_recipe') or {})
        model  = model_display_name(recipe.get('model', 'egh'))
        method = recipe.get('method', 'bh').upper()
        self._method = method
        if self._result_mode:
            title = "Rigorous Optimization Result"
        else:
            title = f"Rigorous Optimization — {model} | {method}"
        if self._session_tag:
            title += f"  [{self._session_tag}]"
        win.title(title)
        # A loaded result is a branch of its own (nothing above it); so is a fork, or a view that has started one.
        if self._result_mode:
            self._independent = True
        win.protocol("WM_DELETE_WINDOW", self._close_own if self._independent else self._app_root.close_session)
        register_window_cleanup(
            win, lambda: self._run_info.stop() if self._run_info is not None else None)
        register_window_cleanup(win, self._on_window_closed)
        register_close_guard(
            win, lambda: self._run_info is not None and self._run_info.is_alive,
            "Rigorous optimization run in progress")

        # Prep phase header (hidden after prep completes)
        self._prep_frame = ttk.Frame(win, padding=(8, 2))
        self._prep_frame.pack(fill=tk.X)
        if self._result_mode:
            self._prep_var = tk.StringVar(value="Loading existing analysis\u2026")
            n_frames = 1
        else:
            self._prep_var = tk.StringVar(value="Computing Rg curve\u2026")
            n_frames = len(self._decomp.ssd.xr.jv)
        ttk.Label(self._prep_frame, textvariable=self._prep_var).pack(side=tk.LEFT)
        self._pb = ttk.Progressbar(self._prep_frame, maximum=n_frames, length=300)
        self._pb.pack(side=tk.LEFT, padx=8, fill=tk.X, expand=True)

        # Optimization header (SV, evals, action button)
        hdr = ttk.Frame(win, padding=(8, 4))
        hdr.pack(fill=tk.X)
        self._hdr = hdr
        self._notice_bar = notices.NoticeBar(win, [])
        self._launch_time = None
        self._status_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._status_var, width=24).pack(side=tk.LEFT)
        self._sv_var = tk.StringVar(value="SV: \u2014")
        ttk.Label(hdr, textvariable=self._sv_var, font=("", 12, "bold")).pack(
            side=tk.LEFT, padx=16)
        self._n_var = tk.StringVar(value="0 evals")
        ttk.Label(hdr, textvariable=self._n_var).pack(side=tk.LEFT)
        self._iter_var = tk.StringVar(value="Iter: \u2014")
        ttk.Label(hdr, textvariable=self._iter_var).pack(side=tk.LEFT, padx=12)
        self._time_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._time_var, foreground="#555").pack(side=tk.LEFT, padx=4)
        # rejected iterations / stalled search (molass-library#346): two labels, one grey and one
        # orange, of which only one has text -- no .configure() (see the note below)
        self._quality_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._quality_var, foreground="#555").pack(side=tk.LEFT, padx=8)
        self._quality_warn_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._quality_warn_var, foreground="#b45309").pack(side=tk.LEFT, padx=8)
        # which components may front in this run (molass-library#350), set once the decomposition is ready
        self._fronting_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._fronting_var, foreground="#555").pack(side=tk.LEFT, padx=8)
        # Terminate <-> Resume are two mutually-exclusive button rows, swapped
        # via pack()/pack_forget() (never .configure() -- some molass-legacy
        # import triggered during score()'s construction (python-tkdnd/
        # ttkwidgets globally patches ttk.Widget.configure for drag-and-drop
        # hooks) makes .configure() crash on ANY button afterwards with
        # AttributeError('...widgethook_...'); .state()/.pack()/.pack_forget()
        # and creating new widgets are all unaffected, confirmed empirically).
        # Both rows are always created so the SAME swap
        # (_show_running_controls()/_show_resumable_controls()) works whether
        # we're entering the resumable state from a fresh Open Existing
        # Analysis load, or from a live run completing/failing/being
        # Terminated -- not just once at startup.
        self._action_btn = ttk.Button(hdr, text="Terminate", command=self._stop,
                                      state='disabled', style="Danger.TButton")
        self._resume_btn = ttk.Button(hdr, text="Resume", command=self._resume,
                                      style="Accent.TButton")
        self._resume_jobs_var = tk.StringVar(value=str(_NUM_JOBS_DEFAULT))
        self._resume_jobs_spin = ttk.Spinbox(hdr, textvariable=self._resume_jobs_var,
                                             from_=1, to=50, width=4, state='readonly')
        self._resume_jobs_label = ttk.Label(hdr, text="Jobs:")
        self._params_btn = ttk.Button(hdr, text="Show Parameters\u2026",
                                      command=self._show_parameters, state="disabled")
        self._plotcomp_btn = ttk.Button(hdr, text="Plot Components\u2026",
                                        command=self._plot_components, state="disabled")
        self._shapeanalysis_btn = ttk.Button(hdr, text="Kratky Shape Match\u2026",
                                            command=self._kratky_shape_match, state="disabled")
        self._homog_btn = ttk.Button(hdr, text="Homogeneity\u2026",
                                     command=self._homogeneity, state="disabled")
        self._continuity_btn = ttk.Button(hdr, text="Continuity\u2026",
                                          command=self._continuity, state="disabled")
        self._mass_btn = ttk.Button(hdr, text="Mass\u2026", command=self._mass, state="disabled")
        self._denss_btn = ttk.Button(hdr, text="Run DENSS\u2026",
                                     command=self._run_denss, state="disabled")
        self._ranks_btn = ttk.Button(hdr, text="Set Ranks\u2026",
                                     command=self._set_ranks, state="disabled")
        # molass-library#396: a new analysis from the best result, under the same or another model. Only where the
        # installed molass has it; only in the resumable state (below), once the best result is loaded.
        self._fork_btn = (ttk.Button(hdr, text="Continue as new analysis\u2026", command=self._fork,
                                     state="disabled") if fork_dialog.fork_available() else None)
        if self._result_mode:
            self._show_resumable_controls()
        else:
            self._show_running_controls()
        if self._ctx is not None:
            ttk.Button(hdr, text="Export to Notebook\u2026",
                      command=self._export_to_notebook).pack(side=tk.RIGHT, padx=8)
        elif self._result_mode:
            # No ctx here (open_existing() never has one) -- this exports a
            # reconnect-style notebook from analysis_folder instead of
            # replaying ctx's pipeline choices from scratch.
            ttk.Button(hdr, text="Export to Notebook\u2026",
                      command=self._export_restore_to_notebook).pack(side=tk.RIGHT, padx=8)
        if self._score is not None:
            self._params_btn.state(["!disabled"])
            self._plotcomp_btn.state(["!disabled"])
            self._shapeanalysis_btn.state(["!disabled"])
            self._denss_btn.state(["!disabled"])
            self._ranks_btn.state(["!disabled"])
            self._homog_btn.state(["!disabled"])
            self._continuity_btn.state(["!disabled"])
            self._mass_btn.state(["!disabled"])

        ttk.Label(win, text=f"Output: {self._analysis_folder}", foreground="gray",
                  padding=(8, 0)).pack(fill=tk.X, anchor=tk.W)

        # 5-panel figure: top 3 panels + Function SV row + Rg Values row
        self._fig = plt.figure(figsize=(18, 8.0))
        gs = gridspec.GridSpec(3, 3, figure=self._fig,
                               height_ratios=[4, 1.5, 1.5], hspace=0.55, top=0.85)
        self._ax_uv      = self._fig.add_subplot(gs[0, 0])
        self._ax_xr      = self._fig.add_subplot(gs[0, 1])
        self._ax_score   = self._fig.add_subplot(gs[0, 2])
        self._ax_xr_twin = self._ax_xr.twinx()
        self._ax_xr_twin.grid(False)
        self._ax_sv      = self._fig.add_subplot(gs[1, :])
        self._ax_rg      = self._fig.add_subplot(gs[2, :])
        self._axis_info  = (self._fig,
                            (self._ax_uv, self._ax_xr, self._ax_score, self._ax_xr_twin))

        canvas = FigureCanvasTkAgg(self._fig, master=win)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        NavigationToolbar2Tk(canvas, win).update()
        self._canvas = canvas
        self._win = win
        if not self._result_mode:
            self._set_suptitle()

        self._after(10, self._prep_main_result if self._result_mode else self._prep_main)

    def _set_suptitle(self):
        """Identify dataset, model and method (and the ranks, if any is not 1), in the same
        style as plot_components()."""
        from molass.PlotUtils.DecompositionPlot import make_title_text
        recipe = (self._est_kwargs.get('pipeline_recipe') or {})
        ssd = self._decomp.ssd if self._decomp is not None else None
        args = (ssd, recipe.get('model', 'egh'), f"rigorous optimization ({self._method})")
        dataset = None if getattr(ssd, 'datafiles', None) else self._session_tag
        xr_ranks = recipe.get('xr_ranks') or getattr(self._decomp, 'xr_ranks', None)
        try:
            title = make_title_text(*args, dataset=dataset, xr_ranks=xr_ranks)
        except TypeError:
            # molass before the release whose make_title_text knows xr_ranks
            title = make_title_text(*args, dataset=dataset)
        self._fig.suptitle(title, fontsize=18)

    # ------------------------------------------------------------------
    # Prep phase

    def _prep_main(self):
        """Main-thread: kick off Rg curve computation in a background thread
        (same safe queue/after() hand-off as QuickView/UpgradedView's
        rgcurve_worker -- get_rg_curve() itself has no Tk/matplotlib touches,
        unlike score(), which stays on the main thread in _on_rg_ready below).
        Usually an instant cache hit (already computed by QuickView/
        UpgradedView), but must not assume that -- e.g. Skip/Upgrade always
        preserve/rebuild xr_ranks now, and a still-running prior worker or a
        cache miss would otherwise block the whole GUI for the full
        per-frame Guinier fit.
        """
        from molass_gui.rgcurve_worker import start_rgcurve_worker

        def _progress(j, n):
            self._pb['value'] = j

        start_rgcurve_worker(self._win, self._decomp, None, self._on_rg_ready,
                             progress_cb=_progress)

    def _on_rg_ready(self, rgcurve):
        try:
            self._decomp_for_opt = self._decomp
            if self._score is None:
                self._prep_var.set("Building optimizer\u2026")
                self._win.update_idletasks()
                self._score = self._decomp_for_opt.score(trimmed_ssd=self._trimmed)
            self._on_prep_done(self._score)
        except Exception as exc:
            short = str(exc).split('\n')[0][:120]
            self._prep_var.set(f"Prep error: {short}")

    def _on_prep_done(self, score):
        self._score = score
        self._fronting_var.set(fmt_fronting(self._decomp_for_opt))
        self._pb.stop()
        self._prep_frame.pack_forget()
        try:
            opt = score.optimizer
            opt.objective_func(score.init_params, plot=True, axis_info=self._axis_info)
            _retitle_panels(self._ax_uv, self._ax_xr, self._ax_score, score.sv)
            _draw_sv_history(self._ax_sv, [], 0)
            _draw_rg_history(self._ax_rg, [], 0)
        except Exception:
            pass
        self._canvas.draw()
        self._status_var.set(f"Ready \u2014 SV={score.sv:.2f}")
        self._sv_var.set(f"SV: {score.sv:.2f}")
        self._params_btn.state(["!disabled"])
        self._plotcomp_btn.state(["!disabled"])
        self._shapeanalysis_btn.state(["!disabled"])
        self._denss_btn.state(["!disabled"])
        self._ranks_btn.state(["!disabled"])
        self._homog_btn.state(["!disabled"])
        self._continuity_btn.state(["!disabled"])
        self._mass_btn.state(["!disabled"])
        self._optimize()  # auto-start; user can Terminate if needed

    def _rebuild_from_recipe(self, rebuild):
        """``rebuild_decomposition_from_recipe`` with its stages shown in the Open Existing dialog, if the
        installed molass reports them (``progress_cb``, molass-library#401); otherwise just the call."""
        import inspect
        kwargs = {}
        if 'progress_cb' in inspect.signature(rebuild).parameters:
            def stage(name, fraction):
                if name != "Done":
                    self._load_progress(f"{name}\u2026 ({round(100 * fraction)} %)")
            kwargs['progress_cb'] = stage
        return rebuild(self._analysis_folder, **kwargs)

    def _prep_main_result(self):
        """Main-thread: rebuild the pipeline from recipe.json, then kick off
        Rg curve computation in a background thread (see _prep_main's
        comment), then draw the best completed result (Open Existing
        Analysis path). No auto-start -- the header's action button offers
        Resume instead.
        """
        try:
            from molass.Rigorous.RecipeRunner import rebuild_decomposition_from_recipe

            self._load_progress("Rebuilding the analysis from its recipe (this can take minutes)\u2026")
            ssd, trimmed, decomp, recipe = self._rebuild_from_recipe(rebuild_decomposition_from_recipe)
            self._decomp = decomp
            self._decomp_for_opt = decomp
            self._trimmed = trimmed
            self._est_kwargs = {'pipeline_recipe': recipe}
            self._method = recipe.get('method', 'bh').upper()
            self._set_suptitle()

            # This analysis already computed and exported its Rg curve to
            # optimized/rg-curve/ the first time it ran -- reload that instead
            # of repeating the one-Guinier-fit-per-frame computation.
            from molass.Rigorous.CurrentStateUtils import try_fast_rg_curve
            self._load_progress("Loading the Rg curve\u2026")
            if try_fast_rg_curve(decomp, self._analysis_folder):
                self._on_rg_ready_result(decomp.get_rg_curve())
                return

            self._prep_var.set("Computing Rg curve\u2026")
            self._load_progress("Computing the Rg curve\u2026")
            self._win.update_idletasks()

            from molass_gui.rgcurve_worker import start_rgcurve_worker
            start_rgcurve_worker(self._win, decomp, None, self._on_rg_ready_result,
                                 progress_cb=lambda j, n: self._load_progress(
                                     f"Computing the Rg curve\u2026 {j}/{n}"))
        except Exception as exc:
            short = str(exc).split('\n')[0][:120]
            self._prep_var.set(f"Load error: {short}")
            self._load_finished(short or type(exc).__name__)

    def _on_rg_ready_result(self, rgcurve):
        try:
            from molass.Rigorous.RigorousImplement import find_global_best_params
            from molass.Rigorous.CurrentStateUtils import fv_to_sv

            recipe = self._est_kwargs.get('pipeline_recipe') or {}
            self._prep_var.set("Building optimizer\u2026")
            self._load_progress("Building the optimizer\u2026")
            self._win.update_idletasks()
            score = self._decomp.score(trimmed_ssd=self._trimmed,
                                       function_code=recipe.get('function_code'))

            jobs_dir = os.path.join(self._analysis_folder, "optimized", "jobs")
            best_params, best_fv, best_job = find_global_best_params(jobs_dir, score.init_params)
            if best_params is None:
                best_params, best_fv = score.init_params, score.fv

            self._on_prep_done_result(score, best_params, float(fv_to_sv(best_fv)))
        except Exception as exc:
            short = str(exc).split('\n')[0][:120]
            self._prep_var.set(f"Load error: {short}")
            self._load_finished(short or type(exc).__name__)

    def _on_prep_done_result(self, score, best_params, sv):
        self._score = score
        self._fronting_var.set(fmt_fronting(self._decomp_for_opt))
        self._result_best_params = best_params
        self._pb.stop()
        self._prep_frame.pack_forget()
        try:
            opt = score.optimizer
            opt.objective_func(best_params, plot=True, axis_info=self._axis_info)
            _retitle_panels(self._ax_uv, self._ax_xr, self._ax_score, sv)
        except Exception:
            pass
        # History panels are disk-based -- RunInfo.reconnect() works without a
        # live optimizer for sv_history, but rg_history needs optimizer.params_type
        # (confirmed empirically -- reconnect()'s docstring only promises
        # sv_history/live_status/load_best), so attach our own real one.
        try:
            from molass.Rigorous.RunInfo import RunInfo
            run_info = RunInfo.reconnect(self._analysis_folder, raise_if_not_found=False)
            if run_info is not None:
                run_info.optimizer = score.optimizer
            sv_hist  = run_info.sv_history if run_info is not None else []
            raw_hist = run_info.sv_history_raw if run_info is not None else None
            rg_hist  = run_info.rg_history if run_info is not None else []
        except Exception:
            sv_hist, raw_hist, rg_hist = [], None, []
        _draw_sv_history(self._ax_sv, sv_hist, 0, raw=raw_hist)
        _draw_rg_history(self._ax_rg, rg_hist, 0)
        self._canvas.draw()
        self._status_var.set(f"Loaded \u2014 SV={sv:.2f}")
        self._sv_var.set(f"SV: {sv:.2f}")
        self._params_btn.state(["!disabled"])
        self._plotcomp_btn.state(["!disabled"])
        self._shapeanalysis_btn.state(["!disabled"])
        self._denss_btn.state(["!disabled"])
        self._ranks_btn.state(["!disabled"])
        self._homog_btn.state(["!disabled"])
        self._continuity_btn.state(["!disabled"])
        self._mass_btn.state(["!disabled"])
        if self._fork_btn is not None:
            self._fork_btn.state(["!disabled"])
        # self._resume_btn was created already-enabled in show() -- no further
        # action needed here (and no .configure()/.state() call on it, since
        # this runs right after the .configure()-breaking import; see show()).
        self._load_finished(None)

    def _show_running_controls(self):
        """Terminate row visible (disabled until _on_started re-enables it);
        Resume/Jobs hidden. Re-packs _params_btn/_plotcomp_btn/etc together
        with _action_btn (not just _action_btn alone): pack(side=RIGHT) orders
        slaves by *packing call* order, not creation order -- packing only one
        of several buttons would reverse their relative on-screen order."""
        self._resume_btn.pack_forget()
        self._resume_jobs_spin.pack_forget()
        self._resume_jobs_label.pack_forget()
        self._params_btn.pack_forget()
        self._plotcomp_btn.pack_forget()
        self._homog_btn.pack_forget()
        self._shapeanalysis_btn.pack_forget()
        self._denss_btn.pack_forget()
        self._ranks_btn.pack_forget()
        self._continuity_btn.pack_forget()
        self._mass_btn.pack_forget()
        if self._fork_btn is not None:
            self._fork_btn.pack_forget()
        self._action_btn.pack(side=tk.RIGHT, padx=8)
        self._params_btn.pack(side=tk.RIGHT, padx=8)
        self._plotcomp_btn.pack(side=tk.RIGHT, padx=8)
        self._homog_btn.pack(side=tk.RIGHT, padx=8)
        self._continuity_btn.pack(side=tk.RIGHT, padx=8)
        self._mass_btn.pack(side=tk.RIGHT, padx=8)
        self._shapeanalysis_btn.pack(side=tk.RIGHT, padx=8)
        self._denss_btn.pack(side=tk.RIGHT, padx=8)
        self._ranks_btn.pack(side=tk.RIGHT, padx=8)
        self._action_btn.state(["disabled"])

    def _show_resumable_controls(self):
        """Resume/Jobs row visible; Terminate hidden -- the state a live run
        reaches once terminated/completed/failed, unifying it with the state
        Open Existing Analysis already starts in, instead of being a dead end
        that requires closing the window and reloading from disk."""
        self._action_btn.pack_forget()
        self._params_btn.pack_forget()
        self._plotcomp_btn.pack_forget()
        self._homog_btn.pack_forget()
        self._shapeanalysis_btn.pack_forget()
        self._denss_btn.pack_forget()
        self._ranks_btn.pack_forget()
        self._continuity_btn.pack_forget()
        self._mass_btn.pack_forget()
        self._resume_btn.pack(side=tk.RIGHT, padx=8)
        self._resume_jobs_spin.pack(side=tk.RIGHT, padx=(0, 4))
        self._resume_jobs_label.pack(side=tk.RIGHT, padx=(8, 0))
        if self._fork_btn is not None:
            self._fork_btn.pack(side=tk.RIGHT, padx=8)
            # a run that has ended (completed, failed, Terminated) has a best result to start from; a result that is
            # still loading enables it in _on_prep_done_result
            if self._score is not None:
                self._fork_btn.state(["!disabled"])
        self._params_btn.pack(side=tk.RIGHT, padx=8)
        self._plotcomp_btn.pack(side=tk.RIGHT, padx=8)
        self._homog_btn.pack(side=tk.RIGHT, padx=8)
        self._continuity_btn.pack(side=tk.RIGHT, padx=8)
        self._mass_btn.pack(side=tk.RIGHT, padx=8)
        self._shapeanalysis_btn.pack(side=tk.RIGHT, padx=8)
        self._denss_btn.pack(side=tk.RIGHT, padx=8)
        self._ranks_btn.pack(side=tk.RIGHT, padx=8)

    def _fork(self):
        """Continue as new analysis...: a new folder from the best result of this one (molass-library#396)."""
        recipe = dict(self._est_kwargs.get('pipeline_recipe') or {})
        ctx = fork_dialog.ForkContext(self._analysis_folder, self._decomp, self._trimmed, recipe,
                                      rgcurve=getattr(self._decomp, '_rgcurve', None))
        try:
            jobs = int(self._resume_jobs_var.get())
        except (ValueError, tk.TclError):
            jobs = _NUM_JOBS_DEFAULT
        self._fork_dlg = fork_dialog.show_fork_dialog(self._win, self._status_var, ctx, self._start_fork,
                                                      previous=self._fork_dlg, jobs_default=jobs)

    def _start_fork(self, plan, score, n_jobs, method):
        """The prepared plan is a new run: its own live window, seeded by the plan. It hangs from the Tk root, not
        from this window, so closing this one leaves it alone; each of the two closes by itself from now on.
        Nothing of this analysis is touched; the new folder is made when the run starts."""
        recipe = dict(plan.recipe)
        recipe['method'] = method.lower()
        est_kwargs = {'pipeline_recipe': recipe, 'num_jobs': n_jobs,
                      'optimize_extra': fork_logic.optimize_extras(plan)}
        tag = os.path.basename(os.path.normpath(plan.new_folder))
        with busy.working(self._win, self._status_var, "Opening the new analysis\u2026"):
            view = RigorousView(plan.decomposition, plan.info.trimmed, est_kwargs, analysis_folder=plan.new_folder,
                                ctx=None, parent=self._win._root(), app_root=self._app_root,
                                session_tag=tag, score=score)
            view._make_independent()
            view.show()
            self._make_independent()

    def _optimize_extras(self):
        """The arguments a fork adds to ``optimize_rigorously``: the seed, what produced it, the note, ...
        (``est_kwargs['optimize_extra']``, from :func:`molass_gui.fork_logic.optimize_extras`); none otherwise."""
        return dict(self._est_kwargs.get('optimize_extra') or {})

    def _resume(self):
        # Reset _stopped -- may still be True from a previous terminal state
        # (completed/failed/Terminated) that led here; _launch_resume/
        # _watch_tick/_ui_poll all bail out immediately while it's set.
        self._stopped = False
        self._show_running_controls()
        self._status_var.set("Starting\u2026")
        # Read the Spinbox on the main thread -- Tk variables aren't safe to
        # touch from the background thread that _launch_resume runs on.
        try:
            self._resume_jobs_n = max(1, int(self._resume_jobs_var.get()))
        except (ValueError, tk.TclError):
            self._resume_jobs_n = 1
        gc.collect()    # see _optimize(): keep GC-driven Tk teardown on the main thread
        self._launch_time = time.time()
        threading.Thread(target=self._launch_resume, daemon=True).start()

    def _launch_resume(self):
        """Continue an existing analysis_folder's job history for N more rounds.

        clear_jobs=False is required here (not just num_jobs=1's default path):
        Decomposition.optimize_rigorously(num_jobs>1) hardcodes clear_jobs=True
        for its own first round, which would wipe the history we just loaded --
        so this loops manually (clear_jobs=False every round) instead of
        delegating to the library's num_jobs loop, per its own docstring's
        recommendation for exactly this case. _ui_poll already drives the
        'Job X/Y' display and per-round completion generically off
        self._job_round/self._num_jobs, same as the New Analysis num_jobs>1 path.
        """
        try:
            pipeline_recipe = self._est_kwargs.get('pipeline_recipe', None)
            method = (pipeline_recipe or {}).get('method', 'BH').upper()
            n = getattr(self, '_resume_jobs_n', 1)
            base_seed = int((pipeline_recipe or {}).get('optimizer_seed', 1234))
            n_done = _count_jobs(self._analysis_folder)
            for round_idx in range(n):
                if self._stopped:
                    break
                # a new seed for every job of the folder (molass-library#460): a job that did not improve would
                # otherwise be replayed exactly by the next one (same start, same seed, deterministic search)
                run_info = self._decomp_for_opt.optimize_rigorously(
                    trimmed_ssd=self._trimmed,
                    async_=True,
                    monitor=False,
                    method=method,
                    analysis_folder=self._analysis_folder,
                    pipeline_recipe=pipeline_recipe,
                    clear_jobs=False,
                    seed=base_seed + n_done + round_idx,
                )
                self._job_round = round_idx + 1
                self._num_jobs = n
                self._last_sv_len = 0
                self._run_info = run_info
                if round_idx == 0:
                    # Same one-time, whole-batch base capture as _on_round_start
                    # (New Analysis num_jobs>1 path) -- see comment there.
                    try:
                        self._round_base_n = len(run_info.sv_history)
                    except Exception:
                        self._round_base_n = 0
                    self._after(0, self._on_started)
                run_info.wait(timeout=0)
        except Exception as exc:
            tb = traceback.format_exc()
            log_path = os.path.join(self._analysis_folder, 'molass_gui_error.log')
            try:
                os.makedirs(self._analysis_folder, exist_ok=True)
                with open(log_path, 'w') as f:
                    f.write(tb)
            except Exception:
                pass
            short = str(exc).split('\n')[0][:120]
            # See _launch's matching comment -- _ui_poll/_watch_tick only
            # check _stopped, so it must be set here or a later-round failure
            # keeps looking like normal progress instead of a visible error.
            self._stopped = True
            self._after(0, lambda m=short: self._on_launch_failed(m, log_path))

    def _show_parameters(self):
        # run_info.best_params reflects the live/final run once one exists;
        # falls back to the loaded result's best params (Open Existing
        # Analysis, before Resume), then the initial score's params.
        params = None
        if self._run_info is not None:
            params = self._run_info.best_params
        elif self._result_best_params is not None:
            params = self._result_best_params
        show_parameters_lazy(self, self._win, self._status_var, self._decomp_for_opt,
                             self._trimmed, params=params)

    def _plot_components(self):
        # Always reloads the latest completed job from disk (not cached) --
        # the current best may have improved since this was last opened,
        # especially right after Resume produces new jobs.
        rgcurve = self._decomp_for_opt.get_rg_curve()
        show_plot_components_lazy(self._win, self._status_var, self._decomp_for_opt,
                                  self._analysis_folder, rgcurve=rgcurve,
                                  xr_ranks=self._xr_ranks)

    def _homogeneity(self):
        # Loads the best result like Plot Components; its optimized UV->XR mapping is offered
        # next to the estimated one (see homogeneity_dialog.py).
        rgcurve = self._decomp_for_opt.get_rg_curve()
        show_homogeneity_lazy(self._win, self._status_var, self._decomp_for_opt,
                              self._analysis_folder, rgcurve=rgcurve, xr_ranks=self._xr_ranks)

    def _kratky_shape_match(self):
        rgcurve = self._decomp_for_opt.get_rg_curve()
        show_kratky_shape_match_lazy(self._win, self._status_var, self._decomp_for_opt,
                                     self._analysis_folder, rgcurve=rgcurve,
                                     xr_ranks=self._xr_ranks)

    def _continuity(self):
        rgcurve = self._decomp_for_opt.get_rg_curve()
        show_continuity_lazy(self._win, self._status_var, self._decomp_for_opt,
                             self._analysis_folder, rgcurve=rgcurve, xr_ranks=self._xr_ranks)

    def _mass(self):
        rgcurve = self._decomp_for_opt.get_rg_curve()
        show_mass_lazy(self._win, self._status_var, self._decomp_for_opt,
                       self._analysis_folder, rgcurve=rgcurve, xr_ranks=self._xr_ranks)

    def _run_denss(self):
        rgcurve = self._decomp_for_opt.get_rg_curve()
        show_denss_lazy(self._win, self._status_var, self._decomp_for_opt,
                        self._analysis_folder, rgcurve=rgcurve, xr_ranks=self._xr_ranks)

    def _set_ranks(self):
        # Prefer an override already chosen via this dialog; otherwise fall
        # back to whatever ranks the decomp already carries (e.g. propagated
        # from QuickView's Ranks entry through Skip/Upgrade) so the dialog
        # reflects the actually-effective setting, not just this view's own
        # override state.
        #
        # General principle (this was a real bug once, see molass-gui#6):
        # self._xr_ranks is view-level state that SHADOWS decomp.xr_ranks --
        # whenever GUI state mirrors a library object's own attribute like
        # this, treat the object's attribute as the single source of truth
        # and only layer a thin, explicitly-precedenced override on top (as
        # done here), rather than reading the view's copy alone.
        current = self._xr_ranks
        if current is None:
            current = getattr(self._decomp_for_opt, 'xr_ranks', None)
        show_set_ranks_lazy(self._win, self._decomp_for_opt.num_components,
                            current, self._on_ranks_applied)

    def _on_ranks_applied(self, ranks):
        self._xr_ranks = ranks
        self._status_var.set(
            f"Ranks set to {ranks} \u2014 applies next time Plot Components/"
            "Kratky Shape Match/Run DENSS is (re)opened")

    def _export_to_notebook(self):
        from molass_gui.notebook_export import export_and_open
        export_and_open(self._ctx, self._win)

    def _export_restore_to_notebook(self):
        from molass_gui.notebook_export import export_restore_and_open
        export_restore_and_open(self._analysis_folder, self._win)

    # ------------------------------------------------------------------
    # Optimization phase

    def _optimize(self):
        self._status_var.set("Starting\u2026")
        # Collect pending cyclic garbage (e.g. Tk-embedded matplotlib figures from earlier
        # views) here on the main thread, so a GC pass triggered by the worker's
        # allocations cannot tear Tk objects down off-thread (Tcl_AsyncDelete).
        gc.collect()
        self._launch_time = time.time()
        threading.Thread(target=self._launch, daemon=True).start()

    def _launch(self):
        try:
            pipeline_recipe = self._est_kwargs.get('pipeline_recipe', None)
            method = (pipeline_recipe or {}).get('method', 'BH').upper()
            _write_launch_breadcrumb(self._analysis_folder, method)
            def _on_round_start(round_idx, num_jobs, run_info):
                self._job_round = round_idx + 1
                self._run_info = run_info
                self._last_sv_len = 0  # fresh SV-history trace for this round
                if round_idx == 0:
                    # sv_history is cumulative across all jobs in analysis_folder --
                    # capture its length once, before this whole batch's evals land,
                    # so the plot's ceiling (_ui_poll) spans the entire planned
                    # batch (all num_jobs rounds), not just the round in progress.
                    try:
                        self._round_base_n = len(run_info.sv_history)
                    except Exception:
                        self._round_base_n = 0
                    self._after(0, self._on_started)

            if self._num_jobs > 1:
                # Successive-jobs pattern (molass-researcher experiment 36) --
                # the library owns the loop + reseed; we just observe each round.
                self._decomp_for_opt.optimize_rigorously(
                    trimmed_ssd=self._trimmed,
                    async_=False,
                    monitor=False,
                    method=method,
                    analysis_folder=self._analysis_folder,
                    pipeline_recipe=pipeline_recipe,
                    num_jobs=self._num_jobs,
                    on_round_start=_on_round_start,
                    stop_check=lambda: self._stopped,
                    **self._optimize_extras(),
                )
            else:
                run_info = self._decomp_for_opt.optimize_rigorously(
                    trimmed_ssd=self._trimmed,
                    async_=True,
                    monitor=False,
                    method=method,
                    analysis_folder=self._analysis_folder,
                    pipeline_recipe=pipeline_recipe,
                    **self._optimize_extras(),
                )
                _on_round_start(0, 1, run_info)
        except Exception as exc:
            tb = traceback.format_exc()
            log_path = os.path.join(self._analysis_folder, 'molass_gui_error.log')
            try:
                os.makedirs(self._analysis_folder, exist_ok=True)
                with open(log_path, 'w') as f:
                    f.write(tb)
            except Exception:
                pass
            short = str(exc).split('\n')[0][:120]
            # _stopped must be set here (not only in the Tk callback below) --
            # _ui_poll/_watch_tick are self-rescheduling via self._win.after
            # and only check this flag. Without it, a failure after round 0
            # already started (e.g. a later job in a multi-job run) kept
            # looking like normal progress ("Job N/M complete -- starting
            # next job...") forever, silently hiding the real error
            # (molass-gui#7).
            self._stopped = True
            self._after(0, lambda m=short: self._on_launch_failed(m, log_path))

    def _on_launch_failed(self, short_msg, log_path):
        self._status_var.set(f"Error: {short_msg}  \u2014 see {log_path}")
        self._show_resumable_controls()

    def _on_started(self):
        self._action_btn.state(['!disabled'])
        self._status_var.set("Running\u2026")
        self._show_start_bound_notice()
        self._after(0, self._watch_tick)
        self._after(500, self._ui_poll)

    def _show_start_bound_notice(self):
        """A start outside the optimizer's bounds is clipped, which the library only warns about (molass-library#478)."""
        if self._launch_time is None:
            return
        logged = diagnostics.recent_warnings(seconds=time.time() - self._launch_time)
        self._notice_bar.update(notices.start_bound_notices([w[2] for w in logged]), after=self._hdr)

    def _watch_tick(self):
        """Main-thread, self-rescheduling: redraw UV/XR/score panels every ~3 s.

        Must run on the main thread -- matplotlib artists backing a Tk-embedded
        figure are not thread-safe, and mutating them off-thread previously
        crashed the whole process (Tcl_AsyncDelete, molass-gui#1).
        """
        if self._stopped:
            return
        try:
            opt = self._run_info.optimizer
            params = self._run_info.best_params
            if params is None:
                params = self._run_info.init_params
            if params is not None:
                lock = getattr(opt, '_objective_lock', None)
                # Short timeout: this runs on the main thread, so a long wait
                # here would freeze the whole GUI, not just this redraw.
                acquired = lock.acquire(timeout=0.3) if lock else True
                if acquired:
                    try:
                        for ax in (self._ax_uv, self._ax_xr, self._ax_score,
                                   self._ax_xr_twin):
                            ax.cla()
                        self._ax_xr_twin.grid(False)
                        opt.objective_func(params, plot=True,
                                           axis_info=self._axis_info)
                        sv_hist = self._run_info.sv_history
                        # Fall back to the already-known initial score while
                        # sv_history is still empty (run just started, no
                        # accepted trial yet) -- otherwise the SV title
                        # regresses from a known value to blank and then
                        # reappears once the first trial is recorded.
                        sv_now = sv_hist[-1] if sv_hist else getattr(self._score, 'sv', None)
                        _retitle_panels(self._ax_uv, self._ax_xr, self._ax_score, sv_now)
                    finally:
                        if lock:
                            lock.release()
                    self._redraw_event.set()
        except Exception:
            pass
        if not self._stopped:
            self._after(3000, self._watch_tick)

    def _ui_poll(self):
        """Main-thread: update labels and flush canvas every 500 ms."""
        if self._stopped:
            return
        if self._run_info is None:
            self._after(500, self._ui_poll)
            return
        try:
            status      = self._run_info.live_status()
            phase       = status.get('phase', '?')
            best_sv     = status.get('best_sv')
            n_evals     = status.get('n_evals', 0)
            n_callbacks = status.get('n_callbacks') or 0
            elapsed_s   = status.get('elapsed_s') or 0.0
            manifest    = status.get('manifest') or {}
            niter       = manifest.get('niter', 0)
            n_params    = len(self._run_info.init_params) if self._run_info.init_params is not None else 0
            expected    = _expected_total_units(self._method, niter, n_params)

            self._n_var.set(f"{n_evals} evals")
            if best_sv is not None:
                self._sv_var.set(f"SV: {best_sv:.2f}")
            self._iter_var.set(
                f"Iter: {n_callbacks}/{expected}" if expected else f"Iter: {n_callbacks}")
            self._time_var.set(_fmt_time_info(elapsed_s, n_callbacks, expected))
            quality, warn = _fmt_quality_info(
                status.get('n_nonfinite'), status.get('n_entries'), status.get('stalled_jobs'))
            self._quality_var.set("" if warn else quality)
            self._quality_warn_var.set(quality if warn else "")
            if expected:
                # Ceiling for the SV/Rg plots' x-axis: history that existed
                # before this batch started, plus the FULL planned batch
                # (expected-per-round * all num_jobs rounds) -- not just the
                # round in progress, so the already-done portion and the
                # remaining portion are shown to scale (e.g. resuming with as
                # many jobs as already ran should look like ~half done).
                self._niter = self._round_base_n + expected * self._num_jobs

            job_label = f"Job {self._job_round}/{self._num_jobs}"
            if phase == 'failed':
                # live_status() phases are pending/running/completed/failed/unknown
                # (never 'done' -- the previous check here was dead code).
                p = getattr(self._run_info, '_subprocess_process', None)
                rc = p.poll() if p is not None else None
                stderr_path = os.path.join(
                    self._run_info.work_folder or '', 'optimizer_stderr.txt')
                self._status_var.set(
                    f"{job_label}: subprocess error (exit {rc}) \u2014 see {stderr_path}")
                self._stopped = True
                self._show_resumable_controls()
            elif phase == 'completed':
                if self._job_round >= self._num_jobs:
                    self._status_var.set(f"{job_label}: Done.")
                    self._stopped = True
                    self._show_resumable_controls()
                else:
                    self._status_var.set(f"{job_label} complete \u2014 starting next job\u2026")
            else:
                self._status_var.set(f"{job_label}: {phase}")

            try:
                sv_hist = self._run_info.sv_history
                raw_hist = self._run_info.sv_history_raw
                rg_hist = self._run_info.rg_history
                sv_len = len(sv_hist) if sv_hist else 0
                sv_changed = sv_len != self._last_sv_len
                if sv_changed:
                    _draw_sv_history(self._ax_sv, sv_hist, self._niter, raw=raw_hist)
                    _draw_rg_history(self._ax_rg, rg_hist, self._niter)
                    self._last_sv_len = sv_len
            except Exception:
                sv_changed = False
        except Exception:
            sv_changed = False

        if self._redraw_event.is_set() or sv_changed:
            self._redraw_event.clear()
            self._canvas.draw()
        if not self._stopped:
            self._after(500, self._ui_poll)

    def _stop(self):
        self._stopped = True
        if self._run_info is not None:
            try:
                self._run_info.stop()
            except Exception:
                pass
        self._status_var.set("Terminating\u2026")
        self._action_btn.state(["disabled"])

        def _wait_dead():
            ri = self._run_info
            if ri is not None:
                for _ in range(60):
                    time.sleep(0.5)
                    if not ri.is_alive:
                        break
            self._after(0, self._on_terminated)
        threading.Thread(target=_wait_dead, daemon=True).start()

    def _on_terminated(self):
        # Only reached once the subprocess is confirmed dead (or was never
        # live) -- Resume launches a new subprocess against the same
        # analysis_folder, which must not race a still-live old one.
        self._status_var.set("Terminated.")
        self._show_resumable_controls()


# ------------------------------------------------------------------

def _retitle_panels(ax_uv, ax_xr, ax_score, sv):
    ax_uv.set_title("UV Decomposition", fontsize=16)
    ax_xr.set_title("XR Decomposition", fontsize=16)
    if sv is not None:
        ax_score.set_title(f"Score Breakdown  (SV={sv:.1f})", fontsize=16)
    else:
        ax_score.set_title("Score Breakdown", fontsize=16)


def _fmt_duration(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _expected_total_units(method, niter, n_params):
    """Return the true progress-unit total for the SV-history axis / ETA.

    For BH, `niter` is the hop count -- one callback per hop, 1:1.
    For DE, `niter` is only an input to scipy's fixed evaluation budget;
    the actual number of generations (== callback count) is derived the
    same way SolverDE computes `maxiter` internally, so progress tracks
    the real total instead of the raw `niter` value.
    """
    if method != 'DE' or not niter or not n_params:
        return niter
    try:
        from molass.Solvers.DE.SolverDE import FEVALS_PER_NITER
    except Exception:
        return niter
    actual_popsize = 15 * n_params  # SolverDE default pop_size=15
    return max(1, (niter * FEVALS_PER_NITER) // actual_popsize)


def _fmt_quality_info(n_nonfinite, n_entries, stalled_jobs):
    """Text and warning flag for the rejected (non-finite) iterations and the stalled search (molass-library#346).

    Empty text while nothing is wrong or the library is too old to report it. A search that wastes
    a large share of its iterations, or whose last jobs did not improve the best objective value,
    looks like a healthy one in the SV alone.
    """
    parts = []
    warn = False
    if n_nonfinite:
        parts.append(f"Rejected: {n_nonfinite}/{n_entries}" if n_entries else f"Rejected: {n_nonfinite}")
        warn = bool(n_entries) and n_nonfinite / n_entries > 0.2
    if stalled_jobs and stalled_jobs >= 2:
        parts.append(f"no improvement in the last {stalled_jobs} jobs")
        warn = True
    return "  ".join(parts), warn


def _fmt_time_info(elapsed_s, n_done, n_total):
    parts = [f"Elapsed: {_fmt_duration(elapsed_s)}"]
    if n_done > 0 and n_total > n_done and elapsed_s > 0:
        rate = elapsed_s / n_done
        remaining = (n_total - n_done) * rate
        parts.append(f"ETA: ~{_fmt_duration(remaining)}")
    return "  ".join(parts)


def _draw_sv_history(ax, sv_hist, niter=0, raw=None):
    ax.cla()
    n = len(sv_hist) if sv_hist else 0
    if raw:
        # scattered dots: every individual trial, including rejected ones --
        # shows the exploration that the flat best-so-far line hides (BH).
        ax.scatter(range(len(raw)), raw, s=6, alpha=0.35, color='darkorange',
                   label='all evals')
    if n > 0:
        xs = range(n)
        ax.step(xs, sv_hist, where='post', lw=1.2, color='steelblue', label='best so far')
        ax.set_ylim(bottom=max(0, min(sv_hist) - 5), top=105)
        if niter > n:
            ax.axvspan(n - 1, niter, alpha=0.06, color='grey')
            ax.axvline(n - 1, color='steelblue', lw=0.8, ls='--', alpha=0.6)
    # niter counts BH hops or DE generations, not evals -- DE evaluates a whole
    # population per generation, so n can overtake niter well before the run
    # is "done". Widen the axis to whichever is larger instead of clipping.
    xlim_max = max(niter, n, len(raw) if raw else 0)
    if xlim_max > 0:
        ax.set_xlim(0, xlim_max)
    ax.set_xlabel("Eval")
    ax.set_ylabel("SV")
    ax.set_title("Function SV")
    if n > 0 or raw:
        ax.legend(loc='lower right', fontsize=7)


def _draw_rg_history(ax, rg_hist, niter=0):
    ax.cla()
    # Rg is a free optimizer parameter (one column per component), so unlike
    # SV there's no "best so far" to accumulate -- just the raw trajectories.
    n = len(rg_hist[0]) if rg_hist and rg_hist[0] else 0
    for k, ys in enumerate(rg_hist or []):
        ax.plot(range(len(ys)), ys, lw=1.0, label=f"Comp {k + 1}")
    xlim_max = max(niter, n)
    if xlim_max > 0:
        ax.set_xlim(0, xlim_max)
    ax.set_xlabel("Eval")
    ax.set_ylabel("Rg")
    ax.set_title("Rg Values")
    if rg_hist:
        ax.legend(loc='upper right', fontsize=7, ncol=min(len(rg_hist), 4))
