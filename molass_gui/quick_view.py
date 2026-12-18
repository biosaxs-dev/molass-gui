"""QuickView — Phase 3: plot_components (EGH) + model selection → Upgrade / Skip → UpgradedView."""
import threading
import tkinter as tk
from tkinter import ttk

from molass_gui import busy, feature_flags, fronting_choice, notices, rank2_info, rank2_report_dialog
from molass_gui.dpi import px
from molass_gui.model_names import model_display_name
from molass_gui.plot_embed import embed_plot, export_component_data
from molass_gui.rgcurve_worker import start_rgcurve_worker, attach_rgcurve_worker, rgcurve_n_frames
from molass_gui.params_dialog import show_parameters_lazy

# (label, recipe model key, pore_dist kwarg or None)
_MODEL_OPTIONS = [
    ('EGH',                        'egh',  None),
    ('EGH \u2192 SDM (mono)',       'sdm',  None),
    ('EGH \u2192 SDM (lognormal)',  'sdm',  'lognormal'),
    ('EGH \u2192 EDM',              'edm',  None),
    ('EGH \u2192 LKM',              'lkm',  None),
    ('EGH \u2192 GRM',              'grm',  None),
]
_MODEL_LABELS = [m[0] for m in _MODEL_OPTIONS]
# SDM (lognormal) is immature -- hidden from the combobox unless --develop.
_IMMATURE_MODEL_LABELS = {'EGH \u2192 SDM (lognormal)'}
# the rank-2 (interparticle) methods of molass (Decomposition.set_rank2_method), by display label; the first is the library default
_RANK2_METHOD_LABELS = {'soft_bounded': 'soft-bounded', 'bounded': 'bounded (clip)'}


