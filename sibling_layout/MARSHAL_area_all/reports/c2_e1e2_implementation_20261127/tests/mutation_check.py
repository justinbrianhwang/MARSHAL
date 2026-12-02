"""Mutation tests: each mutant injects one plausible defect into a copy of manager.py; the independent expected-output
tests (tests/test_expected.py) must detect every mutant.

    python tests/mutation_check.py      -> results/mutation_results.json
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SRC = (HERE / "directive_state" / "manager.py").read_text(encoding="utf-8")

MUTANTS = {
    "M01 no duplicate filter": ("elif o.qid in s.seen_qids or (o.source, o.tau) in s.seen_src_tau:", "elif False:"),
    "M02 no out-of-order filter": ("elif o.tau < s.newest_tau:", "elif False:"),
    "M03 no stale filter": ("elif o.rho - o.tau > p.alpha_max:", "elif False:"),
    "M04 UNOBSERVED treated as valid NONE_SEEN": ('            if o.cls == "UNOBSERVED":\n                reason = "UNOBSERVED"',
                                                  '            if o.cls == "UNOBSERVED":\n                o = Observation(o.qid, o.source or "A", "NONE_SEEN", o.tau, o.rho, o.q)'),
    "M05 release needs any member, not all": ("all(self._released(x, t) for x in s.members)",
                                              "any(self._released(x, t) for x in s.members)"),
    "M06 no release freshness horizon": ("if not tail or tail[-1].tau < t - self.p.H_r:", "if not tail:"),
    "M07 no outside-STOP check on release": ("for x in s.members) and \\\n                not self._outside_stop_recent(t):",
                                             "for x in s.members):"),
    "M08 STOP weakened on one observation": ("ok = len(tail) == p.m_p and all(x.cls == c for x in tail) and not self._outside_stop_recent(t)",
                                             "ok = True"),
    "M09 join times not reset on conflict": ("        for x in s.members:\n            s.members[x] = t\n", ""),
    "M10 never enters HOLDING": ('elif s.mode == "ACTIVE" and s.directive == "STOP" and speed < p.v_stop:', "elif False:"),
    "M11 retirement may drop the only member": ("and len(s.members) >= 2:", "and len(s.members) >= 1:"),
    "M12 candidate never expires": ('if s.mode == "CANDIDATE" and t - s.candidate[2] > p.W_c:', "if False:"),
    "M13 release counts PROCEED from before the join": ("        j = self._since(source)\n", "        j = float('-inf')\n"),
    "M14 one PROCEED releases": ("last_p, last_n = tail[-self.p.m_p:], tail[-self.p.m_n:]",
                                 "last_p, last_n = tail[-1:], tail[-self.p.m_n:]"),
    "M15 NONE_SEEN span not required": ("and last_n[-1].tau - last_n[0].tau >= self.p.T_rel)", ")"),
}


def run(mutant_src):
    tmp = Path(tempfile.mkdtemp())
    try:
        pkg = tmp / "directive_state"
        pkg.mkdir()
        (pkg / "manager.py").write_text(mutant_src, encoding="utf-8")
        shutil.copy(HERE / "directive_state" / "__init__.py", pkg / "__init__.py")
        env = dict(os.environ, DS_PATH=str(tmp))
        r = subprocess.run([sys.executable, "-m", "unittest", "tests.test_expected"], cwd=HERE, env=env,
                           capture_output=True, text=True)
        tail = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ""
        failed = [ln.split("(")[0].replace("FAIL: ", "").replace("ERROR: ", "").strip()
                  for ln in r.stderr.splitlines() if ln.startswith(("FAIL:", "ERROR:"))]
        return r.returncode != 0, tail, failed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    base_killed, base_tail, _ = run(SRC)
    assert not base_killed, f"unmutated code fails the tests: {base_tail}"
    out = {}
    for name, (old, new) in MUTANTS.items():
        assert SRC.count(old) == 1, f"mutation anchor not unique or missing: {name}"
        killed, tail, failed = run(SRC.replace(old, new))
        out[name] = dict(detected=killed, summary=tail, failing_tests=failed)
        print(("DETECTED " if killed else "SURVIVED ") + name, "|", tail, "|", ", ".join(failed[:4]))
    res = dict(mutants=len(out), detected=sum(v["detected"] for v in out.values()), results=out)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "mutation_results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"{res['detected']}/{res['mutants']} mutants detected")
    sys.exit(0 if res["detected"] == res["mutants"] else 1)
