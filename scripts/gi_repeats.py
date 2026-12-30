"""Repeated-run variation: the same scene, controller and seed, run again.

    python scripts/gi_repeats.py <out_dir> <eval_dir_run1> <eval_dir_run2> [<eval_dir_run3> ...]

Each <eval_dir> is an output of scripts/gi_eval.py. Writes
  repeats.csv          controller x block x condition: values of every run, range over the runs, grade and class agreement
  repeat_summary.csv   controller x condition class: agreement counts, median and maximum of the ranges
The ranges of t0 and of the approach speed are the run-to-run variation that the pair tolerances must exceed; the
ranges of the response measurements are the variation an intervention effect must exceed.
"""
import csv
import json
import os
import statistics
import sys
from collections import defaultdict

MEAS = ["t0", "v0", "v_min", "t_brake_rel", "peak_brake", "t_stop_rel", "gap_at_stop", "gap_end", "dv_3s", "travel_5s"]


def f(x):
    return None if x in (None, "", "None") else float(x)


def spread(xs):
    xs = [x for x in xs if x is not None]
    return round(max(xs) - min(xs), 4) if len(xs) >= 2 else None


def main():
    out, dirs = sys.argv[1], sys.argv[2:]
    os.makedirs(out, exist_ok=True)
    runs = defaultdict(list)
    grids = defaultdict(list)
    for d in dirs:
        for r in csv.DictReader(open(os.path.join(d, "episodes.csv"), encoding="utf-8")):
            runs[(r["controller"], r["block"], r["condition"])].append(r)
        for r in csv.DictReader(open(os.path.join(d, "pretrigger.csv"), encoding="utf-8")):
            grids[(r["controller"], r["block"], r["condition"])].append(json.loads(r["v_grid"]))
    rows = []
    for key, rs in sorted(runs.items()):
        rs = [r for r in rs if r["status"] == "EVALUATED" and r["scene_valid"] == "True" and r["trigger_by"] == "distance"]
        if len(rs) < 2:      # only valid runs enter the ranges (the validity rule of gi_analysis.valid_episode)
            continue
        row = dict(controller=key[0], block=key[1], condition=key[2], n_runs=len(rs),
                   n_valid=sum(r["status"] == "EVALUATED" and r["trigger_by"] == "distance" for r in rs),
                   grades="/".join(r["grade"] or "-" for r in rs), outcomes="/".join(r.get("outcome") or "-" for r in rs),
                   same_grade=len({r["grade"] for r in rs}) == 1, same_outcome=len({r.get("outcome") for r in rs}) == 1)
        for k in MEAS:
            xs = [f(r.get(k)) for r in rs]
            row[f"{k}_values"] = "/".join("" if x is None else f"{x:g}" for x in xs)
            row[f"{k}_range"] = spread(xs)
            row[f"{k}_n"] = sum(x is not None for x in xs)
        g = grids.get(key, [])
        row["approach_speed_range_max"] = round(max((max(c) - min(c) for c in zip(*g) if None not in c), default=0.0), 4) if len(g) >= 2 else None
        rows.append(row)
    with open(os.path.join(out, "repeats.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    summ = []
    for c in sorted({r["controller"] for r in rows}):
        rs = [r for r in rows if r["controller"] == c]
        s = dict(controller=c, n_cells=len(rs), n_runs_per_cell="/".join(sorted({str(r["n_runs"]) for r in rs})),
                 same_grade=sum(r["same_grade"] for r in rs), same_outcome=sum(r["same_outcome"] for r in rs))
        for k in MEAS + ["approach_speed"]:
            col = f"{k}_range" if k != "approach_speed" else "approach_speed_range_max"
            xs = [r[col] for r in rs if r[col] is not None]
            s[f"{k}_range_median"] = round(statistics.median(xs), 4) if xs else None
            s[f"{k}_range_max"] = max(xs) if xs else None
            s[f"{k}_cells"] = len(xs)
        summ.append(s)
    with open(os.path.join(out, "repeat_summary.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summ[0]))
        w.writeheader()
        w.writerows(summ)
    for s in summ:
        print(s["controller"], "cells", s["n_cells"], "same grade", s["same_grade"], "same outcome", s["same_outcome"],
              "t0 range max", s["t0_range_max"], "approach speed range max", s["approach_speed_range_max"])


if __name__ == "__main__":
    assert spread([1.0, None, 3.5]) == 2.5 and spread([1.0, None]) is None
    main() if len(sys.argv) > 3 else print("selfcheck ok")
