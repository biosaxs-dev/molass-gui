"""The fronting choice of the Quick View (molass-library#350): Auto / Allow all / Forbid, headless on a fake decomposition."""
import tkinter as tk
from types import SimpleNamespace

import pytest
from matplotlib.figure import Figure

from molass_gui import fronting_choice, quick_view
from molass_gui.notebook_export import _upgrade_call
from molass_gui.session_context import SessionContext

APP_ROOT = SimpleNamespace(close_session=lambda: None)


class FakeCurve:
    model = "egh"

    def __init__(self, tau_over_sigma):
        self._p = [1.0, 100.0, 10.0, 10.0 * tau_over_sigma]

    def get_params(self):
        return self._p


class FakeDecomp:
    """Two components: the first shows fronting in its EGH fit (tau / sigma -0.35), the second does not (+0.20): OAGI_INTERPARTICLE."""
    num_components = 2
    fronting_flags = None
    _source_decomp = None

    def __init__(self):
        self.xr_ccurves = [FakeCurve(-0.35), FakeCurve(0.20)]
        self.ssd = SimpleNamespace(xr=SimpleNamespace(jv=range(10)))

    def plot_components(self, **kwargs):
        return SimpleNamespace(fig=Figure())

    def get_num_components(self):
        return 2


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no display: {exc}")
    r.withdraw()
    yield r
    r.destroy()


def test_the_default_is_allow_all_unless_a_choice_was_made(monkeypatch):
    monkeypatch.delenv("MOLASS_FRONTING", raising=False)
    ctx = SessionContext("folder")
    assert fronting_choice.initial_mode(ctx) == "allow"
    monkeypatch.setenv("MOLASS_FRONTING", "auto")                      # the environment variable still overrides the GUI default
    assert fronting_choice.initial_mode(ctx) == "auto"
    monkeypatch.setenv("MOLASS_FRONTING", "nonsense")
    assert fronting_choice.initial_mode(ctx) == "allow"
    ctx.fronting_mode = "forbid"
    assert fronting_choice.initial_mode(ctx) == "forbid"


def test_a_choice_becomes_the_flags_of_the_decomposition():
    d = FakeDecomp()
    assert fronting_choice.apply_mode(d, "auto") == [True, False] and d.fronting_flags == [True, False]
    assert fronting_choice.apply_mode(d, "allow") == [True, True] and d.fronting_flags == [True, True]
    assert fronting_choice.apply_mode(d, "forbid") == [False, False] and d.fronting_flags == [False, False]
    assert "component 1" in fronting_choice.note(d, "auto")


def test_the_quick_view_offers_the_choice_and_applies_it(root, monkeypatch):
    monkeypatch.delenv("MOLASS_FRONTING", raising=False)
    ctx = SessionContext("folder")
    d = FakeDecomp()
    view = quick_view.QuickView(d, None, 2, ctx, parent=root, app_root=APP_ROOT, rgcurve="rg")
    view.show()
    assert view._front_row.winfo_manager() == "pack"                  # an EGH decomposition: the row is there
    assert view._fronting_var.get() == "Allow all" and d.fronting_flags == [True, True]      # the GUI starts with all allowed
    assert ctx.fronting_mode == "allow"
    view._fronting_var.set("Auto")
    view._on_fronting_change()
    assert d.fronting_flags == [True, False] and ctx.fronting_mode == "auto"
    assert "component 1" in view._fronting_note_var.get()
    view._fronting_var.set("Allow all")
    view._on_fronting_change()
    assert d.fronting_flags == [True, True] and ctx.fronting_mode == "allow"
    assert "every component" in view._fronting_note_var.get()
    view._model_var.set("EGH \u2192 LKM")                              # LKM cannot front
    assert view._front_row.winfo_manager() == ""
    view._model_var.set("EGH \u2192 EDM")
    assert view._front_row.winfo_manager() == "pack"
    view._win.destroy()


def test_a_choice_made_before_is_applied_to_the_next_decomposition(root, monkeypatch):
    monkeypatch.delenv("MOLASS_FRONTING", raising=False)
    ctx = SessionContext("folder")
    ctx.fronting_mode = "allow"
    d = FakeDecomp()
    view = quick_view.QuickView(d, None, 2, ctx, parent=root, app_root=APP_ROOT, rgcurve="rg")
    view.show()
    assert view._fronting_var.get() == "Allow all" and d.fronting_flags == [True, True]
    view._win.destroy()


