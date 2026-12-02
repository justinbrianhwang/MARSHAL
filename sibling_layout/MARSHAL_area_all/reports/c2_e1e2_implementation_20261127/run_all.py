"""Run every E2 check and the E1 manifest build; write machine-readable results to results/.

    python run_all.py [--skip-replay]

Order: unit tests -> mutation tests -> differential test -> coverage -> replay (about 10 min) -> trace
reproduction -> E1 manifest. Exits non-zero if a deterministic check fails. Replay gate failures are results,
not errors, and are reported in results/replay_gates.json.
"""
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
RES.mkdir(exist_ok=True)


class _Collect(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rows = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.rows.append(dict(test=test.id(), outcome="pass"))

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.rows.append(dict(test=test.id(), outcome="fail", detail=self._exc_info_to_string(err, test)))

    def addError(self, test, err):
        super().addError(test, err)
        self.rows.append(dict(test=test.id(), outcome="error", detail=self._exc_info_to_string(err, test)))


def unit_tests():
    sys.path.insert(0, str(HERE))
    suite = unittest.defaultTestLoader.loadTestsFromNames(["tests.test_expected", "tests.test_scorer"])
    runner = unittest.TextTestRunner(resultclass=_Collect, verbosity=0, stream=open(RES / "unit_tests.log", "w"))
    r = runner.run(suite)
    out = dict(tests=r.testsRun, passed=sum(x["outcome"] == "pass" for x in r.rows),
               failed=len(r.failures) + len(r.errors), results=r.rows)
    (RES / "unit_tests.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out["failed"] == 0, f"{out['passed']}/{out['tests']} unit tests pass"


def script(*args):
    t0 = time.time()
    r = subprocess.run([sys.executable, *args], cwd=HERE, capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    return r.returncode == 0, f"{' '.join(args)}: {last[:200]} ({time.time() - t0:.0f} s)"


if __name__ == "__main__":
    steps = [("unit", unit_tests), ("mutation", lambda: script("tests/mutation_check.py")),
             ("differential", lambda: script("tests/test_differential.py")),
             ("coverage", lambda: script("tests/coverage_report.py"))]
    if "--skip-replay" not in sys.argv:
        steps += [("replay", lambda: script("replay/run_replay.py", "--streams", "300", "--workers", "8")),
                  ("reproduce", lambda: script("replay/reproduce_trace.py"))]
    steps += [("e1_manifest", lambda: script("e1/build_manifest.py"))]
    summary, ok_all = {}, True
    for name, fn in steps:
        ok, msg = fn()
        summary[name] = dict(ok=ok, message=msg)
        ok_all &= ok
        print(("OK   " if ok else "FAIL ") + msg)
    (RES / "run_all_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    sys.exit(0 if ok_all else 1)
