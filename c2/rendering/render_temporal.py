"""Temporal capture for the motion-based legibility check: 4 dash-camera frames 0.3 s apart per distance.

    python c2/rendering/render_temporal.py --pose-set c2v1 --out c2/rendering/out/temporal_c2v1
    python c2/rendering/render_temporal.py --pose-set legacy --out c2/rendering/out/temporal_legacy

Static camera at each along-lane distance (frontal), gesture time advanced in 0.05 s steps; frames at
t0 + {0, 0.3, 0.6, 0.9} s for two start phases. Conditions: STOP (arm), STOP (paddle, c2v1 only), PROCEED, IDLE.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _rig as R  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--pose-set", default="c2v1")
ap.add_argument("--out", required=True)
ap.add_argument("--distances", default="45,33,25,17.6,12")
a = ap.parse_args()
os.environ["MARSHAL_C2_GESTURE_SET"] = a.pose_set
from marshal_bench.actors.traffic_officer import TrafficOfficer  # noqa: E402
from marshal_bench.actors.gesture_engine import GestureID  # noqa: E402

client, world = R.connect()
out = os.path.abspath(a.out)
os.makedirs(out, exist_ok=True)
rows = []
conds = [("IDLE", GestureID.IDLE, 0), ("STOP", GestureID.STOP, 0), ("PROCEED", GestureID.PROCEED, 0)]
if a.pose_set == "c2v1":
    conds.append(("STOP_PADDLE", GestureID.STOP, 1))
for cname, gid, paddle in conds:
    off = TrafficOfficer(world, R.officer_transform(world), authority_type="police", authorized=True,
                         fixed_location=True, hand_prop=("static.prop.stopquad" if paddle else None),
                         paddle=bool(paddle), hand_prop_z_offset=0.12)
    off.spawn()
    R.tick(world, 10)
    off.set_gesture(gid, onset_time=0.0, duration=None)
    for d in [float(x) for x in a.distances.split(",")]:
        cam = R.Camera(world, R.lane_point(world, d))
        for start in (0.0, 0.8):
            for k in range(4):
                ts = start + 0.3 * k
                for _ in range(6):            # settle (static plate spawns after a few posed ticks)
                    off.tick(ts)
                    fr = R.tick(world)
                rgb = cam.grab(fr)
                name = f"{cname}_d{d:g}_s{start:.1f}_k{k}.png"
                R.save_png(os.path.join(out, name), rgb)
                box = R.officer_pixel_box(cam, off.get_actor())
                rows.append(dict(condition=cname, distance_m=d, start=start, k=k, t=round(ts, 2), image=name,
                                 box_h_px=round(box[3] - box[1], 1) if box else "", pose_set=a.pose_set))
        cam.destroy()
    off.destroy()
    R.tick(world, 3)
with open(os.path.join(out, "index.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
s = world.get_settings()
s.synchronous_mode = False
world.apply_settings(s)
print(len(rows), "frames ->", out)
