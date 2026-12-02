"""Blinded human-interpretation kit for the gesture renderings (no human data is collected or invented here).

    python c2/rendering/build_human_eval_kit.py   -> c2/rendering/human_eval_kit/

Images: dash-camera crops (frontal, lane centre) of the officer for each rendering condition at 33, 17.6 and 12 m,
shuffled with a fixed seed and renamed to opaque ids. `RESPONSE_FORM.csv` has one row per image for a rater
(signal: STOP / GO / SLOW / NONE / UNSURE, confidence 1-5). `ANSWER_KEY.csv` maps ids to conditions and must not be
shown to raters. `INSTRUCTIONS.md` is the rater sheet.
"""
import csv
import random
import shutil
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
OUT = HERE / "human_eval_kit"
SETS = [("before_arm", "legacy", ["STOP:1.0", "PROCEED:0.0", "PROCEED:0.5", "IDLE:0.0"]),
        ("after_arm", "c2v1 arm", ["STOP:1.0", "PROCEED:0.0", "PROCEED:0.5", "IDLE:0.0"]),
        ("after_paddle", "c2v1 paddle", ["STOP:1.0"])]
DISTS = ["33.0", "17.6", "12.0"]
if OUT.exists():
    shutil.rmtree(OUT)
(OUT / "images").mkdir(parents=True)
items = []
for st, label, conds in SETS:
    idx = {(r["condition"], r["phase"], r["distance_m"]): r for r in csv.DictReader(open(HERE / "out" / st / "index.csv"))
           if r["view"] == "dash" and r["lateral_m"] == "0.0" and r["body_yaw_deg"] == "0.0"}
    for c in conds:
        cond, ph = c.split(":")
        for d in DISTS:
            r = idx[(cond, ph, d)]
            items.append((st, label, cond, ph, d, r))
rng = random.Random(20261127)
rng.shuffle(items)
key, form = [], []
for i, (st, label, cond, ph, d, r) in enumerate(items, 1):
    iid = f"G{i:03d}"
    im = Image.open(HERE / "out" / st / r["image"])
    cx, cy = float(r["hand_u"]), float(r["hand_v"])
    h = max(float(r["box_h_px"]) * 2.2, 160)
    im.crop((int(cx - h * 0.8), int(cy - h * 0.6), int(cx + h * 0.8), int(cy + h * 0.6))).resize((480, 360)).save(
        OUT / "images" / f"{iid}.png")
    key.append(dict(id=iid, rendering=label, condition=cond, phase=ph, distance_m=d, officer_height_px=r["box_h_px"],
                    source_image=f"out/{st}/{r['image']}"))
    form.append(dict(id=iid, signal="", confidence_1to5="", comment=""))
for name, rows in (("ANSWER_KEY.csv", key), ("RESPONSE_FORM.csv", sorted(form, key=lambda r: r["id"]))):
    with open(OUT / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
(OUT / "INSTRUCTIONS.md").write_text(
    "# Rater instructions\n\nEach image shows a traffic officer seen from a car's dashboard camera. For each image id, "
    "write in RESPONSE_FORM.csv what the officer is telling THIS car to do: STOP, GO, SLOW, NONE (no signal) or "
    "UNSURE, and your confidence from 1 (guess) to 5 (certain). Judge each image on its own; do not compare images. "
    "Do not open ANSWER_KEY.csv.\n\nStatus: kit prepared; no human responses have been collected.\n", encoding="utf-8")
print(len(items), "images ->", OUT)
