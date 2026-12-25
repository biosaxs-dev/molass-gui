# molass_gui changelog

Newest first. This file ships inside the installed package, next to `CONTEXT.md`
(`os.path.join(os.path.dirname(molass_gui.__file__), "CHANGELOG.md")`). The GUI is a Tkinter wizard over the `molass`
pipeline; what a menu or button does is a `molass` call, listed in `CONTEXT.md`. Issue numbers are of
`biosaxs-dev/molass-gui` unless written out. Versions before 0.7.0: see the GitHub Releases.

Headings: **Changed (behavior)**, **Added**, **Requires**.

## 0.8.3 (2026-12-25)

Headline: notices for actionable parameter bounds and a clipped rigorous start.

### Added
- **Notice for a parameter on a bound that may need attention** (biosaxs-dev/molass-library#478): the Upgraded View shows the entries of `decomp.bound_report()` where a component wants to front, has collapsed (`c_inj` on its floor) or the shared `e` is on the edge of its range. `b = 0` / `tau = 0` of a component that may not front is expected and not shown.
- **Notice when a rigorous run started outside the optimizer's bounds** (the library's warning; the start is clipped).

### Requires
- `molass>=1.6.0`, `molass_legacy>=1.7.7`.

## 0.8.2 (2026-12-22)

Headline: the Quick View starts with Fronting: Allow all (and asks the quick EGH fit for `refine_tau`), a kept Fronting choice, and **Recommend ranks…** that no longer fills rank 2 for a component whose second direction is not a c^2 term.

