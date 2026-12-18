"""The fronting choice of the Quick View: which components may have a fronting peak in the rigorous stage (molass-library#350).

Without a choice the library decides (``'auto'``: a component may front only where the quick EGH fit shows it, or what the environment
variable ``MOLASS_FRONTING`` says). That evidence can miss a fronting peak (OAGI_INTERPARTICLE, component 2: tau / sigma +0.20 in the quick fit,
about -0.7 in the rigorous one, molass-researcher experiments 79, 88), so the choice is shown and can be changed here instead of through an
environment variable. The choice is a mode (``'auto'``, ``'allow'``, ``'forbid'``), resolved to one bool per component on the decomposition
(``fronting_flags``), from which the upgrade, the recipe (``fronting``), the rigorous bounds and the header read it.

The choice can be made permanent ("Always" in the Quick View): the mode is then kept in ``~/.molass-gui/fronting_mode.json`` and is
the choice of every new session, so that 'Allow all' does not have to be set again (and cannot be forgotten) for every analysis.
The order is: the choice made in this session, the saved choice, ``MOLASS_FRONTING`` if set, else 'Allow all' (the GUI's own default).
"""
import json
import os
from pathlib import Path

CHOICES = (("auto", "Auto"), ("allow", "Allow all"), ("forbid", "Forbid"))
LABELS = [label for _mode, label in CHOICES]
_MODES = tuple(mode for mode, _label in CHOICES)
_STATE_DIR = Path.home() / ".molass-gui"


def _state_file():
    return _STATE_DIR / "fronting_mode.json"


def saved_mode():
    """The mode kept for every new session, or ``None`` when there is none (or the file cannot be read)."""
    try:
        mode = json.loads(_state_file().read_text(encoding="utf-8")).get("mode")
    except (OSError, ValueError, AttributeError):
        return None
    return mode if mode in _MODES else None


def save_mode(mode):
    """Keep ``mode`` for every new session; a failure to write is not an error of the analysis."""
    if mode not in _MODES:
        return
    try:
        _STATE_DIR.mkdir(parents=True, exist_ok=True)
        _state_file().write_text(json.dumps({"mode": mode}), encoding="utf-8")
    except OSError:
        pass


def clear_saved_mode():
    try:
        _state_file().unlink()
    except OSError:
        pass


def mode_of_label(label):
    return next((mode for mode, text in CHOICES if text == label), "auto")


def label_of_mode(mode):
    return next((text for m, text in CHOICES if m == mode), "Auto")


DEFAULT_MODE = "allow"      # the GUI starts with every component allowed to front: a component pinned by a quick fit that cannot see its fronting misleads from the start


def initial_mode(ctx):
    """The choice already made in this session, else the saved choice, else ``MOLASS_FRONTING`` if it is set, else ``DEFAULT_MODE`` ('allow')."""
    mode = getattr(ctx, "fronting_mode", None)
    if mode in _MODES:
        return mode
    mode = saved_mode()
    if mode:
        return mode
    env = os.environ.get("MOLASS_FRONTING", "").strip().lower()
    return env if env in _MODES else DEFAULT_MODE


def quick_fit_can_refine_tau():
    """Whether the installed molass knows ``quick_decomposition(refine_tau=...)`` (molass-library#486)."""
    try:
        from molass.LowRank.QuickOptions import KNOWN_KWARGS
        return "refine_tau" in KNOWN_KWARGS
    except Exception:
        return False


def available(decomp):
    """Whether the decomposition has a fronting policy (an EGH / EDM decomposition of a molass that knows it)."""
    try:
        from molass.Rigorous.FrontingPolicy import resolve_fronting
        return resolve_fronting(decomp, "auto") is not None
    except Exception:
        return False


def apply_mode(decomp, mode):
    """Resolve ``mode`` to the flags of ``decomp`` and store them on it; returns the flags."""
    from molass.Rigorous.FrontingPolicy import resolve_fronting
    flags = resolve_fronting(decomp, mode)
    decomp.fronting_flags = flags
    return flags


def note(decomp, mode):
    """One short text: what the choice means for this decomposition."""
    from molass.Rigorous.FrontingPolicy import describe, resolve_fronting
    if mode == "allow":
        return "every component may front"
    if mode == "forbid":
        return "no component may front"
    try:
        return f"from the quick EGH fit: {describe(resolve_fronting(decomp, 'auto'))} may front"
    except Exception:
        return ""


def export_kwarg(ctx):
    """``fronting=...`` for the exported notebook when the user made a choice, else the empty string (the library default)."""
    mode = getattr(ctx, "fronting_mode", None)
    return f"fronting={mode!r}" if mode in ("auto", "allow", "forbid") else ""
