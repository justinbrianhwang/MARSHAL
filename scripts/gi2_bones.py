"""Arm joint positions of the directing person during the rest pose, STOP and GO (measured in the simulator).

    python scripts/gi2_bones.py <bones dir> <out dir>

<bones dir>/<scene>/bones.csv is written by scripts/gi2_local.py with GI2_BONES set (world position of each bone after
the person's own update, every tick). Positions are expressed in the person's frame: forward = the direction the body
faces (towards the approaching car), left, up; origin = right shoulder joint (crl_arm__R). Writes
bones_local.csv (hand, elbow relative to the right shoulder; head height) and bones_summary.csv.
"""
import csv
import math
import os
import sys
from collections import defaultdict


def main():
    src, out = sys.argv[1:3]; os.makedirs(out, exist_ok=True)
    rows, summ = [], []
    for scene in sorted(os.listdir(src)):
        p = os.path.join(src, scene, "bones.csv")
        if not os.path.isfile(p):
            continue
        ticks = defaultdict(dict)
        for r in csv.DictReader(open(p, encoding="utf-8")):
            ticks[float(r["sim_time"])][r["bone"]] = r
        onset = max(float(b["crl_arm__R"]["onset"]) for b in ticks.values())
        loc = []
        for t in sorted(ticks):
            b = ticks[t]; a = b["crl_arm__R"]; yaw = math.radians(float(a["actor_yaw"]))
            f, l = (math.cos(yaw), math.sin(yaw)), (math.sin(yaw), -math.cos(yaw))   # CARLA is left-handed: left = (sin, -cos)

            def rel(name):
                d = [float(b[name][k]) - float(a[k]) for k in "xyz"]
                return d[0] * f[0] + d[1] * f[1], d[0] * l[0] + d[1] * l[1], d[2]
            h, e, head = rel("crl_hand__R"), rel("crl_foreArm__R"), rel("crl_Head__C")
            row = {"scene": scene, "condition": scene.rsplit("-", 1)[1], "t_rel_onset": round(t - onset, 3) if onset else "",
                   "sim_time": t, "gesture": a["gesture"],
                   "hand_forward_m": round(h[0], 3), "hand_left_m": round(h[1], 3), "hand_up_m": round(h[2], 3),
                   "elbow_forward_m": round(e[0], 3), "elbow_left_m": round(e[1], 3), "elbow_up_m": round(e[2], 3),
                   "head_up_m": round(head[2], 3), "head_left_m": round(head[1], 3)}
            rows.append(row); loc.append(row)
        post = [r for r in loc if r["t_rel_onset"] != "" and 1.0 <= r["t_rel_onset"] <= 4.0] or loc
        for k in ("hand_forward_m", "hand_left_m", "hand_up_m", "elbow_up_m"):
            v = [r[k] for r in post]
            summ.append({"scene": scene, "window": "1.0 to 4.0 s after onset" if post is not loc else "whole episode",
                         "gestures": " ".join(sorted({r["gesture"] for r in post})), "measure": k, "min": min(v), "max": max(v),
                         "range": round(max(v) - min(v), 3), "head_up_m": post[0]["head_up_m"], "n_ticks": len(v)})
    for name, data in (("bones_local.csv", rows), ("bones_summary.csv", summ)):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(data[0])); w.writeheader(); w.writerows(data)
    for s in summ:
        print(s["scene"], s["gestures"], s["measure"], s["min"], s["max"], "head", s["head_up_m"])


if __name__ == "__main__":
    main()
