"""Completeness gate for the frozen replication (ANALYSIS_PLAN.md), run before any analysis.

    $PY c2_stage4/replication/check_complete.py [--root c2_stage4/e4/rep]

Planned cells:
  live:   arms S3, C4, D4, N4 x systems pid, neat, vlm x scenarios gs_stop, gs_occlusion, gs_stop_proceed, gs_proceed
          x seeds 301, 302, 303 (condition C, observed source)          -> 144 folders s4_observed_<sys>_<scen>_C_s<seed>
  replay: R9 x systems x scenarios gs_stop, gs_stop_proceed, gs_occlusion x conditions C, D, E x seed 201
                                                                        -> 27 folders s4_replay_<sys>_<scen>_<cond>_s201
Every planned folder must exist and be valid (c2_row.json with no exception and a termination reason), and no folder
outside the plan may exist under an arm directory. Exit 1 with the list of problems otherwise.
"""
import argparse
import itertools
import json
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
SYS = ("pid", "neat", "vlm")


def planned():
    cells = {}
    for arm, s, sc, seed in itertools.product(("S3", "C4", "D4", "N4"), SYS,
                                              ("gs_stop", "gs_occlusion", "gs_stop_proceed", "gs_proceed"), (301, 302, 303)):
        cells[(arm, f"s4_observed_{s}_{sc}_C_s{seed}")] = True
    for s, sc, c in itertools.product(SYS, ("gs_stop", "gs_stop_proceed", "gs_occlusion"), "CDE"):
        cells[("R9", f"s4_replay_{s}_{sc}_{c}_s201")] = True
    return cells


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="c2_stage4/e4/rep")
    root = WS / ap.parse_args().root
    plan = planned()
    problems = []
    for (arm, name) in plan:
        p = root / arm / name / "c2_row.json"
        if not p.exists():
            problems.append(f"missing: {arm}/{name}")
            continue
        r = json.load(open(p, encoding="utf-8"))
        if r.get("exception") is not None or r.get("terminated_reason") is None:
            problems.append(f"invalid (rerun with rerun_rep_failed.sh): {arm}/{name}")
    for arm in ("S3", "C4", "D4", "N4", "R9"):
        for d in sorted((root / arm).glob("s4_*")) if (root / arm).exists() else []:
            if (arm, d.name) not in plan:
                problems.append(f"not in the plan: {arm}/{d.name}")
    n_live = sum(a != "R9" for a, _ in plan)
    print(f"planned {n_live} live + {len(plan) - n_live} replay; problems: {len(problems)}")
    for x in problems[:50]:
        print("  ", x)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
