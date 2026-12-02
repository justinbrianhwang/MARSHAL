"""Officer visibility annotation for every E1 manifest frame (simulator ground truth; scoring only, never a model input).

    python e1/visibility.py  -> e1/E1_VISIBILITY.csv, cases/visibility_sheet_*.jpg (overlays for visual checking)

Projects the officer's 3-D bounding box from the nearest scene-trace row into the 1280x720 forward camera with the
benchmark's camera mounting (x 1.4 m, z 1.4 m, 90 deg horizontal FOV; ../gesture_pilot_20261125/measure_projection.py).
"""
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parents[1]
PILOT = HERE.parent / "gesture_pilot_20261125"
sys.path.insert(0, str(PILOT))
from measure_projection import bbox_points, camera_matrix, project  # noqa: E402

MAN = HERE / "e1" / "E1_FRAME_MANIFEST_v2.csv"
W, H = 1280, 720
MIN_HEIGHT_PX = 10.0  # below this the officer is not resolvable as a person (design value, stated)
rows = list(csv.DictReader(open(MAN, encoding="utf-8")))
traces = {}
out = []
for r in rows:
    ep = (PILOT / r["frame_path"]).parents[1]
    if ep not in traces:
        traces[ep] = [json.loads(x) for x in (ep / "scene_trace.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    t = float(r["frame_sim_time_s"])
    scene = min(traces[ep], key=lambda s: abs(float(s["sim_time"]) - t))
    ego = next(a for a in scene["actors"] if a["role"] == "ego")
    d = next((x for x in scene.get("directors", []) if x.get("role") == "officer" and x.get("alive")
              and not x.get("null_officer")), None)
    rec = dict(frame_key=r["frame_key"], episode_id=r["episode_id"], partition=r["partition"],
               trace_time_s=scene["sim_time"], officer_exists=bool(d), officer_in_image=False,
               visibility="NO_OFFICER", bbox_x0=None, bbox_y0=None, bbox_x1=None, bbox_y1=None,
               bbox_height_px=None, visible_fraction=None, distance_m=None, trace_gesture=None)
    if d:
        inv = np.linalg.inv(camera_matrix(ego))
        pts = [p for p in (project(q, inv, W, H) for q in bbox_points(d)) if p]
        rec["distance_m"] = round(math.dist((ego["x"], ego["y"]), (d["x"], d["y"])), 2)
        rec["trace_gesture"] = d.get("gesture_id")
        if len(pts) == 8:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            area = (x1 - x0) * (y1 - y0)
            vis = max(0.0, min(W, x1) - max(0.0, x0)) * max(0.0, min(H, y1) - max(0.0, y0))
            frac = vis / area if area else 0.0
            rec.update(bbox_x0=round(x0, 1), bbox_y0=round(y0, 1), bbox_x1=round(x1, 1), bbox_y1=round(y1, 1),
                       bbox_height_px=round(y1 - y0, 1), visible_fraction=round(frac, 3))
            if frac >= 0.5 and (y1 - y0) >= MIN_HEIGHT_PX:
                rec.update(officer_in_image=True, visibility="IN_IMAGE")
            elif frac > 0:
                rec["visibility"] = "PARTIAL_OR_TOO_SMALL"
            else:
                rec["visibility"] = "OUT_OF_IMAGE"
        else:
            rec["visibility"] = "BEHIND_CAMERA"
    rec["frame_path"] = r["frame_path"]
    out.append(rec)
with open(HERE / "e1" / "E1_VISIBILITY.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
# overlay sheets: 4 x 3 thumbnails per sheet, box drawn on the full frame then downscaled
(HERE / "cases").mkdir(exist_ok=True)
sheets = [out[i:i + 12] for i in range(0, len(out), 12)]
for si, group in enumerate(sheets):
    sheet = Image.new("RGB", (4 * 480, 3 * 290), "white")
    for k, rec in enumerate(group):
        im = Image.open(PILOT / rec["frame_path"]).convert("RGB")
        dr = ImageDraw.Draw(im)
        if rec["bbox_x0"] is not None:
            dr.rectangle([rec["bbox_x0"] - 6, rec["bbox_y0"] - 6, rec["bbox_x1"] + 6, rec["bbox_y1"] + 6],
                         outline=(255, 0, 255), width=4)
        th = im.resize((480, 270))
        ImageDraw.Draw(th).text((4, 4), f"{rec['frame_key']} {rec['visibility']} h={rec['bbox_height_px']}",
                                fill=(255, 255, 0))
        sheet.paste(th, ((k % 4) * 480, (k // 4) * 290))
    sheet.save(HERE / "cases" / f"visibility_sheet_{si:02d}.jpg", quality=85)
from collections import Counter
print(Counter((r["partition"], r["visibility"]) for r in out))
print("height px range (in image):", min(r["bbox_height_px"] for r in out if r["officer_in_image"]),
      max(r["bbox_height_px"] for r in out if r["officer_in_image"]))