### Changed (behavior)
- **Recommend ranks… fills the Ranks entry with the new `ranks_with_possible` of molass 1.5.0** (biosaxs-dev/molass-library#487): a component whose second direction reads `not_c2` is kept at rank 1 even when the Guinier-region rule says `possible`, and the text of the dialog shows the verdict per component and the low-q ratio. OAGI_INTERPARTICLE now gives **2,1** (it gave 2,2, which makes the Rg of the second component 28.1 A against 24.9 A at rank 1; with 2,1 the rigorous EDM run reaches SV 89.3 and 24.9 A, molass-researcher experiments 90 and 96). With an older molass the entry is filled as before.
- **The Quick View starts with Fronting: Allow all** (it was Auto): a component that the quick EGH fit shows as not fronting is no longer pinned at `tau >= 0` / `b >= 0` for the upgrade and the rigorous stage unless you choose Auto or Forbid (OAGI_INTERPARTICLE: Auto pinned component 2, whose rigorous fit then fronts; molass-researcher experiments 79, 88, 90). The order of the start is: the choice made in this session, the kept choice (the "Always" box), `MOLASS_FRONTING` if set, else Allow all. The choice is stated in the exported notebook (`fronting='allow'`).
- **Allow all also asks the quick EGH fit for `refine_tau`** (needs molass 1.5.0, biosaxs-dev/molass-library#486; with an older molass the quick fit is as before): the default quick EGH fit can leave a fronting component with a tail (OAGI_INTERPARTICLE component 2: tau / sigma +0.20 against -0.6 with the refinement). It applies to the plain default decomposition (no typed proportions or peak positions) and to the decomposition made after the choice; a choice changed in the Quick View does not refit. Effect on a rigorous run (OAGI_INTERPARTICLE, ranks 2,1, EDM, 10 jobs, molass-researcher experiment 96): the start SV is 87.3 against about 85.8, the final SV the same (89.26 against 89.28); on one data set only.

### Added
- **"Always" next to the Fronting choice of the Quick View**: with the box checked, the mode shown is kept in `~/.molass-gui/fronting_mode.json` and is the choice of every new session (for example to keep Auto or Forbid). While the box is on, changing the choice changes the kept one; unchecking it removes the file.

### Requires
- `molass>=1.5.0`, `molass_legacy>=1.7.6`.

## 0.8.1 (2026-12-16)

Headline: a **Fronting** choice in the Quick View (Auto / Allow all / Forbid) instead of an environment variable, a start-estimate choice in the fork dialog, and the end of a session when its last window closes.

### Changed (behavior)
- **Closing the last independent window under a hidden launcher ends the session** (#33): the Open Existing Analysis result window closed alone but left the hidden launcher root, so `mainloop` kept running and the console needed Ctrl+C.
- **Resume uses a new optimizer seed for every job of the folder** (biosaxs-dev/molass-library#460).

### Added
- **A Fronting choice in the Quick View** (#34): `Fronting: Auto | Allow all | Forbid` with a note of what Auto reads from the quick EGH fit (OAGI_INTERPARTICLE: the quick fit shows component 1 fronting and not component 2, which the rigorous fit then pins; "Allow all" lets it front: SV 89.3 against 86.9 after 10 jobs of the EDM run, molass-researcher experiment 90). It sets the flags of the decomposition (the upgrade, the recipe, the rigorous bounds, the header), is kept when the data are decomposed again, is hidden for SDM / LKM / GRM, and is stated in the exported notebook. The default is what molass decides (`MOLASS_FRONTING` or Auto).
- **A start-estimate choice in the fork dialog for an EDM fork** ("Automatic (follows the fronting of the source)", Default, no tailing `b <= 0`), the library's warnings about the estimate and the displacement note (biosaxs-dev/molass-library#471) in the Prepare preview, and a hint when the start is far below the source.

### Requires
- `molass>=1.4.2`, `molass_legacy>=1.7.5`.

## 0.8.0 (2026-12-03)

Headline: **Recommend ranks…** in the Quick View, and a **Copy error report** that carries the traceback, the warnings raised just before the error and the versions.

### Changed (behavior)
- **Applying Ranks = 2 in the Quick View leads with the impact** (#26): a row of its own under the header (not the header's status line, where it widened the
  window) says how much the correction changes the Rg
  (`Ranks = 2: Rg 35.2 -> 34.2 A (-2.8 %, adaptive fit); 30.3 -> 33.4 A (+10.4 %, from the lowest q) | 2 checks flagged (see the notice)`), from
  `decomposition.rank2_report()`. With a `molass` that has the findings (biosaxs-dev/molass-library#423) the notice bar lists each check in plain
  language, what it affects and what to check, with the library's own text under it; it says that a finding is not a risk level (the thresholds are
  provisional). With an older `molass` the generic notice of #25 stays, and a missing or failing report never breaks applying the ranks.
- **Applying Ranks in the Quick View shows what molass says** (#25): the warnings of the rank-2 (interparticle) correction (the concentration
  refinement ended at a bound, B/A exceeds the hard-core envelope, K is small, ...) go to the notice bar below the header, with a
  plain-language first line and the library's texts under Details; they go away when the ranks are applied without a rank-2 component.
  A rank-2 component without the stated error (a `ValueError` of `molass` naming the cause, biosaxs-dev/molass-library#421) leaves
  the earlier ranks in place and says why in the status line, instead of an unhandled error.

### Added
- **"Copy error report" in the error dialog** (#19): next to Copy to Clipboard, one text with the message, the traceback (when there is one), the warnings of the last two minutes (the library's
  numerical `RuntimeWarning`s often name the cause that the error text does not, e.g. a zero elution curve behind "SVD did not converge") and the versions (molass-gui, molass with its source and
  git commit when it is a checkout, molass_legacy, Python, the platform). The launcher keeps a small log of the process's warnings for it. Dialogs that are not about a failure (the notices) do not offer it.
- **The warnings of the model upgrade are shown** (#19): the Quick -> Upgraded step is recorded like the Decompose step, and the Upgraded View has the notice bar with the first one and a Details button.
- **Both exported notebooks start with a cell that prints the versions** (#19): `molass.version_info()` (guarded for an older molass), the git commit of a source checkout, `molass_gui.__version__` and Python.
  A sidecar file with the data path and the session settings is not written.
- **"Recommend ranks…" in the Quick View** (#32): when the installed `molass` provides `Decomposition.recommend_ranks()`, show the per-component recommendation and fill the existing ranks field. The user still presses **Apply** to change the decomposition. The field gets rank 2 for "recommended" and "possible" components (`ranks_with_possible`; "possible" is labeled as such in the report). Hidden when the API is unavailable. The first version does not include the Guinier plot; that is `Decomposition.plot_guinier_extensibility()` of molass 1.4.0, not yet in the GUI.
- **The "Second direction…" dialog leads with a plain verdict** (#31): one coloured line above the report text, from the verdict of `second_direction_report()`
  (biosaxs-dev/molass-library#424): "No second direction above the noise" (no evidence either way), "A baseline-like direction is present: undetermined",
  "The extra signal behaves like a c^2 term (concentration dependent, one species)" (an interparticle effect or an association: not proof), "…only partly a c^2 term"
  or "…is not a c^2 term". The text below starts with the verdict and its meaning (the library's own `repr`), so Copy to Clipboard gives the same. The colours
  are neutral on purpose (no verdict is good or bad). With a `molass` without the verdict the dialog is as before.
- **"Second direction…" button in the Quick View** (#30): in the row under the header, shown from the start for a single component when the installed molass has
  `Decomposition.second_direction_report()` (molass-library#417). It opens the report (SNR, baseline direction, the time-side indicators against the reference
  ranges) in the read-only dialog with Copy; it is evidence for telling an interparticle c² term from a second species (the verdict of #31 comes on top). The row is now always
  present when the button is, and the rank-2 summary, report button and method box wait inside it for a rank-2 component. One component only: `frames=` is not offered.
- **`--develop`: choose the rank-2 method in the Quick View** (#29): a "Method: soft-bounded | bounded (clip)" box in the row of the rank-2 summary (after the ranks
  were applied with a rank-2 component) calls `decomp.set_rank2_method(...)` and applies the ranks again, so the plots, the summary, the notices and the report are
  those of the chosen method. The soft-bounded LRF is the default and the validated one; the Bounded LRF is for comparison. The choice is kept in the session
  context (`rank2_method`, reset by Naive View, not written to recipe.json) and the exported notebook writes `decomp.set_rank2_method('bounded')` after the ranks.
  Hidden without `--develop` or with a `molass` that has no `set_rank2_method`.
- **The exported notebook shows what the rank-2 correction did** (#28): when the Ranks contain 2, a cell right after the one that applies them prints
  `decomp.rank2_report()` (guarded for a `molass` without it), with a note on `set_rank2_method('bounded')`. Without a rank-2 component the export is unchanged.
- **Rank-2 report...** button in the Quick View (#27), in the row of the rank-2 summary (it exists only with a rank-2 component, and the header keeps its
  width): opens `decomposition.rank2_report()` as read-only monospace text with **Copy to Clipboard**, to paste into a status record or a mail. It is the
  report computed when the ranks were applied; nothing can be edited (it shows what the data support, it is not a tuning panel).

### Requires
`molass>=1.4.0`, `molass_legacy>=1.7.4`, Python 3.9 to 3.14 as before. Windows portable zip: `molass-gui-0.8.0-portable-win64.zip` on the
GitHub Release.

## 0.7.0 (2026-11-18)

Headline: **Continue as new analysis...** starts a new analysis from the best result under the same or another elution model,
and the result windows are independent of each other.

### Changed (behavior)
- **Closing a result window, a forked window or the window it was forked from closes that window only**, not the whole session
  (it asks first if its own optimization is running). The other phase windows (Naive, Quick, Upgraded) and the launcher still
  end the whole session.
- **Open Existing Analysis** keeps its dialog on screen, with the current stage ("Loading the data", "Trimming", ...), until the
  result window is drawn; the new window opens only then, and a failed load comes back to the dialog with the message. Before,
  the dialog disappeared and a blank window waited for minutes.
- The Rg curve is computed in a child process (biosaxs-dev/molass-library#400), so Tk drawing is no longer slowed down while
  it runs (#23). With a `molass` before 1.3.0 it falls back to a thread.
- The folder box and the Recent list of the folder pickers are as wide as the longest recent path.

### Added
- **Continue as new analysis...** in the result view (for a loaded result or a stopped run): a dialog for the new folder, the model
  (GRM or LKM may start near the current curves), the method and the number of jobs; **Prepare** shows the score of the start,
  **Start** opens a live window for the new folder, seeded from the best result (`molass.fork_analysis`, biosaxs-dev/molass-library#396).
  The button is hidden when the installed `molass` has no `fork_analysis`.
- Naive View: **Show trimming...** (the trimming the session used, on the entire data) and **Show mapping...** (the UV/XR mapping
  of the trimming: overlay, matched peak pairs with the fitted line, plausibility numbers).

### Requires
`molass>=1.3.0`, `molass_legacy>=1.7.3`, Python 3.9 to 3.14 as before. Windows portable zip: `molass-gui-0.7.0-portable-win64.zip` on the
GitHub Release.
