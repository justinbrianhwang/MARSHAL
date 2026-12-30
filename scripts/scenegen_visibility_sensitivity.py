"""Early-warning legibility: sensitivity of VALID counts to camera width / FOV, early-warning lead, legibility threshold.

    python scripts/scenegen_visibility_sensitivity.py <out_dir> [seed]

Each condition re-runs the generator for one master seed with module constants patched in memory (the benchmark camera
1280 px / 90 deg / 40 px / 18 m is the first row and must reproduce the published manifest); every other check stays on.
Changed-camera rows are separate conditions, not a proposal to change the benchmark camera.
Also writes the analytic person height at the early point for every early-command candidate (geometry only).
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
from collections import Counter

from marshal_bench.scenegen import generate as G

BASE = dict(IMG_W=1280, HFOV_DEG=90.0, MIN_PERSON_PX=40.0, EARLY_LEAD_M=18.0)
CONDS = [("benchmark camera", {}),
         ("lead 12 m", dict(EARLY_LEAD_M=12.0)), ("lead 8 m", dict(EARLY_LEAD_M=8.0)), ("lead 4 m", dict(EARLY_LEAD_M=4.0)),
         ("threshold 30 px", dict(MIN_PERSON_PX=30.0)), ("threshold 25 px", dict(MIN_PERSON_PX=25.0)),
         ("threshold 20 px", dict(MIN_PERSON_PX=20.0)), ("threshold 50 px", dict(MIN_PERSON_PX=50.0)),
         ("1600 px / 90 deg", dict(IMG_W=1600)), ("1920 px / 90 deg", dict(IMG_W=1920)),
         ("1280 px / 70 deg", dict(HFOV_DEG=70.0)), ("1280 px / 60 deg", dict(HFOV_DEG=60.0)),
         ("1920 px / 60 deg", dict(IMG_W=1920, HFOV_DEG=60.0)), ("800 px / 90 deg", dict(IMG_W=800))]


def run(seed: int, patch: dict):
    for k, v in {**BASE, **patch}.items():
        setattr(G, k, v)
    return G.generate_seed(seed)


def main():
    out = sys.argv[1]; seed = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    os.makedirs(out, exist_ok=True)
    ref = {json.loads(l)["scenario_id"]: json.loads(l)["config_hash"]
           for l in open(f"reports/scenario_generation/data/seed_{seed}/manifest.jsonl", encoding="utf-8")}
    rows, early_rows = [], []
    for name, patch in CONDS:
        scs = run(seed, patch)
        st = Counter(s["status"] for s in scs)
        vis_only = sum(1 for s in scs if s["status"] != "VALID" and {v["label"] for v in s["validation"]} == {"INVALID_VISIBILITY"})
        early_valid = sum(1 for s in scs if s["status"] == "VALID" and any(c["trigger"] == "early" for c in s["commands"]))
        row = dict(condition=name, **{**BASE, **patch}, valid=st["VALID"], invalid_visibility_primary=st["INVALID_VISIBILITY"],
                   visibility_only_rejects=vis_only, valid_with_early_command=early_valid,
                   valid_motif3=sum(1 for s in scs if s["status"] == "VALID" and 3 in s["motif_set"]),
                   valid_motif5=sum(1 for s in scs if s["status"] == "VALID" and 5 in s["motif_set"]))
        if not patch:
            row["reproduces_manifest"] = all(ref.get(s["scenario_id"]) == s["config_hash"] for s in scs) and len(scs) == len(ref)
            for s in scs:
                for v in s.get("visibility") or []:
                    if v["at"] == "early":
                        early_rows.append(dict(scenario_id=s["scenario_id"], person=v["person"], dist_m=v["dist_m"],
                                               angle_deg=v["angle_deg"], px=v["px"], status=s["status"],
                                               d_trigger_m=s["timing"]["d_trigger_m"], early_trigger_m=s["timing"]["early_trigger_m"]))
        rows.append(row); print(row, flush=True)
    for k, v in BASE.items():
        setattr(G, k, v)
    with open(os.path.join(out, f"visibility_sensitivity_seed{seed}.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(dict.fromkeys(k for r in rows for k in r))); w.writeheader(); w.writerows(rows)
    with open(os.path.join(out, f"early_points_seed{seed}.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(early_rows[0])); w.writeheader(); w.writerows(early_rows)
    # analytic: distance at which a 1.75 m person is N px tall, per camera
    with open(os.path.join(out, "legible_range.csv"), "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["width_px", "hfov_deg", "focal_px", "range_40px_m", "range_30px_m", "range_25px_m"])
        for W in (800, 1280, 1600, 1920):
            for F in (60.0, 70.0, 90.0):
                f = (W / 2) / math.tan(math.radians(F / 2))
                w.writerow([W, F, round(f, 1)] + [round(f * G.PERSON_H / px, 1) for px in (40, 30, 25)])


if __name__ == "__main__":
    main()
