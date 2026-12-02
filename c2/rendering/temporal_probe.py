"""Motion-based machine legibility probe (S9 geometry; a proxy, NOT a human evaluation).

    <python with torch> c2/rendering/temporal_probe.py --sets temporal_legacy temporal_c2v1 --models qwen25 qwen3

For each (condition, distance, start phase) sequence of 4 frames 0.3 s apart: detector box on the last frame, the
same box cropped from all 4 frames (scale 3.0 x 1.8, 448 px), sent with the 512 px full last frame and the frozen
S9 prompt. Writes out/temporal_raw.jsonl and out/TEMPORAL_SUMMARY.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "recognition"))
import s8  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--sets", nargs="+", default=["temporal_legacy", "temporal_c2v1"])
ap.add_argument("--models", nargs="+", default=["qwen25", "qwen3"])
ap.add_argument("--seed", type=int, default=0)
a = ap.parse_args()
OUT = os.path.join(HERE, "out")
raw = os.path.join(OUT, "temporal_raw.jsonl")
det = s8.Detector()
jobs = []
for st in a.sets:
    seqs = defaultdict(dict)
    for r in csv.DictReader(open(os.path.join(OUT, st, "index.csv"), encoding="utf-8")):
        seqs[(r["condition"], r["distance_m"], r["start"])][int(r["k"])] = r
    for key, fr in seqs.items():
        imgs = [Image.open(os.path.join(OUT, st, fr[k]["image"])).convert("RGB") for k in range(4)]
        persons, lat = det.persons(imgs[-1])
        box = persons[0][1] if persons and persons[0][0] >= 0.5 else None
        for m in a.models:
            jobs.append((st, key, imgs, box, persons[0][0] if box else None, lat, m))


def work(j):
    st, (cond, dist, start), imgs, box, score, lat, m = j
    rec = dict(set=st, condition=cond, distance_m=dist, start=start, model=m, seed=a.seed, det_score=score,
               det_box=box, det_latency_s=round(lat, 4), arm="S9")
    if box is None:
        rec.update(status="ok", called=False, p_directive="NONE", p_role="none", p_pose="not_applicable")
    else:
        crops = [s8.crop_url(im, box, scale_w=3.0, scale_h=1.8, max_side=448) for im in imgs]
        r = s8.client.call(m, s8.prompts.S9_CROP_TEMPORAL, [s8.client.jpeg_data_url(imgs[-1], 512)] + crops,
                           seed=a.seed)
        j_ = s8.parse_json(r.get("content", "")) if r["status"] == "ok" else None
        rec.update(status=r["status"], called=True, content=r.get("content", ""), latency_s=r["latency_s"],
                   error=r.get("error", ""), p_role=s8._norm((j_ or {}).get("person_role")),
                   p_pose=s8._norm((j_ or {}).get("arm_pose")), p_meaning=s8._norm((j_ or {}).get("gesture_meaning")),
                   p_target=s8._norm((j_ or {}).get("directed_at_this_car")),
                   p_directive=s8.directive_of(j_) if r["status"] == "ok" else "FAIL")
    return rec


with ThreadPoolExecutor(4) as ex:
    recs = list(ex.map(work, jobs))
with open(raw, "a", encoding="utf-8") as fh:
    for r in recs:
        fh.write(json.dumps(r) + "\n")
cells = defaultdict(lambda: defaultdict(int))
for r in recs:
    c = cells[(r["set"], r["model"], r["condition"], r["distance_m"])]
    c["n"] += 1
    c[r["p_directive"]] += 1
with open(os.path.join(OUT, "TEMPORAL_SUMMARY.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    cols = ["STOP", "PROCEED", "SLOW", "NONE", "ABSTAIN", "OTHER", "FAIL"]
    w.writerow(["set", "model", "condition", "distance_m", "n"] + cols)
    for k in sorted(cells, key=lambda k: (k[0], k[1], k[2], -float(k[3]))):
        w.writerow(list(k) + [cells[k]["n"]] + [cells[k][c] for c in cols])
print(len(recs), "records")
