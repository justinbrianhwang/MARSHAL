"""State-transition coverage of the E2 manager over the test suites and a replay sample.

    python tests/coverage_report.py   -> results/coverage.json, results/COVERAGE.md

Counts, per source of exercise: fired rows, (mode, observation class, row) triples, filter outcomes and
mode-to-mode transitions, and lists the reachable (mode, class) pairs that were never exercised.
"""
import json
import random
import sys
import unittest
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "replay"))
import directive_state.manager as mgr  # noqa: E402

INSTANCES = []
_orig_init = mgr.DirectiveStateManager.__init__


def _tracking_init(self, *a, **k):
    _orig_init(self, *a, **k)
    INSTANCES.append(self)


def collect(label, fn):
    INSTANCES.clear()
    mgr.DirectiveStateManager.__init__ = _tracking_init
    try:
        fn()
    finally:
        mgr.DirectiveStateManager.__init__ = _orig_init
    rows, triples, filt, trans = Counter(), Counter(), Counter(), Counter()
    for m in INSTANCES:
        for r in m.records:
            rows[r["row"]] += 1
            b, a = r["before"], r["after"]
            bm = f'{b["mode"]}({b["directive"]})' if b["directive"] else b["mode"]
            am = f'{a["mode"]}({a["directive"]})' if a["directive"] else a["mode"]
            if r["kind"] == "arrival":
                triples[(b["mode"], r["cls"], r["row"])] += 1
                filt[r["filter"]] += 1
            if bm != am:
                trans[(bm, am, r["row"])] += 1
    return label, dict(instances=len(INSTANCES), rows=rows, triples=triples, filters=filt, transitions=trans)


def unit():
    suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_expected")
    unittest.TextTestRunner(stream=open("nul" if sys.platform == "win32" else "/dev/null", "w")).run(suite)


def random_streams():
    from directive_state import Observation, Params
    rng = random.Random(7)
    classes = ["STOP", "SLOW", "DETOUR_LEFT", "PROCEED", "NONE_SEEN", "NO_AUTHORITY", "OTHER_TARGET", "UNOBSERVED"]
    for params in (mgr.Params(), mgr.Params(T_ret=10.0)):
        for _ in range(3000):
            m = mgr.DirectiveStateManager(params)
            t, q = 0.0, 0
            for _ in range(40):
                t = round(t + rng.choice([0.25, 0.5, 1.5]), 3)
                arr = []
                for _ in range(rng.choice([0, 1, 1, 2])):
                    c = rng.choice(classes)
                    src = None if c in ("NO_AUTHORITY", "OTHER_TARGET", "UNOBSERVED") else rng.choice("AB")
                    tau = round(t - rng.choice([0, 0, 0.5, 2.0, 4.0]), 3)
                    q += 1
                    arr.append(Observation(q, src, c, tau, t, rng.choice([0.5, 1.0])))
                m.step(t, arr, rng.choice([0.0, 5.0]), detour_done=rng.random() < 0.05)


def replay_sample():
    import run_replay as rr
    for sid in rr.SCHEDULES:
        for e in rr.ERRORS:
            for cfg in rr.CONFIGS:
                for i in range(10):
                    rng = random.Random(f"cov|{sid}|{e}|{cfg}|{i}")
                    rr.simulate(rr.SCHEDULES[sid], rr.CONFIGS[cfg], rr.generate(rr.SCHEDULES[sid], e, 0.05, rng))


if __name__ == "__main__":
    parts = [collect("independent expected-output tests", unit), collect("random streams (3000 x 2 configs)", random_streams),
             collect("replay sample (10 streams per schedule x error x config, p_id 0.05)", replay_sample)]
    all_rows = ["I1", "I2", "C1", "C2", "C3", "C4", "A1", "A2", "A3", "A4", "K1", "K2", "K3", "K4", "NOOP", "DISCARD"]
    modes = ["IDLE", "CANDIDATE", "ACTIVE", "HOLDING"]
    classes = ["STOP", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT", "PROCEED", "NONE_SEEN", "NO_AUTHORITY", "OTHER_TARGET",
               "UNOBSERVED"]
    total_pairs = Counter()
    for _, d in parts:
        for (mo, c, _r), n in d["triples"].items():
            total_pairs[(mo, c)] += n
    unexercised = [f"{mo}/{c}" for mo in modes for c in classes if (mo, c) not in total_pairs]
    out = dict(parts={lbl: dict(instances=d["instances"], rows=dict(d["rows"]), filters=dict(d["filters"]),
                                transitions={" -> ".join(k[:2]) + f" [{k[2]}]": v for k, v in d["transitions"].items()},
                                triples={"/".join(k): v for k, v in d["triples"].items()}) for lbl, d in parts},
               rows_never_fired=[r for r in all_rows if not any(d["rows"].get(r) for _, d in parts)],
               mode_class_pairs_exercised=len(total_pairs), mode_class_pairs_total=len(modes) * len(classes),
               mode_class_pairs_unexercised=unexercised)
    (HERE / "results" / "coverage.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    lines = ["# State-transition coverage", "", "| Row | " + " | ".join(lbl for lbl, _ in parts) + " |",
             "|---|" + "---|" * len(parts)]
    for r in all_rows:
        lines.append(f"| {r} | " + " | ".join(str(d["rows"].get(r, 0)) for _, d in parts) + " |")
    lines += ["", f"Rows never fired: {out['rows_never_fired'] or 'none'}.",
              f"(mode, class) pairs exercised: {len(total_pairs)} of {len(modes) * len(classes)}; unexercised: "
              f"{', '.join(unexercised) or 'none'}.", "", "## Mode transitions observed (all sources)", "",
              "| From | To | Row | Count |", "|---|---|---|---|"]
    allt = Counter()
    for _, d in parts:
        allt.update(d["transitions"])
    for (a, b, r), n in sorted(allt.items()):
        lines.append(f"| {a} | {b} | {r} | {n} |")
    (HERE / "results" / "COVERAGE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:22]))
