"""What a bug report needs (molass-gui#19): the error, its traceback, the warnings that were raised just before it, and the versions.

A failure in a numerical step is often announced by a ``RuntimeWarning`` (an overflow, an invalid value) that is printed to a stderr nobody reads, while the
error text itself ("SVD did not converge") does not name the cause. This module keeps the recent warnings of the process in a small log (a hook on
``warnings.showwarning``; :func:`notices.capture` adds the ones it records) and builds one text from them: the "Copy error report" of the error dialog.
Tk-free.
"""
import collections
import os
import platform
import sys
import time
import traceback
import warnings

REPORT_SECONDS = 120        # warnings this much older than the error are not part of its report
_LOG = collections.deque(maxlen=60)
_state = {"original": None}


def log_warning(category, message, filename="", lineno=0, when=None):
    """Record one warning in the log (also called by :func:`notices.capture` for what it swallows)."""
    name = category.__name__ if isinstance(category, type) else str(category)
    where = f"{os.path.basename(str(filename))}:{lineno}" if filename else ""
    _LOG.append((time.time() if when is None else when, name, str(message).strip(), where))


def install_warning_log():
    """Keep the warnings of this process in the log, still printing them as before. Safe to call twice."""
    if _state["original"] is not None:
        return
    original = warnings.showwarning

    def showwarning(message, category, filename, lineno, file=None, line=None):
        log_warning(category, message, filename, lineno)
        return original(message, category, filename, lineno, file, line)

    _state["original"] = original
    warnings.showwarning = showwarning


def uninstall_warning_log():
    if _state["original"] is not None:
        warnings.showwarning = _state["original"]
        _state["original"] = None


def clear_warning_log():
    _LOG.clear()


def recent_warnings(seconds=REPORT_SECONDS, now=None):
    """``[(time, category, message, where)]`` of the last ``seconds`` seconds, oldest first, without immediate repeats."""
    now = time.time() if now is None else now
    out = []
    for item in _LOG:
        if now - item[0] <= seconds and not (out and out[-1][1:3] == item[1:3]):
            out.append(item)
    return out


def _git_commit(folder):
    import subprocess
    try:
        if not os.path.exists(os.path.join(os.path.dirname(folder), ".git")):
            return None
        done = subprocess.run(["git", "-C", folder, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=3)
        return done.stdout.strip() or None
    except Exception:
        return None


def environment_text():
    """The versions and where they come from, as lines of text: molass, molass-gui, molass_legacy, Python, the platform."""
    lines = []
    try:
        import molass_gui
        lines.append(f"molass-gui {molass_gui.__version__}")
    except Exception as exc:
        lines.append(f"molass-gui: unknown ({exc})")
    try:
        import molass
        info = molass.version_info() if hasattr(molass, "version_info") else None
        lines.append(f"molass {molass.__version__}" + (f" (from {info.source}; pip metadata {info.metadata_version})" if info is not None else ""))
        folder = os.path.dirname(molass.__file__)
        commit = _git_commit(folder)
        lines.append(f"  path: {folder}" + (f" (git {commit})" if commit else ""))
    except Exception as exc:
        lines.append(f"molass: unknown ({exc})")
    try:
        from importlib.metadata import version
        lines.append(f"molass_legacy {version('molass_legacy')}")
    except Exception:
        pass
    lines.append(f"Python {platform.python_version()} on {platform.platform()}")
    return "\n".join(lines)


def build_error_report(message, exc_info=None, seconds=REPORT_SECONDS, now=None):
    """One text for a bug report: the message, the traceback (when ``exc_info`` is given), the warnings of the last ``seconds`` seconds and the versions."""
    lines = ["molass-gui error report", "", "Error:", str(message).strip(), ""]
    if exc_info is not None and exc_info[0] is not None:
        lines += ["Traceback:", "".join(traceback.format_exception(*exc_info)).rstrip(), ""]
    recent = recent_warnings(seconds, now)
    if recent:
        lines.append(f"Warnings raised in the last {seconds} s (oldest first):")
        for when, category, text, where in recent:
            lines.append(f"  [{category}] {text}" + (f"  ({where})" if where else ""))
        lines.append("")
    lines += ["Environment:", environment_text()]
    return "\n".join(lines)


def environment_source():
    """The first code cell of an exported notebook: the versions this session ran with (molass-gui#19). Guarded: an older molass has no ``version_info``."""
    return (
        "# The versions this session ran with: include them when you report a problem\n"
        "import os, platform, sys\n"
        "import molass\n"
        "print(molass.version_info() if hasattr(molass, 'version_info') else f'molass {molass.__version__}')\n"
        "try:\n"
        "    import subprocess\n"
        "    folder = os.path.dirname(molass.__file__)\n"
        "    if os.path.exists(os.path.join(os.path.dirname(folder), '.git')):\n"
        "        print('git commit:', subprocess.run(['git', '-C', folder, 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, timeout=3).stdout.strip())\n"
        "except Exception:\n"
        "    pass\n"
        "try:\n"
        "    import molass_gui\n"
        "    print('molass-gui', molass_gui.__version__)\n"
        "except ImportError:\n"
        "    print('molass-gui: not installed here')\n"
        "print('Python', platform.python_version(), 'on', platform.platform())"
    )
