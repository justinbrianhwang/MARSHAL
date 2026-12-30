"""Director displacement from the commanded spawn pose, for every episode of the given run roots.

    python scripts/scenegen_director_baseline.py <out.csv> <run_root> [<run_root> ...]

The commanded pose is result.ground_truth.officer_transform (the transform used to spawn the primary director; runner
v3.0 returns it until the walker has been simulated). The first traced pose of the same actor (scene_trace.jsonl, directors list) is the
baseline used by the offline observation audit. Writes one row per episode with both and their distance, and the
maximum traced distance from the commanded pose.
"""
import csv
import glob
import json
import math
import os
import sys

out, roots = sys.argv[1], sys.argv[2:]
rows = []
for root in roots:
    for p in glob.glob(os.path.join(root, "**", "result.json"), recursive=True):
        d = os.path.dirname(p)
        if "_incomplete" in p.replace("\\", "/").split("/"):
            continue                                    # failed attempt kept for the record, not a graded episode
        r = json.load(open(p, encoding="utf-8"))["result"]
        ot = (r.get("ground_truth") or {}).get("officer_transform")
        aid = (r.get("officer_metadata") or {}).get("actor_id")
        row = dict(run=os.path.basename(root), episode=os.path.basename(d), controller=os.path.basename(os.path.dirname(d)),
                   actor_id=aid, commanded_x=None, commanded_y=None, first_x=None, first_y=None,
                   first_vs_commanded_m=None, max_from_commanded_m=None)
        if ot and aid is not None:
            cx, cy = ot["x"], ot["y"]
            row.update(commanded_x=cx, commanded_y=cy)
            mx = None
            for line in open(os.path.join(d, "scene_trace.jsonl"), encoding="utf-8"):
                a = next((a for a in json.loads(line).get("directors") or [] if a.get("id") == aid and a.get("present", True)
                          and a.get("alive", True) and a.get("x") is not None), None)
                if a is None:
                    continue
                dist = math.hypot(a["x"] - cx, a["y"] - cy)
                if row["first_x"] is None:
                    row.update(first_x=a["x"], first_y=a["y"], first_vs_commanded_m=round(dist, 3))
                mx = dist if mx is None else max(mx, dist)
            row["max_from_commanded_m"] = None if mx is None else round(mx, 3)
        rows.append(row)
with open(out, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
v = [x["first_vs_commanded_m"] for x in rows if x["first_vs_commanded_m"] is not None]
m = [x["max_from_commanded_m"] for x in rows if x["max_from_commanded_m"] is not None]
print(len(rows), "episodes;", len(v), "with a primary director; first-vs-commanded max", max(v) if v else None, "; > 0.5 m:",
      sum(x > 0.5 for x in v), "; max-from-commanded > 0.5 m:", sum(x > 0.5 for x in m))
