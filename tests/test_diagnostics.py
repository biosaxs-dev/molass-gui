"""molass-gui#19: what a bug report needs: the traceback, the warnings raised just before the error, the versions; and the warnings of the upgrade step."""
import time
import tkinter as tk
import warnings
from types import SimpleNamespace

import pytest
from matplotlib.figure import Figure

from molass_gui import diagnostics, notices, quick_view, upgraded_view
from molass_gui.session_context import SessionContext


@pytest.fixture
def warning_log():
    diagnostics.clear_warning_log()
    diagnostics.install_warning_log()
    yield
    diagnostics.uninstall_warning_log()
    diagnostics.clear_warning_log()


def test_the_warning_log_records_what_is_raised_and_still_calls_the_hook_it_replaced():
    called = []
    previous = warnings.showwarning
    warnings.showwarning = lambda message, category, filename, lineno, file=None, line=None: called.append(str(message))
    diagnostics.clear_warning_log()
    diagnostics.install_warning_log()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            warnings.warn("overflow encountered in exp", RuntimeWarning)
        recent = diagnostics.recent_warnings()
        assert [(c, m) for _, c, m, _ in recent] == [("RuntimeWarning", "overflow encountered in exp")] and ":" in recent[0][3]
        assert called == ["overflow encountered in exp"]                   # the original hook still runs (the warning is printed as before)
    finally:
        diagnostics.uninstall_warning_log()
        warnings.showwarning = previous
        diagnostics.clear_warning_log()


def test_capture_hands_what_it_swallows_to_the_log(warning_log):
    with notices.capture() as caught:
        warnings.warn("invalid value encountered in divide", RuntimeWarning)
        warnings.warn("implausible Rg", UserWarning)
    assert caught == ["implausible Rg"]                                    # only user warnings become notices
    assert [m for _, _, m, _ in diagnostics.recent_warnings()] == ["invalid value encountered in divide", "implausible Rg"]


def test_recent_warnings_drop_old_and_repeated_entries(warning_log):
    now = time.time()
    diagnostics.log_warning(RuntimeWarning, "old", when=now - 1000)
    diagnostics.log_warning(RuntimeWarning, "again", when=now - 5)
    diagnostics.log_warning(RuntimeWarning, "again", when=now - 4)
    diagnostics.log_warning(UserWarning, "again", when=now - 3)
    got = diagnostics.recent_warnings(120, now=now)
    assert [(c, m) for _, c, m, _ in got] == [("RuntimeWarning", "again"), ("UserWarning", "again")]


def test_the_error_report_has_the_message_traceback_warnings_and_versions(warning_log):
    diagnostics.log_warning(RuntimeWarning, "invalid value encountered in divide", "SoftBoundedLrf.py", 120)
    try:
        raise ValueError("SVD did not converge")
    except ValueError:
        import sys
        report = diagnostics.build_error_report("SVD did not converge", exc_info=sys.exc_info())
    assert report.startswith("molass-gui error report") and "SVD did not converge" in report
    assert "Traceback:" in report and "ValueError" in report
    assert "[RuntimeWarning] invalid value encountered in divide  (SoftBoundedLrf.py:120)" in report
    assert "molass-gui " in report and "molass " in report and "Python " in report
    plain = diagnostics.build_error_report("just a message")
    assert "Traceback:" not in plain and "Environment:" in plain


def _dialog_buttons(root):
    dlg = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
    found = []

    def walk(widget):
        for child in widget.winfo_children():
            if child.winfo_class() == "TButton":
                found.append(child)
            walk(child)
    walk(dlg)
    return {b.cget("text"): b for b in found}


def test_the_error_dialog_copies_a_report_with_the_traceback(root, warning_log):
    from molass_gui.error_dialog import show_error_detail
    diagnostics.log_warning(RuntimeWarning, "overflow encountered in exp")
    try:
        raise ValueError("zero elution curve")
    except ValueError:
        show_error_detail(root, None, "zero elution curve", title="Upgrade failed")
    buttons = _dialog_buttons(root)
    assert "Copy error report" in buttons and "Copy to Clipboard" in buttons
    buttons["Copy error report"].invoke()
    copied = root.clipboard_get()
    assert "Traceback:" in copied and "zero elution curve" in copied and "overflow encountered in exp" in copied
    buttons["Copy to Clipboard"].invoke()
    assert root.clipboard_get() == "zero elution curve"                   # the plain copy is unchanged


