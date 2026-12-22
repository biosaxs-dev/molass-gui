# molass-gui — AI assistant context

This file ships **inside the installed package** (`pip install molass-gui`),
so it is current for whatever version you have.

Find this file's absolute path at runtime: `python -c "import molass_gui; print(molass_gui.context_path())"`
(or `molass_gui.print_context()` to dump it directly).

`CHANGELOG.md` sits next to this file: per version, what changed in behavior, what was added, and which `molass` /
`molass_legacy` versions it requires.

**Read [`molass`'s `CONTEXT.md`](https://github.com/biosaxs-dev/molass-library/blob/main/molass/CONTEXT.md)
first** for the underlying SEC-SAXS analysis pipeline (`SecSaxsData` →
`trimmed_copy` → `quick_decomposition` → `optimize_rigorously`) — this GUI is
a thin Tkinter wizard over exactly that pipeline, not a separate analysis
engine.

---

## What this package is

A Tkinter GUI console-script (`molass-gui`, entry point `molass_gui.launcher:main`)
that walks a user through the same pipeline as `molass`'s tutorial, one phase
at a time, with live plots at each step.

### Five-phase linear wizard

| Phase | Window | What happens |
|---|---|---|
| 0 Launcher | `launcher.py` | Choose **New Analysis** or **Open Existing Analysis** |
| 1 Setup | `app.py` | Enter/pick the data folder |
| 2 Naive View | `naive_view.py` | `plot_compact` with baseline; **Show trimming…** (`trimming_dialog.py`) draws `plot_trimming` of the trimming the session used (`trimmed.trimming`) on the entire data; **Show mapping…** (`mapping_dialog.py`) draws the UV/XR mapping of that trimming (overlay, matched peak pairs with the fitted line, plausibility numbers); components spinbox pre-filled via `recommend_decomposition_options()`; when the XR/UV mapping rests on >= 3 peaks and rules some detected peaks out (PROTEINS5: 5 of 7), the Peak positions field is pre-filled with the confirmed ones (`recommend_decomposition_options(confirm_with_uv=True)`, needs a molass release with molass-library#382); **Decompose** |
| 3 Quick Optimization View | `quick_view.py` | Review EGH decomposition; pick a column model; **Fronting** choice (Allow all by default / Auto / Forbid: which components may front in the rigorous stage, `fronting_choice.py`; the "Always" box keeps a choice for every new session in `~/.molass-gui/fronting_mode.json`); **Recommend ranks…** (fills the Ranks entry with `recommend_ranks().ranks_with_possible` and shows its text: with molass 1.5.0 or later a component whose second direction is not a c^2 term stays at rank 1, OAGI_INTERPARTICLE gives 2,1); **Upgrade** or **Skip**; **← Naive View** to decompose again |
| 4 Upgraded View | `upgraded_view.py` | Review upgraded decomposition; pick method (BH/DE) and subprocess option; **Rigorous Optimization…**; **← Quick View** to choose another model |
| 5 Rigorous Optimization View | `rigorous_view.py` | 5-panel live monitor (UV/XR/Score/SV-history/Rg-history); auto-starts; **Terminate**/**Resume**; in the resumable state (a stopped run, or Open Existing Analysis) **Continue as new analysis…** (`fork_dialog.py`, rules in `fork_logic.py`; `molass.fork_analysis`, molass-library#396) opens a dialog for a new folder started from the best result under the same or another model (GRM/LKM: optionally near the current curves); **Prepare** shows the score of the start, **Start** opens a new `RigorousView` for the new folder, seeded through `est_kwargs['optimize_extra']`; it hangs from the Tk root, and from then on the close button of the original and of the fork each closes that window alone (`_make_independent`, `_close_own`: a fork's run is not ended by closing the original; the other phase windows still end the whole session); hidden when the installed molass has no `fork_analysis` |

Every phase also has **"Continue in Notebook…"**, which exports the exact
pipeline run so far as a real `.ipynb` and opens it — the escape hatch for
anything needing more flexibility than the wizard offers (see design
principle below).

## Design principle: a simple linear wizard, with one step back before the Rigorous run

The wizard is linear on purpose; flexibility beyond that belongs in a notebook. The one exception (molass-gui#20,
asked for by beamline users) is a **Back** step through the cheap phases that come *before* the Rigorous run: the
**← Naive View** button of the Quick View (to change the components, proportions or peak positions and Decompose again)
and the **← Quick View** button of the Upgraded View (to choose another model). Each destroys the view it is in
(`plot_embed.close_view()`: `plt.close()` + `gc.collect()` on the main thread) and shows the previous one again as it was
left (those windows are only withdrawn, not destroyed); choosing again replaces the result, so the session is still
one line, with no second branch and no windows to compare. Things that must stay true:

- No Back after the Rigorous view has been opened (it is a child window of the Upgraded View; leaving would stop a
  run), and not while an Upgrade or the ranks suggestion runs (a worker thread must not report to a destroyed window).
- The Rg curve survives the round trip: `NaiveView` keeps the queue of the computation and the finished curve and hands
  them to the next `QuickView`; the polling of `attach_rgcurve_worker` stops when its window is gone, leaving the queue
  alone.
- `SessionContext` describes exactly what is on screen: going back undoes what the left views contributed
  (`forget_decomposition()` for the Quick View, `model_info = None` for the Upgraded View), so that "Continue in
  Notebook…" never exports a choice that was undone.

Anything more (comparing several in-flight runs, back from the Rigorous view, re-entrant editing of parameters) is
still **"build it as a notebook workflow instead"** — that's what "Continue in Notebook…" is for. Raise the tradeoff
explicitly before proposing more window/back-navigation controls.

---

## One busy signal (busy.py)

Every operation that takes noticeable time shows the same three things, so that a non-expert can tell that the
program is working and not frozen: a busy **cursor** over the window (hourglass while the window itself is blocked,
arrow with a small hourglass while a background thread works), the **status line** saying what is being done
(`Doing something…`, back to the previous text or the result when over), and the starting **button disabled**.
Use `busy.begin(...)` / `token.end()` around a background thread (give a `key` so that a double click is refused) and
`with busy.working(...)` around work on the main thread. Do not set the status text or disable the button by hand for
this. The Rigorous run keeps its own live display (progress bar during preparation, SV and job label while running).

## What the library says is shown (notices.py)

molass reports problems as `UserWarning`s (fewer components than requested, an implausible component Rg, an implausible
UV/XR mapping). The GUI records them around the library call (`notices.capture()`), adds "Asked for N components, got M"
and shows the first one in a notice bar of the next view with a Details button (`NoticeBar`); nothing pops up. The Decompose step and the mapping
check of the Naive View, the rank-2 Apply of the Quick View and the model upgrade (Quick -> Upgraded View) feed it; a new step that calls a molass
computation can do the same with `capture()` / `build_notices()`. The Rigorous steps do not yet.

When a step fails, `error_dialog.show_error_detail` offers **Copy error report** (`diagnostics.py`, molass-gui#19): the message, the traceback, the warnings raised
in the last two minutes (a hook on `warnings.showwarning` installed by the launcher, plus what `capture()` swallowed; a numerical `RuntimeWarning` often names the
cause that the error text does not) and the versions. The exported notebooks start with a cell that prints the same versions.

## Sharp edges for anyone extending this GUI

### Never touch Tk/matplotlib artifacts from a background thread
Heavy computation (`decomp.score()`, `optimize_rigorously()`, `get_rg_curve()`)
runs on a background thread; anything that draws into a Tk-embedded
`Axes`/canvas, or otherwise mutates Tk widgets, must run on the **main**
thread (via `win.after(...)`), never directly from that background thread.
Violating this crashes the whole process with
`Tcl_AsyncDelete: async handler deleted by the wrong thread` — not a
catchable Python exception, and it kills every window, not just one.

### Always `gc.collect()` after `plt.close()` on an embedded figure
`plot_embed.py`'s `embed_plot()`/`close_dialog_figure()` helpers call
`gc.collect()` immediately after `plt.close(old_fig)` when swapping or
closing an embedded matplotlib figure. matplotlib Figure/Axes/canvas objects
have reference cycles, so `plt.close()` alone doesn't guarantee Tk widget
teardown happens deterministically — without the explicit `gc.collect()`,
teardown can be deferred to whichever thread next triggers a GC pass
(sometimes a background thread), which is the same `Tcl_AsyncDelete` crash
above by a different route. Always use these helpers rather than a bare
`plt.close()` when tearing down an embedded/dialog figure. `RigorousView` also
calls `gc.collect()` on the main thread right before starting the optimizer worker
thread, for the same reason.

### Hard aborts leave diagnostics in `~/.molass`
`launcher.main()` enables `faulthandler` writing to `~/.molass/gui_crash.log`
(every thread's stack on a native abort such as `Tcl_AsyncDelete`), and
`RigorousView._launch` appends one line per launch attempt to
`~/.molass/gui_launches.log`, so a crash before the library writes its own
`RUN_MANIFEST.json` is still visible. Look there first.

### Never `.configure()` a button created before `decomp.score()` runs
Some transitive dependency (`python-tkdnd`/`ttkwidgets`) monkey-patches
`ttk.Widget.configure()` globally as a side effect of `decomp.score()`'s
heavy legacy import. The patch is buggy for widgets that already existed
before it applied, raising `AttributeError`. `.state()`, `.pack()`,
`.pack_forget()`, and creating brand-new widgets are all unaffected. Pattern
used throughout this codebase: pre-create both label/state variants of a
button up front, then swap visibility via `pack()`/`pack_forget()` instead
of calling `.configure()` on it later.

### GUI and notebook-export defaults must agree
Where this GUI pre-fills a value using library logic (e.g. `naive_view.py`'s
components spinbox via `corrected.recommend_decomposition_options()`), the
same logic must be the one actually used, not merely available — a stale
hardcoded default that happens to look similar is a real, previously-shipped
bug class here.

---

## Where to find more

- Design docs: `Copilot/DESIGN_ai_assistant_integration.md`, `Copilot/DESIGN_dropbox_integration.md`, `Copilot/DESIGN_portable_installer.md`
- User documentation (installation, Quick Start walkthrough with screenshots): `docs/` (published at https://biosaxs-dev.github.io/molass-gui/)
- Windows portable zip build: `scripts/build_portable.py` (run via `.github/workflows/build_portable_zip.yml`)
- Main pipeline reference: https://github.com/biosaxs-dev/molass-library (`molass/CONTEXT.md`)
- Source / issues: https://github.com/biosaxs-dev/molass-gui
