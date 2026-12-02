"""Regression tests for run_checked.py with a fake runner (no simulator).

    $PY c2_stage4/handoff/tests/test_run_checked.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WRAP = HERE.parent / "run_checked.py"
FAKE = r'''
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
out = Path(a[a.index("--out") + 1]); mode = os.environ["FAKE_MODE"]
ep = out / "s4_privileged_pid_gs_stop_A_s1"
if mode in ("ok", "behaviour_fail", "exception", "no_row_file", "resume"):
    ep.mkdir(parents=True, exist_ok=True)
    exc = "RuntimeError()" if mode == "exception" else None
    if mode != "no_row_file":
        (ep / "c2_row.json").write_text(json.dumps({"exception": exc, "terminated_reason": "x"}))
    print("ROW " + json.dumps({"system": "pid", "exception": exc, "terminated_reason": "x"}) + " wall=1s")
elif mode == "no_row":
    print("NO ROW s4_privileged_pid_gs_stop_A_s1 rc=7 boom wall=1s")
elif mode == "timeout":
    print("TIMEOUT s4_privileged_pid_gs_stop_A_s1")
elif mode == "rc":
    ep.mkdir(parents=True, exist_ok=True)
    (ep / "c2_row.json").write_text(json.dumps({"exception": None, "terminated_reason": "x"}))
    sys.exit(3)
'''
ARGS = ["--systems", "pid", "--scenarios", "gs_stop", "--conditions", "A", "--source", "privileged", "--seeds", "1"]
CASES = [  # (id, mode, pre-existing episode, --resume, expected exit)
    ("R01", "ok", False, False, 0),
    ("R02", "behaviour_fail", False, False, 0),
    ("R03", "no_row", False, False, 1),
    ("R04", "timeout", False, False, 1),
    ("R05", "exception", False, False, 1),
    ("R06", "rc", False, False, 1),
    ("R07", "no_row_file", False, False, 1),
    ("R08", "ok", True, False, 2),
    ("R09", "resume", True, True, 0),
]


def main():
    base = Path(tempfile.mkdtemp(prefix="run_checked_tests_"))
    fake = base / "fake_runner.py"
    fake.write_text(FAKE, encoding="utf-8")
    n = 0
    for cid, mode, pre, resume, want in CASES:
        out = base / cid
        if pre:
            (out / "s4_privileged_pid_gs_stop_A_s1").mkdir(parents=True)
            (out / "s4_privileged_pid_gs_stop_A_s1" / "c2_row.json").write_text('{"exception": null}')
        env = dict(os.environ, RUN_CHECKED_RUNNER=str(fake), FAKE_MODE=mode)
        cmd = [sys.executable, str(WRAP), *(["--resume"] if resume else []), "--", *ARGS, "--out", str(out)]
        p = subprocess.run(cmd, env=env, capture_output=True, text=True)
        ok = p.returncode == want
        n += ok
        last = (p.stdout.strip().splitlines() or [""])[-1]
        print(f"{cid} {'ok ' if ok else 'BAD'} mode={mode:15s} rc={p.returncode} (want {want}) {last}")
    print(f"{n}/{len(CASES)} as expected")
    return 0 if n == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main())