def test_a_dialog_that_is_not_about_a_failure_has_no_report_button(root):
    from molass_gui.error_dialog import show_error_detail
    show_error_detail(root, None, "1. Asked for 5 components, got 3.", title="Notices from molass", report=False)
    assert "Copy error report" not in _dialog_buttons(root)


class UpgradeDecomp:
    def __init__(self, warn=None, runtime_warn=None, error=None):
        self.warn, self.runtime_warn, self.error = warn, runtime_warn, error
        self.ssd = SimpleNamespace(xr=SimpleNamespace(jv=range(10)))

    def plot_components(self, **kwargs):
        return SimpleNamespace(fig=Figure())

    def get_num_components(self):
        return 2

    def upgrade(self, model_key, **kwargs):
        if self.runtime_warn:
            warnings.warn(self.runtime_warn, RuntimeWarning)
        if self.warn:
            warnings.warn(self.warn, UserWarning)
        if self.error:
            raise ValueError(self.error)
        return self


def _pump(root, done, seconds=8):
    """Run the Tk main loop until ``done()``: the worker hands its result over with ``after``, which needs the loop (as in the app)."""
    from test_naive_view_smoke import run_loop
    run_loop(root, done, timeout=seconds)


def _upgrade_view(root, decomp):
    ctx = SessionContext("folder")
    view = quick_view.QuickView(decomp, None, 2, ctx, parent=root, app_root=SimpleNamespace(close_session=lambda: None), rgcurve="rg",
                                back=lambda rgcurve: None)
    view.show()
    view._model_var.set(next(label for label, key, _ in quick_view._MODEL_OPTIONS if key != 'egh'))
    return view


def test_the_warnings_of_the_upgrade_step_reach_the_next_view(root, monkeypatch, warning_log):
    seen = {}

    class StubView:
        def __init__(self, *args, **kwargs):
            seen.update(kwargs)

        def show(self):
            seen["shown"] = True
    monkeypatch.setattr(upgraded_view, "UpgradedView", StubView)
    view = _upgrade_view(root, UpgradeDecomp(warn="component(s) 2 look physically implausible", runtime_warn="overflow encountered in exp"))
    view._upgrade()
    _pump(root, lambda: seen.get("shown"))
    assert seen["notices"] == ["component(s) 2 look physically implausible"]
    assert any(m == "overflow encountered in exp" for _, _, m, _ in diagnostics.recent_warnings())     # the swallowed warning is for the error report


def test_an_upgrade_that_fails_hands_its_exception_to_the_error_dialog(root, monkeypatch, warning_log):
    import molass_gui.error_dialog as error_dialog
    shown = []
    monkeypatch.setattr(error_dialog, "show_error_detail", lambda win, status_var, message, title="", prefix="", exc=None, report=True: shown.append((message, title, exc)))
    view = _upgrade_view(root, UpgradeDecomp(runtime_warn="invalid value encountered in divide", error="SVD did not converge"))
    view._upgrade()
    _pump(root, lambda: shown)
    message, title, exc = shown[0]
    assert (message, title) == ("SVD did not converge", "Upgrade failed") and isinstance(exc, ValueError) and exc.__traceback__ is not None


def test_the_upgraded_view_shows_the_notices_of_its_step(root, monkeypatch):
    monkeypatch.setattr(upgraded_view, "fmt_fronting", lambda *a, **k: "")
    model_info = {"model": "edm", "pore_dist": None, "ln_pore_sigma": None}
    view = upgraded_view.UpgradedView(UpgradeDecomp(), None, 2, model_info, SessionContext("folder"), parent=root,
                                      app_root=SimpleNamespace(close_session=lambda: None), rgcurve="rg", back=lambda: None,
                                      notices=["implausible Rg", "second"])
    view.show()
    assert view._notice_bar.notices == ["implausible Rg", "second"] and "implausible Rg" in view._notice_bar.label.cget("text")
    quiet = upgraded_view.UpgradedView(UpgradeDecomp(), None, 2, model_info, SessionContext("folder"), parent=root,
                                       app_root=SimpleNamespace(close_session=lambda: None), rgcurve="rg", back=lambda: None)
    quiet.show()
    assert quiet._notice_bar.frame is None