class QuickView:
    def __init__(self, decomp, trimmed, nc, ctx, parent=None, app_root=None, session_tag=None,
                 rgcurve_queue=None, found_notices=(), rgcurve=None, back=None):
        self._decomp = decomp
        self._notices = list(found_notices)   # what molass said when the decomposition was made (molass-gui#19)
        self._rank2_notices = []              # what molass said when the Ranks were applied (molass-gui#25)
        self._trimmed = trimmed
        self._nc = nc
        self._ctx = ctx
        self._parent = parent
        self._app_root = app_root
        self._session_tag = session_tag
        self._rgcurve = rgcurve    # already computed when the user came back to the Naive View and decomposed again
        self._back = back          # callback(rgcurve) that shows the Naive View again (the "Naive View" button)
        # Queue from an Rg-curve computation already kicked off as early as
        # NaiveView._detect_worker (see rgcurve_worker.py) -- attached to below in
        # show() instead of starting a redundant, later one.
        self._rgcurve_queue = rgcurve_queue
        self._plot_state = None
        self._score = None

    def show(self):
        win = tk.Toplevel(self._parent)
        title = "Quick Optimization View"
        if self._session_tag:
            title += f"  [{self._session_tag}]"
        win.title(title)
        win.protocol("WM_DELETE_WINDOW", self._app_root.close_session)

        # Header: model selection + PSD σ (conditional) + Upgrade / Skip buttons
        hdr = ttk.Frame(win, padding=(8, 4))
        hdr.pack(fill=tk.X)
        self._hdr = hdr

        self._back_btn = ttk.Button(hdr, text="\u2190 Naive View", command=self._go_back)
        self._back_btn.pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(hdr, text="Model:").pack(side=tk.LEFT)
        if feature_flags.DEVELOP_MODE_ENABLED:
            model_labels = _MODEL_LABELS
        else:
            model_labels = [l for l in _MODEL_LABELS if l not in _IMMATURE_MODEL_LABELS]
        self._model_var = tk.StringVar(value='EGH')
        self._model_cb = ttk.Combobox(hdr, textvariable=self._model_var, values=model_labels,
                                      state='readonly', width=24)
        self._model_cb.pack(side=tk.LEFT, padx=4)

        # PSD σ frame — shown only when SDM (lognormal) is selected
        self._psd_frame = ttk.Frame(hdr)
        ttk.Label(self._psd_frame, text="PSD \u03c3:").pack(side=tk.LEFT, padx=(8, 0))
        self._psd_sigma_var = tk.StringVar(value="0.1")
        ttk.Entry(self._psd_frame, textvariable=self._psd_sigma_var, width=6).pack(
            side=tk.LEFT, padx=4)

        # Ranks -- optional, blank by default (rank-2/interparticle cases are
        # rare; leaving this untouched never calls update_xr_ranks() at all,
        # so the default all-rank-1 behavior is completely unaffected).
        ttk.Label(hdr, text="Ranks (optional):").pack(side=tk.LEFT, padx=(12, 0))
        self._ranks_var = tk.StringVar(value="")
        self._ranks_var.trace_add('write', self._on_ranks_text_change)
        ttk.Entry(hdr, textvariable=self._ranks_var, width=12).pack(side=tk.LEFT, padx=4)
        # Only fills the entry (compute_scds()'s SCD -> rank heuristic is a
        # hint, not automatically applied) -- Apply is still the one action
        # that actually calls update_xr_ranks(). Computed on demand, not on
        # every QuickView open, since compute_scds() has real cost and rank-2
        # cases are rare. Immature -- hidden from the GUI unless --develop.
        if feature_flags.DEVELOP_MODE_ENABLED:
            ttk.Button(hdr, text="Suggest", command=self._suggest_ranks).pack(side=tk.LEFT, padx=(0, 4))
        # textvariable (not text=) so _apply_ranks() can swap the label via
        # .set() -- .configure() becomes unsafe on any button once score()'s
        # legacy import has run (see Show Parameters/_show_parameters below).
        self._apply_btn_text = tk.StringVar(value="Apply")
        self._apply_btn = ttk.Button(hdr, textvariable=self._apply_btn_text, command=self._apply_ranks,
                                     style="Secondary.TButton")
        self._apply_btn.pack(side=tk.LEFT, padx=(0, 8))
        # Disabled until the entry has non-empty text -- nothing to apply otherwise.
        self._apply_btn.state(["disabled"])

        self._action_btn = ttk.Button(hdr, text="Skip", command=self._skip,
                                      style="Accent.TButton")
        self._action_btn.pack(side=tk.RIGHT, padx=8)
        # Disabled until the Rg curve is ready -- Skip/Upgrade hand this decomp to
        # UpgradedView, which would otherwise start its own concurrent get_rg_curve()
        # on the same object if the user proceeds before this one finishes.
        self._action_btn.state(["disabled"])
        self._params_btn = ttk.Button(hdr, text="Show Parameters\u2026",
                                      command=self._show_parameters, state="disabled")
        self._params_btn.pack(side=tk.RIGHT, padx=8)
        ttk.Button(hdr, text="Export to Notebook\u2026",
                  command=self._export_to_notebook).pack(side=tk.RIGHT, padx=8)
        ttk.Button(hdr, text="Export Data\u2026",
                  command=self._export_data).pack(side=tk.RIGHT, padx=8)
        # Needs the Rg curve (I(0)) -- enabled in _on_rgcurve_ready like Show Parameters.
        self._homog_btn = ttk.Button(hdr, text="Homogeneity\u2026",
                                     command=self._show_homogeneity, state="disabled")
        self._homog_btn.pack(side=tk.RIGHT, padx=8)
        self._continuity_btn = ttk.Button(hdr, text="Continuity\u2026",
                                          command=self._show_continuity, state="disabled")
        self._continuity_btn.pack(side=tk.RIGHT, padx=8)
        self._mass_btn = ttk.Button(hdr, text="Mass\u2026", command=self._show_mass, state="disabled")
        self._mass_btn.pack(side=tk.RIGHT, padx=8)
        self._status_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._status_var, foreground="gray").pack(
            side=tk.LEFT, padx=8)
        self._rg_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._rg_var, foreground="gray").pack(
            side=tk.LEFT, padx=8)

        # Fronting: which components may have a fronting peak in the rigorous stage (molass-library#350). The library decides by default
        # ('Auto', from the quick EGH fit, which can miss a fronting peak); here the choice is visible and can be changed.
        self._front_available = fronting_choice.available(self._decomp)
        if getattr(self._ctx, 'fronting_mode', None) is None and self._front_available:
            self._ctx.fronting_mode = fronting_choice.initial_mode(self._ctx)   # saved ("Always"), MOLASS_FRONTING, else Allow all
        self._fronting_var = tk.StringVar(value=fronting_choice.label_of_mode(fronting_choice.initial_mode(self._ctx)))
        self._fronting_note_var = tk.StringVar(value="")
        self._front_row = ttk.Frame(win, padding=(8, 1))
        ttk.Label(self._front_row, text="Fronting:").pack(side=tk.LEFT)
        self._fronting_cb = ttk.Combobox(self._front_row, textvariable=self._fronting_var, values=fronting_choice.LABELS,
                                         state='readonly', width=10)
        self._fronting_cb.pack(side=tk.LEFT, padx=4)
        self._always_var = tk.BooleanVar(value=fronting_choice.saved_mode() is not None)
        ttk.Checkbutton(self._front_row, text="Always (every new session)", variable=self._always_var,
                        command=self._on_always_change).pack(side=tk.LEFT, padx=4)
        ttk.Label(self._front_row, textvariable=self._fronting_note_var, foreground="gray").pack(side=tk.LEFT, padx=8)
        self._fronting_cb.bind('<<ComboboxSelected>>', self._on_fronting_change)
        if self._front_available and getattr(self._ctx, 'fronting_mode', None):
            fronting_choice.apply_mode(self._decomp, self._ctx.fronting_mode)      # the choice made before going back to the Naive View

        def _on_model_change(*_):
            label = self._model_var.get()
            is_ln = label == 'EGH \u2192 SDM (lognormal)'
            if is_ln:
                self._psd_frame.pack(side=tk.LEFT, after=self._model_cb)
            else:
                self._psd_frame.pack_forget()
            _, key, _ = next(m for m in _MODEL_OPTIONS if m[0] == label)
            if key == 'egh':
                self._action_btn.configure(text='Skip', command=self._skip)
            else:
                self._action_btn.configure(text='Upgrade', command=self._upgrade)
            self._update_fronting_row()
        self._model_var.trace_add('write', _on_model_change)
        self._update_fronting_row()

        self._notice_bar = notices.NoticeBar(win, self._notices)

        # The rank row under the header: available diagnostics and rank-2 tools.
        self._rank2_line_var = tk.StringVar(value="")
        self._rank2_report_text = ""
        self._rank2_row = ttk.Frame(win, padding=(8, 1))
        self._recommend_ranks_available = callable(getattr(self._decomp, 'recommend_ranks', None))
        self._recommend_ranks_btn = ttk.Button(self._rank2_row, text="Recommend ranks\u2026", command=self._recommend_ranks)
        if self._recommend_ranks_available:
            self._recommend_ranks_btn.pack(side=tk.LEFT, padx=(0, 8))
        self._second_dir_available = hasattr(self._decomp, 'second_direction_report') and self._decomp.get_num_components() == 1
        self._second_dir_btn = ttk.Button(self._rank2_row, text="Second direction\u2026", command=self._show_second_direction)
        if self._second_dir_available:
            self._second_dir_btn.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(self._rank2_row, textvariable=self._rank2_line_var, foreground="gray", wraplength=px(1000),
                  justify=tk.LEFT).pack(side=tk.LEFT)
        # shown only with a rank-2 component
        self._rank2_tools = ttk.Frame(self._rank2_row)
        self._rank2_report_btn = ttk.Button(self._rank2_tools, text="Rank-2 report\u2026", command=self._show_rank2_report)
        self._rank2_report_btn.pack(side=tk.LEFT, padx=8)
        # --develop only: the soft-bounded LRF is the default and the validated one; the Bounded LRF (hard clip) is for comparison (molass-gui#29)
        self._rank2_method_var = tk.StringVar(value=_RANK2_METHOD_LABELS[getattr(self._ctx, 'rank2_method', None) or 'soft_bounded'])
        if feature_flags.DEVELOP_MODE_ENABLED and hasattr(self._decomp, 'set_rank2_method'):
            ttk.Label(self._rank2_tools, text="Method:").pack(side=tk.LEFT, padx=(8, 0))
            method_cb = ttk.Combobox(self._rank2_tools, textvariable=self._rank2_method_var, values=list(_RANK2_METHOD_LABELS.values()),
                                     state='readonly', width=13)
            method_cb.pack(side=tk.LEFT, padx=4)
            method_cb.bind('<<ComboboxSelected>>', lambda _e: self._on_rank2_method_change())
        self._win = win
        self._place_rank2_rows()

        # Show EGH plot_components immediately; Rg curve overlay follows once ready.
        # Attach to the computation NaiveView._detect_worker already kicked off (far
        # earlier -- right after corrected_copy()) rather than starting a new one here.
        self._win = win
        self._redraw()

        if self._rgcurve is not None:
            self._enable_rgcurve_buttons()
        elif self._rgcurve_queue is not None:
            attach_rgcurve_worker(win, self._rgcurve_queue, rgcurve_n_frames(self._decomp),
                                  self._rg_var, self._on_rgcurve_ready)
        else:
            start_rgcurve_worker(win, self._decomp, self._rg_var, self._on_rgcurve_ready)

    def _update_fronting_row(self):
        _, key, _ = next(m for m in _MODEL_OPTIONS if m[0] == self._model_var.get())
        if self._front_available and key in ('egh', 'edm'):      # SDM, LKM and GRM cannot front
            mode = fronting_choice.mode_of_label(self._fronting_var.get())
            self._fronting_note_var.set(fronting_choice.note(self._decomp, mode))
            self._front_row.pack(fill=tk.X, after=self._hdr)
        else:
            self._front_row.pack_forget()

    def _on_fronting_change(self, *_):
        mode = fronting_choice.mode_of_label(self._fronting_var.get())
        fronting_choice.apply_mode(self._decomp, mode)
        self._ctx.fronting_mode = mode
        if self._always_var.get():
            fronting_choice.save_mode(mode)
        self._update_fronting_row()

    def _on_always_change(self):
        if self._always_var.get():
            fronting_choice.save_mode(fronting_choice.mode_of_label(self._fronting_var.get()))
        else:
            fronting_choice.clear_saved_mode()

    def _on_ranks_text_change(self, *_):
        if self._ranks_var.get().strip():
            self._apply_btn.state(["!disabled"])
        else:
            self._apply_btn.state(["disabled"])

    def _suggest_ranks(self):
        # compute_scds() is a real computation (ConcDepend/RgDiffRatios), so
        # this runs in a background thread rather than on every window open.
        token = busy.begin(self._win, self._status_var, "Computing suggested ranks\u2026", buttons=[self._back_btn],
                           key="suggest")
        if token is None:
            return

        def worker():
            try:
                from molass.Backward.RankEstimator import scd_to_rank
                scds = self._decomp.compute_scds()
                ranks = [scd_to_rank(s) for s in scds]
            except Exception as exc:
                msg = str(exc) or type(exc).__name__
                self._win.after(0, lambda: token.end(status=f"Suggest ranks failed: {msg}"))
                return

            def on_main():
                # Only fills the entry -- Apply is still the action that
                # actually calls update_xr_ranks(); user can edit first.
                self._ranks_var.set(",".join(str(r) for r in ranks))
                token.end()
            self._win.after(0, on_main)

        threading.Thread(target=worker, daemon=True).start()

    def _recommend_ranks(self):
        from molass_gui.error_dialog import show_error_detail
        from molass_gui.homogeneity_dialog import _heading
        try:
            with busy.working(self._win, self._status_var, "Recommending ranks\u2026",
                              buttons=[self._recommend_ranks_btn]):
                recommendation = self._decomp.recommend_ranks(with_r1=True)
                text = repr(recommendation)
                ranks = getattr(recommendation, 'ranks_with_possible', recommendation.ranks)
        except Exception as exc:
            show_error_detail(self._win, self._status_var, str(exc) or type(exc).__name__,
                              title="Rank recommendation failed")
            return

        self._ranks_var.set(",".join(str(rank) for rank in ranks))
        rank2_report_dialog.show_rank2_report(
            self._win, text, heading=_heading(self._decomp), title="Rank recommendation")

    def _redraw(self):
        if self._rgcurve is not None:
            result = self._decomp.plot_components(rgcurve=self._rgcurve, rg_cmap='YlGn',
                                                  rg_alpha_by_score=True, rg_alpha_power=2.5)
        else:
            result = self._decomp.plot_components()
        self._plot_state = embed_plot(self._win, result.fig, previous=self._plot_state)

    def _apply_ranks(self):
        nc = self._decomp.get_num_components()
        text = self._ranks_var.get().strip()
        ranks = [1] * nc if not text else None
        if ranks is None:
            try:
                ranks = [int(x) for x in text.split(',')]
            except ValueError:
                self._status_var.set("Ranks must be a comma-separated list of integers, e.g. 1,1,2")
                return
        if len(ranks) != nc:
            self._status_var.set(f"Ranks must have {nc} value(s), got {len(ranks)}")
            return
        # rank-2 components re-fit synchronously here and can take a moment: the busy signal (hourglass, message,
        # disabled button) is put on screen first (see busy.py). What molass says meanwhile goes to the notice bar, and a rank-2
        # component without the stated error (a ValueError naming the cause, molass-library#421) leaves the earlier ranks in place.
        previous = list(getattr(self._decomp, 'xr_ranks', None) or [1] * nc)
        caught = []
        report = None
        try:
            with busy.working(self._win, self._status_var, "Applying the ranks\u2026", buttons=[self._apply_btn]):
                with notices.capture() as caught:
                    self._decomp.update_xr_ranks(ranks)
                    self._redraw()
                report = self._rank2_report(ranks)
        except ValueError as exc:
            with notices.capture():
                self._decomp.update_xr_ranks(previous)
                self._redraw()
            self._status_var.set(f"Ranks not applied: {exc}")
            return
        self._ctx.xr_ranks = ranks
        self._rank2_notices = rank2_info.build_rank2_notices(caught, report)
        self._notice_bar.update(self._notices + self._rank2_notices, after=self._hdr)
        # the impact first: how much the correction changes the Rg, then how many checks were flagged (molass-gui#26)
        self._rank2_line_var.set(rank2_info.fmt_rank2_summary(report))
        self._rank2_report_text = rank2_report_dialog.report_text(report)
        self._place_rank2_rows()

    def _on_rank2_method_change(self):
        """The method of the rank-2 correction was chosen (--develop): set it on the decomposition and apply the ranks again, so the plots,
        the summary, the notices and the report are those of the chosen method. Like the ranks, the choice is not written to recipe.json."""
        method = next(key for key, label in _RANK2_METHOD_LABELS.items() if label == self._rank2_method_var.get())
        self._decomp.set_rank2_method(method)
        self._ctx.rank2_method = None if method == 'soft_bounded' else method       # None = the library default
        self._apply_ranks()

    def _show_rank2_report(self):
        from molass_gui.homogeneity_dialog import _heading
        if self._rank2_report_text:
            rank2_report_dialog.show_rank2_report(self._win, self._rank2_report_text, heading=_heading(self._decomp))

    def _show_second_direction(self):
        """The second-direction report of the decomposition (molass-library#417): evidence for whether the second direction is a pure c^2 term of one
        species or another time profile, from the data alone, with the plain verdict of molass-library#424 as one line above it (molass-gui#31). It does
        not depend on the ranks."""
        from molass_gui.error_dialog import show_error_detail
        from molass_gui.homogeneity_dialog import _heading
        try:
            with busy.working(self._win, self._status_var, "Reading the second direction\u2026", buttons=[self._second_dir_btn]):
                report = self._decomp.second_direction_report()
                text = repr(report)
        except Exception as exc:
            show_error_detail(self._win, self._status_var, str(exc) or type(exc).__name__, title="Second direction failed")
            return
        line = rank2_report_dialog.verdict_line(report)        # None with a molass that has no verdict: the dialog is as before
        extra = {"verdict": line} if line else {}
        rank2_report_dialog.show_rank2_report(self._win, text, heading=_heading(self._decomp), title="Second-direction report", **extra)

    def _place_rank2_rows(self):
        """Header, then the rank row (the second-direction button, or a rank-2 summary), then the notice bar."""
        has_rank2 = bool(self._rank2_report_text)
        self._rank2_tools.pack_forget()
        if has_rank2:
            self._rank2_tools.pack(side=tk.LEFT)
        show_row = (self._recommend_ranks_available or self._second_dir_available
                    or bool(self._rank2_line_var.get()) or has_rank2)
        self._rank2_row.pack_forget()
        if show_row:
            self._rank2_row.pack(fill=tk.X, after=self._hdr)
        frame = self._notice_bar.frame
        if frame is not None:
            frame.pack_forget()
            frame.pack(fill=tk.X, after=self._rank2_row if show_row else self._hdr)

    def _rank2_report(self, ranks):
        """``decomposition.rank2_report()`` for the summary, or None: no rank-2 component, an older ``molass`` without it, or a report that fails
        (the summary is an extra; it never breaks applying the ranks)."""
        if 2 not in ranks or not hasattr(self._decomp, 'rank2_report'):
            return None
        try:
            return self._decomp.rank2_report() or None
        except Exception:
            return None

    def _on_rgcurve_ready(self, rgcurve):
        self._rgcurve = rgcurve
        with busy.working(self._win, self._status_var, "Drawing the components\u2026"):
            self._redraw()
        self._enable_rgcurve_buttons()

    def _enable_rgcurve_buttons(self):
        self._action_btn.state(["!disabled"])
        self._params_btn.state(["!disabled"])
        self._homog_btn.state(["!disabled"])
        self._continuity_btn.state(["!disabled"])
        self._mass_btn.state(["!disabled"])

    def _go_back(self):
        """Leave this view (with its decomposition and what was done to it) for the Naive View, to decompose again."""
        from molass_gui.plot_embed import close_view
        rgcurve = self._rgcurve
        close_view(self._win, self._plot_state)
        self._back(rgcurve)

    def _show_again(self):
        """The Upgraded View was left by its Back button: this view is up as it was, and the upgrade is undone."""
        self._ctx.model_info = None
        self._win.deiconify()

    def _show_mass(self):
        from molass_gui.mass_dialog import show_mass
        from molass_gui.homogeneity_dialog import _heading
        show_mass(self._win, self._status_var, self._decomp, rgcurve=self._rgcurve,
                  stage="Quick", heading=_heading(self._decomp))

    def _show_continuity(self):
        from molass_gui.continuity_dialog import show_continuity
        from molass_gui.homogeneity_dialog import _heading
        show_continuity(self._win, self._status_var, self._decomp, rgcurve=self._rgcurve,
                        stage="Quick", heading=_heading(self._decomp))

    def _show_homogeneity(self):
        from molass_gui.homogeneity_dialog import show_homogeneity, _heading
        show_homogeneity(self._win, self._status_var, self._decomp.ssd, self._rgcurve,
                         stage="Quick", heading=_heading(self._decomp))

    def _show_parameters(self):
        # Lazy build (Option B): first click here pays the one-time score()
        # construction cost; cached in self._score for subsequent clicks and
        # for reuse by UpgradedView on the Skip path (same decomp, no rebuild).
        show_parameters_lazy(self, self._win, self._status_var, self._decomp, self._trimmed)

    def _export_to_notebook(self):
        from molass_gui.notebook_export import export_and_open
        export_and_open(self._ctx, self._win)

    def _export_data(self):
        export_component_data(self._decomp, self._win, rgcurve=self._rgcurve)

    def _skip(self):
        # Unlike _upgrade(), this work is synchronous (no background thread): the busy signal
        # is put on screen before the window is blocked (see busy.py).
        with busy.working(self._win, self._status_var, "Opening the next view\u2026", buttons=[self._action_btn]):
            model_info = {'model': 'egh', 'pore_dist': None, 'ln_pore_sigma': None}
            self._ctx.model_info = model_info
            from molass_gui.upgraded_view import UpgradedView
            UpgradedView(self._decomp, self._trimmed, self._nc, model_info, self._ctx,
                         rgcurve=self._rgcurve, score=self._score, parent=self._win,
                         app_root=self._app_root, session_tag=self._session_tag,
                         back=self._show_again).show()
            self._win.withdraw()  # unmap, not just minimize -- iconify() still leaves a taskbar thumbnail

    def _upgrade(self):
        model_label = self._model_var.get()
        _, model_key, pore_dist = next(m for m in _MODEL_OPTIONS if m[0] == model_label)
        if model_key == 'egh':
            self._skip()
            return
        ln_pore_sigma = float(self._psd_sigma_var.get()) if pore_dist == 'lognormal' else None
        token = busy.begin(self._win, self._status_var, f"Upgrading to {model_display_name(model_key)}\u2026",
                           buttons=[self._action_btn, self._back_btn], key="upgrade")
        if token is None:
            return

        def on_error(m, exc=None):
            from molass_gui.error_dialog import show_error_detail
            token.end()
            show_error_detail(self._win, self._status_var, m, title="Upgrade failed", exc=exc)

        def worker():
            try:
                upgrade_kwargs = {}
                if pore_dist is not None:
                    upgrade_kwargs['pore_dist'] = pore_dist
                    if ln_pore_sigma is not None:
                        upgrade_kwargs['model_params'] = {'ln_pore_sigma': ln_pore_sigma}
                with notices.capture() as caught:
                    upgraded = self._decomp.upgrade(model_key, **upgrade_kwargs)
                found = notices.build_notices(caught=caught)
                model_info = {'model': model_key, 'pore_dist': pore_dist,
                              'ln_pore_sigma': ln_pore_sigma}
                self._ctx.model_info = model_info

                def on_main():
                    try:
                        # building the next view blocks the window: hourglass and message first
                        token.update("Opening the next view\u2026", blocking=True)
                        from molass_gui.upgraded_view import UpgradedView
                        # score=None: model changed, so QuickView's cached score (if any)
                        # no longer applies -- UpgradedView builds its own on first use.
                        UpgradedView(upgraded, self._trimmed, self._nc, model_info, self._ctx,
                                     rgcurve=self._rgcurve, score=None, parent=self._win,
                                     app_root=self._app_root, session_tag=self._session_tag,
                                     back=self._show_again, notices=found).show()
                        self._win.withdraw()  # unmap, not just minimize -- iconify() still leaves a taskbar thumbnail
                    except Exception as exc:  # a Tk callback: its traceback would only reach a stderr nobody reads
                        on_error(str(exc) or type(exc).__name__, exc)
                    else:
                        token.end(status="")

                self._win.after(0, on_main)
            except Exception as exc:
                msg = str(exc) or type(exc).__name__
                self._win.after(0, lambda e=exc: on_error(msg, e))

        threading.Thread(target=worker, daemon=True).start()
