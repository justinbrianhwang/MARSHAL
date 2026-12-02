"""Empirical map from bone-rotation deltas to arm geometry (officer body frame), for pose design.

    python c2/rendering/probe_bones.py --out c2/rendering/out/probe.json

For each candidate delta set (upper arm / forearm / hand, pitch-yaw-roll added to the rest pose exactly like
gesture_engine._apply_keyframes) it records shoulder, elbow, wrist, index and pinky knuckle positions in the
officer frame (forward = toward the ego, right = officer's right, up). Palm normal = (index-wrist) x (pinky-wrist).
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _rig as R  # noqa: E402

carla = R.carla
ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--stage", default="upper")
ap.add_argument("--ua", default="")      # fixed upper-arm delta "p,y,r" for stage forearm/hand
ap.add_argument("--fa", default="")
a = ap.parse_args()

client, world = R.connect()
bp = world.get_blueprint_library().find("walker.pedestrian.0030")
w = world.spawn_actor(bp, R.officer_transform(world))
R.tick(world, 10)
base = {b.name: b.relative for b in w.get_bones().bone_transforms}
names = list(base)
fingers = {k: next((n for n in names if k in n.lower() and n.endswith("__R")), None)
           for k in ("index", "pinky", "middle")}
print("finger bones:", fingers)


def apply(deltas):
    payload = []
    for n, tf in base.items():
        d = deltas.get(n, (0, 0, 0))
        t = carla.Transform(carla.Location(tf.location.x, tf.location.y, tf.location.z),
                            carla.Rotation(tf.rotation.pitch + d[0], tf.rotation.yaw + d[1], tf.rotation.roll + d[2]))
        payload.append((n, t))
    w.set_bones(carla.WalkerBoneControlIn(payload))
    w.blend_pose(1.0)
    R.tick(world, 2)
    bw = R.bone_world(w)
    out = {}
    for key, n in (("shoulder", "crl_arm__R"), ("elbow", "crl_foreArm__R"), ("wrist", "crl_hand__R"),
                   ("index", fingers["index"]), ("pinky", fingers["pinky"]), ("middle", fingers["middle"])):
        if n and n in bw:
            out[key] = R.to_officer_frame(w, bw[n].location)
    wv, iv, pv = (np.array(out[k]) for k in ("wrist", "index", "pinky"))
    nrm = np.cross(iv - wv, pv - wv)
    out["palm_normal"] = tuple((nrm / (np.linalg.norm(nrm) + 1e-9)).round(3))
    return {k: tuple(round(float(x), 3) for x in v) for k, v in out.items()}


rows = []
rng = range(-90, 91, 30)
p3 = lambda s: tuple(float(x) for x in s.split(",")) if s else (0.0, 0.0, 0.0)
if a.stage == "upper":
    for d in itertools.product(rng, rng, rng):
        rows.append({"ua": d, **apply({"crl_arm__R": d})})
elif a.stage == "forearm":
    for d in itertools.product(rng, rng, rng):
        rows.append({"ua": p3(a.ua), "fa": d, **apply({"crl_arm__R": p3(a.ua), "crl_foreArm__R": d})})
elif a.stage == "hand":
    for d in itertools.product(range(-90, 91, 15), [0], range(-180, 181, 30)):
        rows.append({"ua": p3(a.ua), "fa": p3(a.fa), "hand": d,
                     **apply({"crl_arm__R": p3(a.ua), "crl_foreArm__R": p3(a.fa), "crl_hand__R": d})})
rows.insert(0, {"rest": apply({})})
os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
json.dump(rows, open(a.out, "w", encoding="utf-8"), indent=0)
w.destroy()
s = world.get_settings()
s.synchronous_mode = False
world.apply_settings(s)
print(len(rows), "rows ->", a.out)
