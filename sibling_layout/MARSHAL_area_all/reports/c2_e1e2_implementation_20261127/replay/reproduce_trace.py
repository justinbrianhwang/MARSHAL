"""Reproduce saved replay failure traces from their seeds and check that the result is identical.

    python replay/reproduce_trace.py [trace.json ...]     (default: every file in results/failure_traces/)

Also writes results/failure_traces/INDEX.csv (one row per trace: cell, seed, failure type).
"""
import csv
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "replay"))
import run_replay as rr  # noqa: E402

files = [Path(a) for a in sys.argv[1:]] or sorted((HERE / "results" / "failure_traces").glob("*.json"))
index, mismatches = [], 0
for f in files:
    t = json.load(open(f, encoding="utf-8"))
    sched, params = rr.SCHEDULES[t["schedule"]], rr.CONFIGS[t["config"]]
    obs = rr.generate(sched, t["error"], t["p_id"], random.Random(t["seed"]))
    _, timeline, bad = rr.simulate(sched, params, obs)
    again = rr.score(sched, timeline)
    same = all(json.dumps(again[k], default=str) == json.dumps(t["result"][k], default=str) for k in again)
    mismatches += not same
    r = t["result"]
    kind = ("unintended_release" if r["unintended_release"] is True else
            "false_acceptance" if r["false_acceptance"] is True else
            "no_release_within_15s" if r["released"] is False else "invariant")
    index.append(dict(file=f.name, schedule=t["schedule"], error=t["error"], config=t["config"], p_id=t["p_id"],
                      seed=t["seed"], failure=kind, first_violation_s=r["first_violation_s"],
                      release_latency_s=r["release_latency_s"], reproduced=same))
if not sys.argv[1:]:
    with open(HERE / "results" / "failure_traces" / "INDEX.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(index[0]))
        w.writeheader()
        w.writerows(index)
print(len(index), "traces;", mismatches, "not reproduced")
sys.exit(1 if mismatches else 0)
