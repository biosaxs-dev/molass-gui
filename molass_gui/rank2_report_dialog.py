"""Rank-2 report dialog (molass-gui#27): ``repr(decomposition.rank2_report())`` in a read-only monospace text with a Copy button, to paste into a
status record or a mail. The report is the one computed when the ranks were applied; nothing is recomputed here and nothing can be edited
(the report shows what the data support, it is not a tuning panel)."""
import tkinter as tk
from tkinter import ttk

from molass_gui.dpi import geometry

# The colour of the verdict line (molass-gui#31). Neutral on purpose: no verdict is "good" or "bad", c2 is not a finding of an interparticle effect.
VERDICT_COLORS = {"none": "#555555", "baseline": "#b45309", "c2": "#1d4ed8", "unclear": "#b45309", "not_c2": "#6b21a8"}


def report_text(report):
    """The text of the report, or ``""`` when there is none."""
    return repr(report) if report else ""


def verdict_line(report):
    """``(headline, colour)`` of the plain verdict of a second-direction report (molass-library#424), or ``None`` for a report without one
    (an older molass): the dialog is then as before."""
    verdict = getattr(report, "verdict", None)
    headline = getattr(report, "headline", None)
    if verdict not in VERDICT_COLORS or not isinstance(headline, str) or not headline:
        return None
    return headline[0].upper() + headline[1:], VERDICT_COLORS[verdict]


def show_rank2_report(win, text, heading=None, title="Rank-2 report", verdict=None):
    """Open the dialog with *text*; returns the Toplevel. *verdict* is ``(headline, colour)``: one line above the text."""
    dlg = tk.Toplevel(win)
    dlg.title(title)
    dlg.geometry(geometry(900, 520))
    dlg.transient(win)

    if heading:
        ttk.Label(dlg, text=heading).pack(anchor=tk.W, padx=8, pady=(8, 0))
    if verdict:
        dlg.verdict_label = ttk.Label(dlg, text=verdict[0], foreground=verdict[1], font="TkDefaultFont 11 bold", wraplength=860, justify=tk.LEFT)
        dlg.verdict_label.pack(anchor=tk.W, padx=8, pady=(8, 0))
    frame = ttk.Frame(dlg, padding=8)
    frame.pack(fill=tk.BOTH, expand=True)
    box = tk.Text(frame, wrap=tk.WORD, height=16, font="TkFixedFont")
    scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=box.yview)
    box.configure(yscrollcommand=scrollbar.set)
    box.insert("1.0", text)
    box.configure(state=tk.DISABLED)          # still selectable and copyable with Ctrl+C
    box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    def _copy():
        dlg.clipboard_clear()
        dlg.clipboard_append(text)

    btns = ttk.Frame(dlg, padding=(8, 0, 8, 8))
    btns.pack(fill=tk.X)
    ttk.Button(btns, text="Copy to Clipboard", command=_copy).pack(side=tk.LEFT)
    ttk.Button(btns, text="Close", command=dlg.destroy).pack(side=tk.RIGHT)
    dlg.copy = _copy
    dlg.text_widget = box
    return dlg
