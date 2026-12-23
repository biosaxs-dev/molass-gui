"""UpgradedView — Phase 4: upgraded plot_components + method → RigorousView."""
import tkinter as tk
from tkinter import ttk

from molass_gui.model_names import model_display_name
from molass_gui.plot_embed import embed_plot, export_component_data
from molass_gui import busy
from molass_gui.rgcurve_worker import start_rgcurve_worker
from molass_gui.params_dialog import show_parameters_lazy
from molass_gui.trimming_info import fmt_fronting

_METHOD_LABELS = ['BH', 'DE']
# Temporary default while comparing single-job vs successive-jobs behavior
# (molass-researcher experiment 36) -- revisit before general release.
_NUM_JOBS_DEFAULT = 10


class UpgradedView:
    def __init__(self, decomp, trimmed, nc, model_info, ctx, parent=None, app_root=None,
                 session_tag=None, rgcurve=None, score=None, back=None, notices=()):
        """
        Parameters
        ----------
        decomp : Decomposition
            Upgraded (or EGH) decomposition.
        trimmed : SecSaxsData
            Trimmed SSD for score().
        nc : int
            Number of components (for pipeline_recipe).
        model_info : dict
            Keys: model, pore_dist, ln_pore_sigma.
        ctx : SessionContext
            Accumulated GUI choices, for "Export to Notebook…".
        parent : tk widget or None
        app_root : App or None
            Root window; its close_session() tears down the whole session.
        session_tag : str or None
            Data folder name, shown in the title to distinguish concurrent sessions.
        rgcurve : RgCurve or None
            Already-computed Rg curve (from QuickView), if ready -- shown immediately.
            If None, computed here in the background and overlaid once ready.
        score : Score or None
            Already-built Score (from QuickView's Skip path, same decomp), if any --
            reused for "Show Parameters" instead of rebuilding. None on the Upgrade
            path, since the model (and thus the optimizer) has changed.
        back : callable or None
            Shows the Quick Optimization View again (the "Quick View" button); called after this view is closed.
        notices : sequence of str
            What the library said while the model was upgraded (molass-gui#19): shown as the first one with a Details button.
        """
        self._decomp = decomp
        self._trimmed = trimmed
        self._nc = nc
        self._model_info = model_info
        self._ctx = ctx
        self._parent = parent
        self._app_root = app_root
        self._session_tag = session_tag
        self._rgcurve = rgcurve
        self._score = score
        self._back = back
        self._notices = list(notices)
        self._plot_state = None

    def show(self):
        win = tk.Toplevel(self._parent)
        model = model_display_name(self._model_info['model'])
        title = f"Upgraded View \u2014 {model}"
        if self._session_tag:
            title += f"  [{self._session_tag}]"
        win.title(title)
        win.protocol("WM_DELETE_WINDOW", self._app_root.close_session)

        # Header: method + Rigorous button
        hdr = ttk.Frame(win, padding=(8, 4))
        hdr.pack(fill=tk.X)

        self._back_btn = ttk.Button(hdr, text="\u2190 Quick View", command=self._go_back)
        self._back_btn.pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(hdr, text="Method:").pack(side=tk.LEFT)
        self._method_var = tk.StringVar(value='BH')
        ttk.Combobox(hdr, textvariable=self._method_var, values=_METHOD_LABELS,
                     state='readonly', width=8).pack(side=tk.LEFT, padx=4)

        ttk.Label(hdr, text="Jobs:").pack(side=tk.LEFT, padx=(12, 0))
        self._num_jobs_var = tk.StringVar(value=str(_NUM_JOBS_DEFAULT))
        ttk.Spinbox(hdr, textvariable=self._num_jobs_var, from_=1, to=50, width=4,
                   state='readonly').pack(side=tk.LEFT, padx=4)

        self._rig_btn = ttk.Button(hdr, text="Rigorous Optimization\u2026",
                                   command=self._proceed_rigorous, style="Accent.TButton")
        self._rig_btn.pack(side=tk.RIGHT, padx=8)
        if self._rgcurve is None:
            # RigorousView would otherwise start its own concurrent get_rg_curve()
            # on this same decomp if clicked before our own background compute finishes.
            self._rig_btn.state(["disabled"])
        self._params_btn = ttk.Button(hdr, text="Show Parameters\u2026",
                                      command=self._show_parameters, state="disabled")
        self._params_btn.pack(side=tk.RIGHT, padx=8)
        ttk.Button(hdr, text="Export to Notebook\u2026",
                  command=self._export_to_notebook).pack(side=tk.RIGHT, padx=8)
        ttk.Button(hdr, text="Export Data\u2026",
                  command=self._export_data).pack(side=tk.RIGHT, padx=8)
        # Needs the Rg curve (I(0)) -- enabled once it is ready, like Show Parameters.
        self._homog_btn = ttk.Button(hdr, text="Homogeneity\u2026",
                                     command=self._show_homogeneity, state="disabled")
        self._homog_btn.pack(side=tk.RIGHT, padx=8)
        self._continuity_btn = ttk.Button(hdr, text="Continuity\u2026",
                                          command=self._show_continuity, state="disabled")
        self._continuity_btn.pack(side=tk.RIGHT, padx=8)
        self._mass_btn = ttk.Button(hdr, text="Mass\u2026", command=self._show_mass, state="disabled")
        self._mass_btn.pack(side=tk.RIGHT, padx=8)
        if self._rgcurve is not None:
            self._params_btn.state(["!disabled"])
            self._homog_btn.state(["!disabled"])
            self._continuity_btn.state(["!disabled"])
            self._mass_btn.state(["!disabled"])
        self._status_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._status_var, foreground="gray").pack(
            side=tk.LEFT, padx=8)
        self._rg_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._rg_var, foreground="gray").pack(
            side=tk.LEFT, padx=8)
        # which components may front (molass-library#350); for EDM it also decides b in the quick fit (#349)
        ttk.Label(hdr, text=fmt_fronting(self._decomp, show_b=True), foreground="gray").pack(
            side=tk.LEFT, padx=8)

        from molass_gui import notices as notices_module
        self._notice_bar = notices_module.NoticeBar(win, self._notices + notices_module.bound_notices(self._decomp))
        # Show plot_components for the current model; overlay Rg curve immediately if
        # QuickView already computed it, otherwise compute it here in the background.
        result = self._decomp.plot_components(rgcurve=self._rgcurve, rg_cmap='YlGn',
                                              rg_alpha_by_score=True, rg_alpha_power=2.5)
        self._plot_state = embed_plot(win, result.fig)
        self._win = win

        if self._rgcurve is None:
            start_rgcurve_worker(win, self._decomp, self._rg_var, self._on_rgcurve_ready)

    def _go_back(self):
        """Leave this view for the Quick Optimization View, to choose the model again."""
        from molass_gui.plot_embed import close_view
        close_view(self._win, self._plot_state)
        self._back()

    def _on_rgcurve_ready(self, rgcurve):
        self._rgcurve = rgcurve
        result = self._decomp.plot_components(rgcurve=rgcurve, rg_cmap='YlGn',
                                              rg_alpha_by_score=True, rg_alpha_power=2.5)
        self._plot_state = embed_plot(self._win, result.fig, previous=self._plot_state)
        self._rig_btn.state(["!disabled"])
        self._params_btn.state(["!disabled"])
        self._homog_btn.state(["!disabled"])
        self._continuity_btn.state(["!disabled"])
        self._mass_btn.state(["!disabled"])

    def _show_mass(self):
        from molass_gui.mass_dialog import show_mass
        from molass_gui.homogeneity_dialog import _heading
        show_mass(self._win, self._status_var, self._decomp, rgcurve=self._rgcurve,
                  stage=f"Upgraded \u2014 {model_display_name(self._model_info['model'])}",
                  heading=_heading(self._decomp))

    def _show_continuity(self):
        # the verdict uses the data Rg curve only, so it does not depend on the elution model
        from molass_gui.continuity_dialog import show_continuity
        from molass_gui.homogeneity_dialog import _heading
        show_continuity(self._win, self._status_var, self._decomp, rgcurve=self._rgcurve,
                        stage=f"Upgraded \u2014 {model_display_name(self._model_info['model'])}",
                        heading=_heading(self._decomp))

    def _show_homogeneity(self):
        # the analysis does not depend on the elution model; an optimized UV mapping, if this
        # decomposition has one, is offered next to the estimated one
        from molass_gui.homogeneity_dialog import show_homogeneity, _heading
        from molass_gui.homogeneity_logic import optimized_mapping_of
        show_homogeneity(self._win, self._status_var, self._decomp.ssd, self._rgcurve,
                         optimized_mapping=optimized_mapping_of(self._decomp),
                         stage=f"Upgraded \u2014 {model_display_name(self._model_info['model'])}",
                         heading=_heading(self._decomp))

    def _show_parameters(self):
        show_parameters_lazy(self, self._win, self._status_var, self._decomp, self._trimmed)

    def _export_to_notebook(self):
        from molass_gui.notebook_export import export_and_open
        export_and_open(self._ctx, self._win)

    def _export_data(self):
        export_component_data(self._decomp, self._win, rgcurve=self._rgcurve)

    def _proceed_rigorous(self):
        from tkinter import filedialog
        folder = filedialog.askdirectory(
            title="Select output folder for optimization results",
            parent=self._win)
        if not folder:
            return

        model_key     = self._model_info['model']
        pore_dist     = self._model_info['pore_dist']
        ln_pore_sigma = self._model_info['ln_pore_sigma']
        method        = self._method_var.get().lower()
        num_jobs      = int(self._num_jobs_var.get())

        # RigorousView(...).show() below runs synchronously (no background thread): the busy signal
        # (hourglass, message, disabled button) is put on screen before the window is blocked.
        with busy.working(self._win, self._status_var, "Opening the optimization view\u2026",
                          buttons=[self._rig_btn]):
            self._open_rigorous(folder, model_key, pore_dist, ln_pore_sigma, method, num_jobs)
        self._rig_btn.state(["disabled"])    # one run per view, as before
        self._back_btn.state(["disabled"])   # the run is a child window of this view: leaving would stop it

    def _open_rigorous(self, folder, model_key, pore_dist, ln_pore_sigma, method, num_jobs):
        decomp_params = {}
        if getattr(self._ctx, 'proportions', None):
            # Mirrors NaiveView's decomposition choice (custom or auto-detected) so the
            # rigorous-optimization subprocess (RecipeRunner.quick_decomposition(**decomp_params))
            # re-derives the same, correctly-initialized decomposition instead of silently
            # falling back to the unstable default for high-overlap datasets.
            decomp_params['proportions'] = self._ctx.proportions
        elif getattr(self._ctx, 'xr_peakpositions', None):
            decomp_params['xr_peakpositions'] = [int(p) for p in self._ctx.xr_peakpositions]
        # build_pipeline_recipe() is the single shared builder for the core
        # (decomposition/SSD-derived) recipe fields -- including uv_pickat/
        # xr_pickat, captured from self._trimmed (this session's SSD) via its
        # ssd= override, since self._decomp may not carry a .ssd of its own
        # after upgrade(). Using it here instead of a separate hand-built dict
        # is exactly what molass-library#292 asked for, to prevent this GUI's
        # recipe from silently diverging from the library's own again (#291).
        from molass.Rigorous import build_pipeline_recipe
        pipeline_recipe = build_pipeline_recipe(
            self._decomp, method=method, model=model_key, num_components=self._nc,
            decomp_params=decomp_params, ssd=self._trimmed,
            # Always keep the collapse-prevention constraint on; for the naive-view
            # equal-split fallback (peeling couldn't resolve as many peaks as
            # requested), loosen it via constraint_weight instead of disabling it
            # outright -- that split is a patch for the algorithm's own shortfall,
            # not a user choice, so its positions aren't precisely known, but a
            # component drifting hundreds of frames is never acceptable either
            # way (molass-gui#3).
            auto_constraint=True,
            constraint_weight=getattr(self._ctx, 'constraint_weight', None),
        )
        if pore_dist is not None:
            pipeline_recipe['pore_dist'] = pore_dist
        if ln_pore_sigma is not None:
            pipeline_recipe['ln_pore_sigma'] = ln_pore_sigma
        if getattr(self._decomp, 'xr_ranks', None) is not None:
            # Set in QuickView (survives Skip/Upgrade -- see
            # Decomposition.copy_with_new_components()) -- persisted here so
            # it also survives a later Open Existing Analysis reload.
            pipeline_recipe['xr_ranks'] = list(self._decomp.xr_ranks)

        est_kwargs = {
            'pipeline_recipe': pipeline_recipe,
            'num_jobs': num_jobs,
        }

        self._ctx.method = method
        self._ctx.analysis_folder = folder
        self._ctx.num_jobs = num_jobs

        from molass_gui.rigorous_view import RigorousView
        RigorousView(self._decomp, self._trimmed, est_kwargs,
                     analysis_folder=folder, ctx=self._ctx, parent=self._win,
                     app_root=self._app_root, session_tag=self._session_tag,
                     score=self._score).show()
        self._win.withdraw()  # unmap, not just minimize -- iconify() still leaves a taskbar thumbnail
