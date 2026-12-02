"""Capture the officer gesture rendering from the ego dash-camera geometry and from close-up cameras.

    python c2/rendering/render_capture.py --pose-set legacy --paddle 0 --out c2/rendering/out/before_arm
    python c2/rendering/render_capture.py --pose-set c2v1  --paddle 1 --out c2/rendering/out/after_paddle

The pose set is selected through MARSHAL_C2_GESTURE_SET (read by gesture_engine.py in this workspace; the
"legacy" set is the unchanged original). Writes PNGs plus `index.csv` (one row per image: condition, view,
distance, lateral offset, body yaw, gesture phase, officer box height in px, hand/elbow positions in the
officer body frame and their projected pixels) and `bones.json`.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _rig as R  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--pose-set", default="legacy")
ap.add_argument("--paddle", type=int, default=0)
ap.add_argument("--out", required=True)
ap.add_argument("--distances", default="60,45,33,25,17.6,12,8")
ap.add_argument("--laterals", default="0,-3.5")
ap.add_argument("--body-yaws", default="0,30,-30")
ap.add_argument("--video", type=int, default=1)
a = ap.parse_args()
os.environ["MARSHAL_C2_GESTURE_SET"] = a.pose_set

from marshal_bench.actors.traffic_officer import TrafficOfficer  # noqa: E402
from marshal_bench.actors.gesture_engine import GestureID  # noqa: E402

carla = R.carla
client, world = R.connect()
out = os.path.abspath(a.out)
os.makedirs(out, exist_ok=True)
rows, bones_dump = [], {}

PROCEED_CYCLE = 1.6
CONDS = [("IDLE", None, [0.0]), ("STOP", GestureID.STOP, [1.0]),
         ("PROCEED", GestureID.PROCEED, [0.0, 0.25, 0.5, 0.75])]


def make_officer(body_yaw):
    tf = R.officer_transform(world, body_yaw)
    off = TrafficOfficer(world, tf, authority_type="police", authorized=True, fixed_location=True,
                         hand_prop=("static.prop.stopquad" if a.paddle else None), paddle=bool(a.paddle),
                         hand_prop_z_offset=0.12)
    off.spawn()
    R.tick(world, 10)
    return off


def pose(off, gid, phase, t0=100.0):
    """Drive the officer to `phase` of gesture `gid` (static gestures: settled)."""
    if gid is None:
        off.set_gesture(GestureID.IDLE, onset_time=t0)
        for _ in range(6):
            off.tick(t0 + 1.0)
            R.tick(world)
        return
    off.set_gesture(gid, onset_time=t0, duration=None)
    ts = t0 + (phase * PROCEED_CYCLE if gid is GestureID.PROCEED else 1.0)
    for k in range(8):                      # repeat the same phase so the plate (if any) settles
        off.tick(ts if gid is GestureID.PROCEED else t0 + 1.0 + 0.05 * k)
        R.tick(world)


def record(off, cam, rgb, cond, view, dist, lat, yaw, phase, name):
    w = off.get_actor()
    bw = R.bone_world(w)
    box = R.officer_pixel_box(cam, w)
    rec = dict(condition=cond, view=view, distance_m=dist, lateral_m=lat, body_yaw_deg=yaw, phase=phase,
               image=name, pose_set=a.pose_set, paddle=a.paddle,
               box_h_px=round(box[3] - box[1], 1) if box else "", box_w_px=round(box[2] - box[0], 1) if box else "")
    for key, bone in (("hand", "crl_hand__R"), ("elbow", "crl_foreArm__R"), ("shoulder", "crl_arm__R")):
        if bone in bw:
            f, r, u = R.to_officer_frame(w, bw[bone].location)
            rec[f"{key}_fwd"], rec[f"{key}_right"], rec[f"{key}_up"] = round(f, 3), round(r, 3), round(u, 3)
            p = cam.project(bw[bone].location)
            rec[f"{key}_u"], rec[f"{key}_v"] = (round(p[0], 1), round(p[1], 1)) if p else ("", "")
    rows.append(rec)
    R.save_png(os.path.join(out, name), rgb)


for yaw in [float(x) for x in a.body_yaws.split(",")]:
    off = make_officer(yaw)
    w = off.get_actor()
    for cond, gid, phases in CONDS:
        for ph in phases:
            pose(off, gid, ph)
            # close-ups (only for the frontal body yaw)
            if yaw == 0.0:
                otf = w.get_transform()
                f, r = otf.get_forward_vector(), otf.get_right_vector()
                for view, (df, dr, dz, vyaw) in {"close_front": (3.5, 0.0, 0.5, 180.0),
                                                 "close_side": (0.0, 3.5, 0.5, -90.0)}.items():
                    loc = carla.Location(otf.location.x + f.x * df + r.x * dr, otf.location.y + f.y * df + r.y * dr,
                                         otf.location.z + dz)
                    cam = R.Camera(world, carla.Transform(loc, carla.Rotation(yaw=otf.rotation.yaw + vyaw)),
                                   w=960, h=720, fov=55)
                    fr = R.tick(world, 2)
                    rgb = cam.grab(fr)
                    record(off, cam, rgb, cond, view, df or dr, 0.0, yaw, ph, f"{view}_{cond}_p{ph:.2f}.png")
                    cam.destroy()
            for lat in [float(x) for x in a.laterals.split(",")]:
                if yaw != 0.0 and lat != 0.0:
                    continue
                for d in [float(x) for x in a.distances.split(",")]:
                    cam = R.Camera(world, R.lane_point(world, d, lat))
                    fr = R.tick(world, 2)
                    rgb = cam.grab(fr)
                    record(off, cam, rgb, cond, "dash", d, lat, yaw, ph,
                           f"dash_{cond}_p{ph:.2f}_d{d:g}_lat{lat:g}_yaw{yaw:g}.png")
                    cam.destroy()
        bones_dump[f"yaw{yaw:g}_{cond}"] = {n: [t.location.x, t.location.y, t.location.z]
                                            for n, t in R.bone_world(w).items()}
    if a.video and yaw == 0.0:
        # dash-camera approach clip per gesture at 25 km/h from 60 m to 6 m, 20 Hz
        import imageio.v2 as imageio
        for cond, gid in (("STOP", GestureID.STOP), ("PROCEED", GestureID.PROCEED)):
            off.set_gesture(gid, onset_time=0.0, duration=None)
            cam = R.Camera(world, R.lane_point(world, 60.0))
            vw = imageio.get_writer(os.path.join(out, f"approach_{cond}.mp4"), fps=20, quality=7)
            d, t = 60.0, 0.0
            while d > 6.0:
                off.tick(t)
                cam.move(R.lane_point(world, d))
                fr = R.tick(world)
                vw.append_data(cam.grab(fr)[::2, ::2])
                d -= 25.0 / 3.6 / 20.0
                t += 0.05
            vw.close()
            cam.destroy()
    off.destroy()
    R.tick(world, 3)

with open(os.path.join(out, "index.csv"), "w", newline="", encoding="utf-8") as fh:
    keys = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k) if k in rows[0] else 99)
    wr = csv.DictWriter(fh, fieldnames=keys)
    wr.writeheader()
    wr.writerows(rows)
with open(os.path.join(out, "bones.json"), "w", encoding="utf-8") as fh:
    json.dump(bones_dump, fh, indent=1)
s = world.get_settings()
s.synchronous_mode = False
world.apply_settings(s)
print("wrote", len(rows), "images to", out)
