"""Run c2_stage4/runner/run_s4.py and fail on any infrastructure failure it does not report in its exit code.

    $PY c2_stage4/handoff/run_checked.py [--resume] -- <run_s4.py arguments>

The frozen runner exits 0 even when a child episode crashed, timed out or wrote no row, and it silently skips any
planned episode whose folder already holds a row without exception (resume). This wrapper:
  - refuses to start if any planned episode folder already exists, unless --resume is given (no mixing of old and new
    results in one output folder);
  - streams the runner's output and exits 1 if the runner's exit code is non-zero, a child printed "NO ROW" or
    "TIMEOUT", a ROW line reports an exception, or a planned episode has no c2_row.json afterwards.
A behaviour failure (e.g. the vehicle did not stop) is not an infrastructure failure and does not change the exit code;
behaviour is evaluated afterwards by smoke_eval.py. Episodes are never rerun automatically.
"""
import argparse
import os
import itertools
import json
import subprocess
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
RUNNER = Path(os.environ.get("RUN_CHECKED_RUNNER") or WS / "c2_stage4" / "runner" / "run_s4.py")  # override: tests only


def planned(args):
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--systems", nargs="+", default=["pid"])
    ap.add_argument("--scenarios", nargs="+", default=["gs_stop"])
    ap.add_argument("--conditions", nargs="+", default=["A", "C", "D"])
    ap.add_argument("--seeds", nargs="+", type=int, default=[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--source", default="privileged")
    a, _ = ap.parse_known_args(args)
    out = Path(a.out)
    return [out / f"s4_{a.source}_{s}_{sc}_{c}_s{sd}"
            for sd, sc, s, c in itertools.product(a.seeds, a.scenarios, a.systems, a.conditions)]


def main():
    argv = sys.argv[1:]
    if "--" not in argv:
        raise SystemExit("usage: run_checked.py [--resume] -- <run_s4.py arguments>")
    i = argv.index("--")
    resume, rargs = "--resume" in argv[:i], argv[i + 1:]
    eps = planned(rargs)
    pre = [e for e in eps if e.exists()]
    if pre and not resume:
        print(f"REFUSED: {len(pre)} planned episode folder(s) already exist, e.g. {pre[0]}; use a new --out")
        return 2
    p = subprocess.Popen([sys.executable, str(RUNNER), *rargs], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    problems = []
    for line in p.stdout:
        print(line, end="", flush=True)
        if line.startswith("NO ROW") or line.startswith("TIMEOUT"):
            problems.append(line.strip()[:200])
        elif line.startswith("ROW "):
            try:
                row = json.loads(line[4:].split(" wall=")[0])
                if row.get("exception"):
                    problems.append(f"exception: {line.strip()[:200]}")
            except ValueError:
                problems.append(f"unparseable ROW line: {line.strip()[:200]}")
    rc = p.wait()
    if rc != 0:
        problems.append(f"runner exit code {rc}")
    problems += [f"no c2_row.json: {e.name}" for e in eps if not (e / "c2_row.json").exists()]
    for x in problems:
        print("INFRA-FAIL:", x)
    print(f"run_checked: {len(eps)} planned, {len(problems)} infrastructure problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
