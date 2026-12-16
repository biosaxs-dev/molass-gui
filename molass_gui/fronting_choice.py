"""The fronting choice of the Quick View: which components may have a fronting peak in the rigorous stage (molass-library#350).

Without a choice the library decides (``'auto'``: a component may front only where the quick EGH fit shows it, or what the environment
variable ``MOLASS_FRONTING`` says). That evidence can miss a fronting peak (OAGI_INTERPARTICLE, component 2: tau / sigma +0.20 in the quick fit,
about -0.7 in the rigorous one, molass-researcher experiments 79, 88), so the choice is shown and can be changed here instead of through an
environment variable. The choice is a mode (``'auto'``, ``'allow'``, ``'forbid'``), resolved to one bool per component on the decomposition
(``fronting_flags``), from which the upgrade, the recipe (``fronting``), the rigorous bounds and the header read it.
"""

CHOICES = (("auto", "Auto"), ("allow", "Allow all"), ("forbid", "Forbid"))
LABELS = [label for _mode, label in CHOICES]


def mode_of_label(label):
    return next((mode for mode, text in CHOICES if text == label), "auto")


def label_of_mode(mode):
    return next((text for m, text in CHOICES if m == mode), "Auto")


def initial_mode(ctx):
    """The choice already made in this session, else the library's default mode (``MOLASS_FRONTING`` or ``'auto'``)."""
    mode = getattr(ctx, "fronting_mode", None)
    if mode in ("auto", "allow", "forbid"):
        return mode
    try:
        from molass.Rigorous.FrontingPolicy import default_mode
        return default_mode()
    except Exception:
        return "auto"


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
