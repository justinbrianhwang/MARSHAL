"""Dependency trace for the hand-off check.

Every file a Python process opens (including module imports) is checked against HANDOFF_TRACE_FORBID: one or more
path prefixes separated by ";" (the original working trees). Prefixes in HANDOFF_TRACE_ALLOW (";"-separated) are
exempt, e.g. a simulator install that is a declared external dependency. Hits are appended to HANDOFF_TRACE_LOG, one
path per line, so a run from a hand-off copy shows whether it still reads anything from the original trees. Every
traced process first writes one line starting with "# TRACE_ACTIVE" (pid, interpreter, script), so a log with
activation lines and no path lines proves the hook was loaded and saw no forbidden read.

Loading:
  - analysis scripts: put this folder on PYTHONPATH (inherited by child processes that keep PYTHONPATH);
  - episode children: the runner replaces PYTHONPATH for each child, so for a traced driving run, load the hook from
    the interpreter itself, by adding a one-line .pth file to its site-packages folder:
        import sys; sys.path.insert(0, r"<this folder>"); import sitecustomize
    (only in a test environment; the hook does nothing unless both HANDOFF_TRACE_FORBID and HANDOFF_TRACE_LOG are set).
"""
import os
import sys


def _prefixes(var):
    return [x.replace("\\", "/").rstrip("/").lower() for x in os.environ.get(var, "").split(";") if x.strip()]


_FORBID, _ALLOW = _prefixes("HANDOFF_TRACE_FORBID"), _prefixes("HANDOFF_TRACE_ALLOW")
_LOG = os.environ.get("HANDOFF_TRACE_LOG")
_seen = set()


def _hook(event, args):
    if event != "open" or not args or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    try:
        p = os.path.abspath(os.fsdecode(args[0])).replace("\\", "/")
    except Exception:  # noqa: BLE001
        return
    q = p.lower()
    if p in _seen or not any(q.startswith(f + "/") for f in _FORBID) or any(q.startswith(a + "/") for a in _ALLOW):
        return
    _seen.add(p)
    try:
        with open(_LOG, "a", encoding="utf-8") as fh:
            fh.write(p + "\n")
    except Exception:  # noqa: BLE001
        pass


if _FORBID and _LOG and not getattr(sys, "_handoff_trace_on", False):
    sys._handoff_trace_on = True
    try:                                       # one activation line per traced process, so an empty run is provable
        with open(_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"# TRACE_ACTIVE pid={os.getpid()} exe={sys.executable} argv0={(sys.argv or [''])[0]!r} "
                     f"forbid={';'.join(_FORBID)} allow={';'.join(_ALLOW)}" + "\n")
    except Exception:  # noqa: BLE001
        pass
    sys.addaudithook(_hook)
