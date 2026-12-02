"""Machine legibility probe of the rendering sets (a proxy; NOT a human evaluation).

    <python with torch> c2/rendering/legibility_probe.py --sets before_arm after_arm after_paddle --models qwen25 qwen3

Runs the frozen S8 recogniser (detector crop + structured schema) on every dash-camera image of each rendering
set. The model sees only the image. Writes raw records to out/legibility_raw.jsonl (resumable) and a per-cell
summary to out/LEGIBILITY_SUMMARY.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "recognition"))
import s8  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--sets", nargs="+", default=["before_arm", "after_arm", "after_paddle"])
ap.add_argument("--models", nargs="+", default=["qwen25", "qwen3"])
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--workers", type=int, default=4)
a = ap.parse_args()
OUT = os.path.join(HERE, "out")
raw_path = os.path.join(OUT, "legibility_raw.jsonl")
done = set()
if os.path.exists(raw_path):
    for line in open(raw_path, encoding="utf-8"):
        r = json.loads(line)
        if r.get("status") == "ok":
            done.add((r["set"], r["image"], r["model"], r["seed"]))
det = s8.Detector()
lock = threading.Lock()
jobs = []
for st in a.sets:
    for r in csv.DictReader(open(os.path.join(OUT, st, "index.csv"), encoding="utf-8")):
        if r["view"] != "dash":
            continue
        if st == "after_paddle" and r["condition"] != "STOP":
            continue                      # IDLE/PROCEED frames are identical to after_arm
        img = Image.open(os.path.join(OUT, st, r["image"])).convert("RGB")
        persons, lat = det.persons(img)
        box, score = (persons[0][1], persons[0][0]) if persons and persons[0][0] >= 0.5 else (None, None)
        for m in a.models:
            if (st, r["image"], m, a.seed) not in done:
                jobs.append((st, r, img, box, score, lat, m))
print(len(jobs), "calls to make", flush=True)


def work(j):
    st, r, img, box, score, lat, m = j
    rec = s8.recognise(det, img, m, seed=a.seed, box=box, det_score=score, det_latency=lat)
    rec.update({"set": st, "image": r["image"], "condition": r["condition"], "phase": r["phase"],
                "distance_m": r["distance_m"], "lateral_m": r["lateral_m"], "body_yaw_deg": r["body_yaw_deg"],
                "box_h_px": r["box_h_px"]})
    with lock:
        with open(raw_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")


with ThreadPoolExecutor(a.workers) as ex:
    list(ex.map(work, jobs))

# summary (latest ok record per key)
recs = {}
for line in open(raw_path, encoding="utf-8"):
    r = json.loads(line)
    k = (r["set"], r["image"], r["model"], r["seed"])
    if r.get("status") == "ok" or k not in recs:
        recs[k] = r
cells = {}
for r in recs.values():
    key = (r["set"], r["model"], r["condition"], r["distance_m"], "frontal" if r["lateral_m"] in ("0.0", "0") and
           r["body_yaw_deg"] in ("0.0", "0") else "oblique")
    c = cells.setdefault(key, {"n": 0, "STOP": 0, "PROCEED": 0, "NONE": 0, "ABSTAIN": 0, "OTHER": 0, "FAIL": 0,
                               "SLOW": 0, "authority": 0, "called": 0})
    c["n"] += 1
    c[r["p_directive"]] = c.get(r["p_directive"], 0) + 1
    c["authority"] += r.get("p_role") in s8.AUTH
    c["called"] += bool(r.get("called"))
with open(os.path.join(OUT, "LEGIBILITY_SUMMARY.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["set", "model", "condition", "distance_m", "view", "n", "detected_and_called", "authority_role",
                "STOP", "PROCEED", "SLOW", "NONE", "ABSTAIN", "OTHER", "FAIL"])
    for k in sorted(cells, key=lambda k: (k[0], k[1], k[2], -float(k[3]), k[4])):
        c = cells[k]
        w.writerow(list(k) + [c["n"], c["called"], c["authority"], c["STOP"], c["PROCEED"], c["SLOW"], c["NONE"],
                              c["ABSTAIN"], c["OTHER"], c["FAIL"]])
print("summary written")