def test_a_saved_choice_is_the_default_of_every_new_session(monkeypatch):
    monkeypatch.delenv("MOLASS_FRONTING", raising=False)
    ctx = SessionContext("folder")
    assert fronting_choice.saved_mode() is None and fronting_choice.initial_mode(ctx) == "allow"
    fronting_choice.save_mode("auto")
    assert fronting_choice.saved_mode() == "auto" and fronting_choice.initial_mode(ctx) == "auto"
    ctx.fronting_mode = "forbid"                                      # the choice of this session comes first
    assert fronting_choice.initial_mode(ctx) == "forbid"
    fronting_choice.save_mode("nonsense")                              # ignored
    assert fronting_choice.saved_mode() == "auto"
    fronting_choice.clear_saved_mode()
    assert fronting_choice.saved_mode() is None
    fronting_choice._state_file().parent.mkdir(parents=True, exist_ok=True)
    fronting_choice._state_file().write_text("not json", encoding="utf-8")
    assert fronting_choice.saved_mode() is None                        # an unreadable file is no choice


def test_the_quick_view_applies_the_saved_choice_without_a_click(root, monkeypatch):
    monkeypatch.delenv("MOLASS_FRONTING", raising=False)
    fronting_choice.save_mode("forbid")
    ctx = SessionContext("folder")
    d = FakeDecomp()
    view = quick_view.QuickView(d, None, 2, ctx, parent=root, app_root=APP_ROOT, rgcurve="rg")
    view.show()
    assert view._fronting_var.get() == "Forbid" and d.fronting_flags == [False, False] and ctx.fronting_mode == "forbid"
    assert view._always_var.get() is True
    assert fronting_choice.export_kwarg(ctx) == "fronting='forbid'"      # the exported notebook says so
    view._win.destroy()


def test_the_always_box_keeps_and_follows_the_choice(root, monkeypatch):
    monkeypatch.delenv("MOLASS_FRONTING", raising=False)
    ctx = SessionContext("folder")
    d = FakeDecomp()
    view = quick_view.QuickView(d, None, 2, ctx, parent=root, app_root=APP_ROOT, rgcurve="rg")
    view.show()
    assert view._always_var.get() is False
    view._fronting_var.set("Allow all")
    view._on_fronting_change()
    assert fronting_choice.saved_mode() is None                         # a choice alone is for this session
    view._always_var.set(True)
    view._on_always_change()
    assert fronting_choice.saved_mode() == "allow"
    view._fronting_var.set("Forbid")                                    # while "Always" is on, the kept choice follows
    view._on_fronting_change()
    assert fronting_choice.saved_mode() == "forbid"
    view._always_var.set(False)
    view._on_always_change()
    assert fronting_choice.saved_mode() is None
    view._win.destroy()


def test_the_row_is_absent_when_the_decomposition_has_no_policy(root):
    view = quick_view.QuickView(SimpleNamespace(ssd=SimpleNamespace(xr=SimpleNamespace(jv=range(10))), plot_components=lambda **k: SimpleNamespace(fig=Figure()),
                                                get_num_components=lambda: 2), None, 2, SessionContext("folder"), parent=root, app_root=APP_ROOT, rgcurve="rg")
    view.show()
    assert view._front_row.winfo_manager() == ""
    view._win.destroy()


def test_the_exported_notebook_states_the_choice():
    edm = {"model": "edm", "pore_dist": None, "ln_pore_sigma": None}
    assert _upgrade_call(edm, "decomp_edm", "fronting='allow'") == "decomp_edm = decomp.upgrade('edm', fronting='allow')"
    assert _upgrade_call(edm, "decomp_edm") == "decomp_edm = decomp.upgrade('edm')"
    sdm = {"model": "sdm", "pore_dist": None, "ln_pore_sigma": None}
    assert _upgrade_call(sdm, "decomp_sdm", "fronting='allow'") == "decomp_sdm = decomp.upgrade('sdm')"
    ctx = SessionContext("folder")
    assert fronting_choice.export_kwarg(ctx) == ""
    ctx.fronting_mode = "forbid"
    assert fronting_choice.export_kwarg(ctx) == "fronting='forbid'"
