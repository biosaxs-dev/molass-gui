"""Launcher — Phase 0: choose New Analysis vs Open Existing Analysis.

This is the actual Tk root for the whole session. Every other window
(App/NaiveView/QuickView/UpgradedView/RigorousView, or the "Open Existing
Analysis" path) is a Toplevel built with parent=self, app_root=self --
close_session() here tears down whichever branch is currently open.
"""
import tkinter as tk
from tkinter import ttk


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        from molass_gui import dpi, get_version
        dpi.init(self)   # after dpi.enable() in main(): the scale factor for what is fixed in pixels
        title = "Molass %s" % get_version()
        self.title(title)
        self.resizable(False, False)
        self._configure_style()
        self._build_ui()
        self.update_idletasks()
        # widen if needed so the titlebar text isn't clipped by content width; the title bar
        # is drawn at the system DPI, so px() (which follows --ui-scale) alone is not enough
        width = max(self.winfo_reqwidth(), dpi.px(320), dpi.titlebar_width(self, title))
        self.geometry("%dx%d" % (width, self.winfo_reqheight()))
        self.protocol("WM_DELETE_WINDOW", self.close_session)

    def close_session(self):
        """Close every window that belongs to this session in one action --
        wired to the close button of the root AND every child phase window,
        so closing any one of them tears down the whole session, not just itself.
        Confirms first if a long-running job (e.g. rigorous optimization) is
        active anywhere in the session (see window_tree.confirm_and_close)."""
        from molass_gui.window_tree import confirm_and_close
        if confirm_and_close(self):
            import sys
            sys.exit(0)

    def _configure_style(self):
        # 'clam' honors custom background/foreground on TButton, unlike the
        # native 'vista' theme -- needed for Accent/Danger to actually show.
        # Applied once here since ttk.Style is process-global, not per-window --
        # every Toplevel built from this root (App, NaiveView, ..., RigorousView)
        # picks it up automatically.
        style = ttk.Style(self)
        style.theme_use('clam')

        style.configure('Accent.TButton', background='#2563eb', foreground='white',
                         padding=6)
        # 'disabled' must precede 'active' -- ttk matches state specs in list
        # order, and the button is still 'active' (mouse still hovering right
        # after the click that disabled it) as well as 'disabled' at that
        # moment, so 'disabled' has to win the match or the background stays
        # looking enabled even though the text correctly turns gray.
        style.map('Accent.TButton',
                  background=[('disabled', '#93b4f5'), ('active', '#1d4ed8')])

        style.configure('Danger.TButton', background='#dc2626', foreground='white',
                         padding=6)
        style.map('Danger.TButton',
                  background=[('disabled', '#eba6a6'), ('active', '#b91c1c')])

        # For secondary actions (e.g. QuickView's Ranks "Apply") that shouldn't
        # be as visually loud as Accent/Danger, but still need a pressed state
        # that isn't just a grayscale darkening of plain TButton -- easy to
        # mistake for "disabled" if you don't already know it's a press. A
        # distinct color family (blue-tinted, not gray) makes "disabled" vs
        # "being pressed" unambiguous at a glance, same principle as Accent/
        # Danger above.
        style.configure('Secondary.TButton', background='#eff6ff', foreground='#1e3a8a',
                         padding=6)
        # 'pressed' (mouse button actually held down) must precede 'active'
        # (just hovering) for the same reason 'disabled' precedes 'active'
        # above -- both flags are set at once while clicking, and ttk uses the
        # first matching entry. Without a separate 'pressed' entry, hover and
        # click looked identical (only one non-normal shade existed).
        style.map('Secondary.TButton',
                  background=[('disabled', '#f3f4f6'), ('pressed', '#1e3a8a'), ('active', '#bfdbfe')],
                  foreground=[('disabled', '#9ca3af'), ('pressed', 'white')])

    def _build_ui(self):
        f = ttk.Frame(self, padding=24)
        f.pack(fill=tk.BOTH, expand=True)

        ttk.Label(f, text="Molass", font=("", 14, "bold")).pack(pady=(0, 4))
        ttk.Label(f, text="What would you like to do?", foreground="gray").pack(
            pady=(0, 16))

        ttk.Button(f, text="New Analysis", command=self._new_analysis,
                  style="Accent.TButton", width=28).pack(pady=6)
        ttk.Button(f, text="Open Existing Analysis", command=self._open_existing,
                  width=28).pack(pady=6)

    def _new_analysis(self):
        from molass_gui.app import App
        App(parent=self, app_root=self).show()
        self.withdraw()  # unmap, not just minimize -- keeps only the child on the taskbar

    def _open_existing(self):
        from molass_gui.view_analysis import ViewAnalysisView
        ViewAnalysisView(parent=self, app_root=self).show()
        self.withdraw()


