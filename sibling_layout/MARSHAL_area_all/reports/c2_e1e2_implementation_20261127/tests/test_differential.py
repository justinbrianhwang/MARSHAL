"""Differential test: the E2 manager vs the executable specification (a different encoding of the same tables).

    python tests/test_differential.py [--quick]

Compares, tick by tick, the fired row of every arrival, the fired clock row and the abstract state
(mode, directive, source set, candidate). Uses the specification's own test parameters. Writes
results/differential.json. Agreement shows the two encodings match; it cannot show that the table itself is right,
which is what tests/test_expected.py and the replay oracle are for.
"""
import importlib.util
import itertools
import json
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from directive_state import DirectiveStateManager, Observation, Params  # noqa: E402

SPEC_PATH = HERE.parent / "contribution2_research_design_20261126" / "directive_state_spec.py"
_sp = importlib.util.spec_from_file_location("spec", SPEC_PATH)
spec = importlib.util.module_from_spec(_sp)
_sp.loader.exec_module(spec)
SP = spec.P
PARAMS = Params(alpha_max=SP["alpha_max"], H=SP["H"], W_c=SP["W_c"], H_r=SP["H_r"],
                theta=tuple(SP["theta"].items()), theta_rej=SP["theta_rej"], m_p=SP["m_p"], m_n=SP["m_n"],
                T_rel=SP["T_rel"], v_stop=SP["v_stop"])


def to_obs(o):
    return Observation(o.qid, o.src, o.cls, o.tau, o.rho, o.q)


def abstract_spec(s):
    return (s.mode, s.d, frozenset(s.src), s.cand)


def abstract_mgr(m):
    x = m.snapshot()
    return (x["mode"], x["directive"], frozenset(x["sources"]), x["candidate"])


def compare(events):
    """events: list of (t, [spec Obs], v, detour_done). Returns None or a mismatch description."""
    s, m = spec.S(), DirectiveStateManager(PARAMS)
    for i, (t, arr, v, dd) in enumerate(events):
        log = []
        s = spec.tick(s, t, arr, v, detour_done=dd, log=log)
        n0 = len(m.records)
        m.step(t, [to_obs(o) for o in arr], v, detour_done=dd)
        new = m.records[n0:]
        mine = [r["row"] for r in new if r["kind"] == "arrival"]
        clock = [r["row"] for r in new if r["kind"] == "clock"]
        theirs, their_clock = log[:-1], [] if log[-1] == "NOOP" else [log[-1]]
        if mine != theirs or clock != their_clock or abstract_spec(s) != abstract_mgr(m):
            return dict(step=i, spec_rows=log, impl_rows=mine + clock, spec_state=str(abstract_spec(s)),
                        impl_state=str(abstract_mgr(m)),
                        events=[(e[0], [(o.qid, o.src, o.cls, o.tau, o.rho, o.q) for o in e[1]], e[2], e[3])
                                for e in events[:i + 1]])
    return None


def exhaustive(depth):
    n, bad = 0, []
    letters = len(spec.alphabet(0, 0))
    for word in itertools.product(range(letters), repeat=depth):
        ev, t = [], 0.0
        for i, w in enumerate(word):
            t += 0.5
            e = spec.alphabet(t, i)[w]
            ev.append((t, [e] if isinstance(e, spec.Obs) else [], 0.0 if e == "stopveh" else 5.0, False))
        r = compare(ev)
        n += 1
        if r:
            bad.append(r)
            if len(bad) >= 5:
                break
    return n, bad


def randomised(n, length, seed=0):
    rng, bad = random.Random(seed), []
    for _ in range(n):
        ev, t, prev = [], 0.0, []
        for i in range(length):
            t = round(t + rng.choice([0.05, 0.5, 1.0]), 2)
            arr = []
            for j in range(rng.choice([0, 0, 1, 2])):
                cls = rng.choice(sorted(spec.D_ACT + spec.REL + spec.NOSRC + ("UNOBSERVED",)))
                src = None if cls in spec.NOSRC + ("UNOBSERVED",) else rng.choice("ABC")
                tau = round(t - rng.choice([0, 0, 0.3, 1.0, 2.0]), 2)
                arr.append(spec.Obs(i * 10 + j, src, cls, tau, t, rng.choice([0.4, 0.7, 1.0])))
            if prev and rng.random() < 0.1:
                o = rng.choice(prev)
                arr.append(spec.Obs(o.qid, o.src, o.cls, o.tau, t, o.q))  # redelivery
            prev += arr
            ev.append((t, arr, rng.choice([0.0, 5.0]), rng.random() < 0.05))
        r = compare(ev)
        if r:
            bad.append(r)
            if len(bad) >= 5:
                break
    return n, bad


if __name__ == "__main__":
    quick = "--quick" in sys.argv
    t0 = time.time()
    n_ex, bad_ex = exhaustive(3 if quick else 5)
    n_r, bad_r = randomised(2000 if quick else 20000, 40)
    out = dict(spec=str(SPEC_PATH.relative_to(HERE.parent)), exhaustive_depth=3 if quick else 5,
               exhaustive_traces=n_ex, random_traces=n_r, random_length=40,
               mismatches=len(bad_ex) + len(bad_r), first_mismatches=(bad_ex + bad_r)[:5],
               seconds=round(time.time() - t0, 1))
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "differential.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "first_mismatches"}))
    if out["mismatches"]:
        print(json.dumps(out["first_mismatches"][0], indent=1)[:3000])
        sys.exit(1)
