"""Solve bone-rotation deltas that put the right arm at target positions (numerical IK inside CARLA).

    python c2/rendering/design_pose.py --out c2/rendering/out/pose_solutions.json

Targets are given relative to the right shoulder joint in the officer body frame (forward = toward the ego,
right = officer's right, up). The cost combines elbow and wrist position error (m) with the palm-normal and
finger-direction errors (unit vectors, weighted 0.1 m per unit). Each evaluation applies the deltas the same way
gesture_engine._apply_keyframes does (rest pose + delta on pitch/yaw/roll) and reads the bones back from CARLA.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _rig as R  # noqa: E402

carla = R.carla
ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--only", default="")
a = ap.parse_args()

client, world = R.connect()
w = world.spawn_actor(world.get_blueprint_library().find("walker.pedestrian.0030"), R.officer_transform(world))
R.tick(world, 10)
base = {b.name: b.relative for b in w.get_bones().bone_transforms}
BONES = ("crl_arm__R", "crl_foreArm__R", "crl_hand__R")


def measure(x):
    deltas = {BONES[i]: x[3 * i:3 * i + 3] for i in range(3)}
    payload = []
    for n, tf in base.items():
        d = deltas.get(n, (0, 0, 0))
        payload.append((n, carla.Transform(tf.location, carla.Rotation(
            tf.rotation.pitch + float(d[0]), tf.rotation.yaw + float(d[1]), tf.rotation.roll + float(d[2])))))
    w.set_bones(carla.WalkerBoneControlIn(payload))
    w.blend_pose(1.0)
    R.tick(world, 1)
    bw = R.bone_world(w)
    P = {k: np.array(R.to_officer_frame(w, bw[n].location)) for k, n in
         (("S", "crl_arm__R"), ("E", "crl_foreArm__R"), ("W", "crl_hand__R"), ("I", "crl_handIndex__R"),
          ("P", "crl_handPinky__R"), ("M", "crl_handMiddle__R"))}
    nrm = np.cross(P["I"] - P["W"], P["P"] - P["W"])
    fing = P["M"] - P["W"]
    return {"elbow": P["E"] - P["S"], "wrist": P["W"] - P["S"],
            "palm": nrm / (np.linalg.norm(nrm) + 1e-9), "finger": fing / (np.linalg.norm(fing) + 1e-9)}


class _Res:
    def __init__(self, x, fun):
        self.x, self.fun = x, fun


def minimize(f, x0, maxfev=700, step=25.0):
    """Plain Nelder-Mead (no scipy in the CARLA env)."""
    n = len(x0)
    pts = [np.array(x0, float)] + [np.array(x0, float) + step * np.eye(n)[i] for i in range(n)]
    vals = [f(p) for p in pts]
    nfev = n + 1
    while nfev < maxfev:
        order = np.argsort(vals)
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        if vals[-1] - vals[0] < 1e-7 and max(np.abs(p - pts[0]).max() for p in pts) < 0.5:
            break
        c = np.mean(pts[:-1], axis=0)
        xr = c + (c - pts[-1]); fr = f(xr); nfev += 1
        if fr < vals[0]:
            xe = c + 2 * (c - pts[-1]); fe = f(xe); nfev += 1
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = c + 0.5 * (pts[-1] - c); fc = f(xc); nfev += 1
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                pts = [pts[0]] + [pts[0] + 0.5 * (p - pts[0]) for p in pts[1:]]
                vals = [vals[0]] + [f(p) for p in pts[1:]]; nfev += n
    i = int(np.argmin(vals))
    return _Res(pts[i], vals[i])


def unit(v):
    v = np.array(v, float)
    return v / np.linalg.norm(v)


def solve(target, x0s):
    def cost(x):
        m = measure(x)
        c = np.sum((m["elbow"] - target["elbow"]) ** 2) + np.sum((m["wrist"] - target["wrist"]) ** 2)
        if "palm" in target:
            c += 0.01 * np.sum((m["palm"] - unit(target["palm"])) ** 2)
        if "finger" in target:
            c += 0.01 * np.sum((m["finger"] - unit(target["finger"])) ** 2)
        return float(c)
    best = None
    for x0 in x0s:
        r = minimize(cost, np.array(x0, float))
        if best is None or r.fun < best.fun:
            best = r
    m = measure(best.x)
    return {"deltas": {BONES[i]: [round(float(v), 2) for v in best.x[3 * i:3 * i + 3]] for i in range(3)},
            "cost": round(float(best.fun), 6),
            "achieved": {k: [round(float(t), 3) for t in v] for k, v in m.items()},
            "target": {k: list(map(float, v)) for k, v in target.items()}}


L_UA, L_FA = 0.27, 0.27   # measured rest lengths (shoulder-elbow, elbow-wrist), m
TARGETS = {
    # STOP: raised open palm toward the driver. Elbow out to the side at shoulder height, forearm vertical,
    # palm facing forward (toward the ego), fingers up.
    "STOP": {"elbow": np.array([0.04, L_UA, 0.0]), "wrist": np.array([0.08, L_UA, L_FA]),
             "palm": [1, 0, 0], "finger": [0, 0, 1]},
    # PROCEED (wave-through, frontal-plane sweep): phase A arm straight out toward the ego lane at shoulder
    # height, palm facing the direction of travel (backward); phase B arm swept up over the head toward the
    # officer's left, palm still toward the direction of travel.
    "PROCEED_A": {"elbow": np.array([0.03, L_UA, 0.0]), "wrist": np.array([0.06, 0.53, 0.02]),
                  "palm": [-1, 0, 0], "finger": [0, 1, 0]},
    "PROCEED_B": {"elbow": np.array([0.03, 0.12, 0.24]), "wrist": np.array([0.06, -0.05, 0.50]),
                  "palm": [-1, 0, 0], "finger": [0, -0.3, 1]},
    # PROCEED v1.1 (adopted): horizontal sweep at shoulder height. Phase A as above; phase C forearm across
    # the chest toward the officer's left ("come through"), palm toward the sweep direction; M = midway.
    "PROCEED_C": {"elbow": np.array([0.24, 0.10, -0.06]), "wrist": np.array([0.32, -0.16, -0.06]),
                  "palm": [0, -1, 0], "finger": [0, -1, 0]},
    "PROCEED_M": {"elbow": np.array([0.18, 0.20, -0.03]), "wrist": np.array([0.40, 0.18, -0.03]),
                  "palm": [0, -0.7, -0.7], "finger": [1, 0, 0]},
}
if a.only:
    TARGETS = {k: v for k, v in TARGETS.items() if k in a.only.split(",")}
x0s = [[0, 0, 0] * 3, [-60, 0, 0, 0, 60, 0, 0, 0, 0], [-80, 10, 0, 0, 80, 0, 0, 0, -90],
       [0, 60, 0, 0, 0, 0, 0, 0, 0], [0, -60, 0, 0, 0, 0, 0, 0, 0]]
out = {}
for name, tgt in TARGETS.items():
    out[name] = solve(tgt, x0s)
    print(name, out[name]["cost"], out[name]["deltas"], out[name]["achieved"])
json.dump(out, open(a.out, "w", encoding="utf-8"), indent=1)
w.destroy()
s = world.get_settings()
s.synchronous_mode = False
world.apply_settings(s)