def _enable_crash_log():
    """Dump every thread's Python stack to ~/.molass/gui_crash.log on a hard abort.

    Native aborts such as ``Tcl_AsyncDelete: async handler deleted by the wrong thread``
    kill the process without a Python traceback; faulthandler turns them into a stack dump
    that shows which thread/object was involved (molass-gui#9). Failure to set this up
    must never prevent the GUI from starting.
    """
    try:
        import faulthandler
        import os
        import datetime
        folder = os.path.join(os.path.expanduser("~"), ".molass")
        os.makedirs(folder, exist_ok=True)
        global _crash_log_file
        _crash_log_file = open(os.path.join(folder, "gui_crash.log"), "a", buffering=1)
        _crash_log_file.write("--- molass-gui started %s pid=%d ---\n"
                              % (datetime.datetime.now().isoformat(timespec="seconds"), os.getpid()))
        faulthandler.enable(file=_crash_log_file, all_threads=True)
    except Exception:
        pass


_crash_log_file = None  # kept open for the lifetime of the process (faulthandler writes to it on a crash)


def _ensure_std_streams():
    """Give sys.stdout/sys.stderr a destination when there is no console.

    Under ``pythonw.exe`` (what the portable ``molass-gui.bat`` uses) both are ``None``, so any
    ``tqdm`` progress bar or logging stream handler in molass raises
    ``AttributeError: 'NoneType' object has no attribute 'write'`` (seen as "Rg error: ..." in
    Quick View). The output goes to ``~/.molass/gui.log``; if that cannot be opened, it is discarded.
    """
    import sys
    if sys.stdout is not None and sys.stderr is not None:
        return
    import os
    try:
        folder = os.path.join(os.path.expanduser("~"), ".molass")
        os.makedirs(folder, exist_ok=True)
        stream = open(os.path.join(folder, "gui.log"), "a", buffering=1, encoding="utf-8", errors="replace")
    except Exception:
        stream = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def main():
    _ensure_std_streams()
    from molass_gui import diagnostics
    diagnostics.install_warning_log()       # the warnings of this process, for the error report (molass-gui#19)
    import argparse
    from molass_gui import dpi
    parser = argparse.ArgumentParser()
    parser.add_argument("--dropbox-support", action="store_true",
                        help="Enable Dropbox folder auto-detection/sync (experimental, off by default)")
    parser.add_argument("--develop", action="store_true",
                        help="Enable immature features (SDM (lognormal), rank Suggest button)")
    parser.add_argument("--no-anomaly-handling", action="store_true",
                        help="Do not exclude an irregular UV end from the trimming/mapping (to observe the "
                             "anomaly itself; molass's default is to handle it)")
    parser.add_argument("--no-dpi-aware", action="store_true",
                        help="Let Windows scale the windows (blurry on a high-resolution screen) instead of "
                             "drawing them at the screen's own resolution")
    parser.add_argument("--ui-scale", default=dpi.DEFAULT_UI_SCALE, metavar="X",
                        help="Size of the windows: 1.0 (default) is the size on a 100%% display, 'auto' follows "
                             "the Windows display scaling (e.g. 1.5 at 150%%), or a number such as 1.25")
    args = parser.parse_args()
    try:
        dpi.set_ui_scale(args.ui_scale)
    except ValueError as exc:
        parser.error(f"--ui-scale: {exc}")

    if not args.no_dpi_aware:
        dpi.enable()    # before the first Tk window

    if args.no_anomaly_handling:
        # trimming runs in this process (see app.py), so the global option is enough
        from molass.Global.Options import set_molass_options
        try:
            set_molass_options(anomaly_handling=False)
        except ValueError:
            parser.error("the installed molass has no anomaly handling (option 'anomaly_handling'); "
                         "--no-anomaly-handling is not needed")

    _enable_crash_log()
    from molass_gui import feature_flags
    feature_flags.DROPBOX_SUPPORT_ENABLED = args.dropbox_support
    feature_flags.DEVELOP_MODE_ENABLED = args.develop

    Launcher().mainloop()


if __name__ == "__main__":
    main()
