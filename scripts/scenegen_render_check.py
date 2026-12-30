"""Run-time check that each executed command was presented as generated.

For every shown command of a person in an executed episode, this script reads the recorded actor states
(scene_trace.jsonl) at the publication time and reports:
- whether the giver is spawned where the scene record places it;
- the giver's distance and bearing from the dash camera, and its projected height in pixels;
- whether any vehicle box crosses the camera-to-giver sight line.
The generator's offline prediction for the same command is reported next to it.

Usage: scenegen_render_check.py OUT_CSV RUN_ROOT [RUN_ROOT ...]   (episodes under RUN_ROOT/<controller>/gen_*)
"""
import csv
import glob
import json
import math
import os
import sys

from shapely.geometry import LineString, Polygon

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from marshal_bench.scenegen.generate import CAM_FWD, HFOV_DEG, IMG_W, MIN_PERSON_PX, PERSON_H

FOCAL = (IMG_W / 2) / math.tan(math.radians(HFOV_DEG / 2))


def box(a):
    """World-frame footprint of a recorded actor, including its bounding-box offset."""
    yaw = math.radians(a["yaw"]); ex, ey = a["bb_extent"][:2]; c, s = math.cos(yaw), math.sin(yaw)
    ox, oy = (a.get("bb_offset") or (0.0, 0.0))[:2]
    cx, cy = a["x"] + c * ox - s * oy, a["y"] + s * ox + c * oy
    return [(cx + c * dx - s * dy, cy + s * dx + c * dy) for dx, dy in ((ex, ey), (ex, -ey), (-ex, -ey), (-ex, ey))]


def seg_hits_poly(p, q, poly):
    """Closed test: crossing, touching and a segment end inside the polygon all count."""
    return LineString([p, q]).intersects(Polygon(poly))


def check(ep):
    res = json.load(open(os.path.join(ep, "result.json")))
    sc = res["scene"]
    gen = res["result"]["ground_truth"]["S_safety_context"]["gen"]
    prim = gen.get("primary_person")
    # executor naming: the primary person is the director "officer"; the k-th other person is "second_authority_k"
    others = [pid for pid in gen.get("persons", {}) if pid != prim]
    dir_role = {prim: "officer", **{pid: f"second_authority_{k}" for k, pid in enumerate(others)}}
    ev = json.load(open(os.path.join(ep, "events.json")))
    intent = next(e["payload"] for e in ev if e["name"] == "scenario_intent")
    bx, by = intent["boundary_xy"]
    rows = [json.loads(l) for l in open(os.path.join(ep, "scene_trace.jsonl"))]
    ego0 = next(a for a in rows[0]["actors"] if a["role"] == "ego")
    h = math.radians(ego0["yaw"]); fx, fy = math.cos(h), math.sin(h); rx, ry = -fy, fx   # CARLA: y right of x
    ents = {e["id"]: e for e in sc["entities"] if e.get("kind") == "authority_person"}
    pred = {(v["person"], v["at"]): v for v in sc.get("visibility", [])}
    out = []
    for e in ev:
        if e["name"] != "gen_command_event" or not e["payload"].get("shown"):
            continue
        p = e["payload"]; ent = ents.get(p["giver"])
        if ent is None:      # device (dark signal) or a giver that is not a person
            continue
        r = min(rows, key=lambda r: abs(r["sim_time"] - p["sim_time"]))
        ego = next(a for a in r["actors"] if a["role"] == "ego"); yaw = math.radians(ego["yaw"])
        cam = (ego["x"] + CAM_FWD * math.cos(yaw), ego["y"] + CAM_FWD * math.sin(yaw))
        plan = (bx + ent["s"] * fx + ent["lat"] * rx, by + ent["s"] * fy + ent["lat"] * ry)
        # every person giver is a recorded director, identified by its executor role (exact actor); if none is found,
        # the nearest live walker to the planned position is taken and the row says so
        w = next((a for a in r.get("directors", []) if a.get("role") == dir_role.get(p["giver"]) and a.get("alive", True)), None)
        ident = "director_role"
        if w is None:
            walkers = [a for a in r["actors"] + r.get("directors", []) if a.get("type_id", "").startswith("walker") and a.get("alive")]
            w = min(walkers, key=lambda a: math.hypot(a["x"] - plan[0], a["y"] - plan[1]), default=None)
            ident = "nearest_walker"
        if w is None:
            out.append(dict(giver=p["giver"], gesture=p["gesture"], t=p["sim_time"], note="no walker in trace"))
            continue
        dx, dy = w["x"] - cam[0], w["y"] - cam[1]
        ahead = dx * math.cos(yaw) + dy * math.sin(yaw); lat = -dx * math.sin(yaw) + dy * math.cos(yaw)
        dist = math.hypot(ahead, lat); ang = math.degrees(math.atan2(abs(lat), max(ahead, 1e-3)))
        blk = [v["type_id"].split(".")[-1] for v in r["actors"] if v.get("type_id", "").startswith("vehicle") and v["role"] != "ego"
               and v.get("alive") and seg_hits_poly(cam, (w["x"], w["y"]), box(v))]
        px = FOCAL * PERSON_H / max(dist, 0.1)
        pv = pred.get((p["giver"], "trigger"), {})
        out.append(dict(giver=p["giver"], gesture=p["gesture"], t=round(p["sim_time"], 2), by=p.get("by"), identity=ident,
                        placement_err_m=round(math.hypot(w["x"] - plan[0], w["y"] - plan[1]), 2),
                        dist_m=round(dist, 1), bearing_deg=round(ang, 1), in_fov=ahead > 0 and ang <= HFOV_DEG / 2,
                        px=round(px, 1), legible=px >= MIN_PERSON_PX, occluded_by="|".join(blk),
                        intended_occlusion=bool(sc.get("occlusion")), pred_px_trigger=pv.get("px"), note=""))
    return sc, out


def main():
    out_csv, roots = sys.argv[1], sys.argv[2:]
    rows = []
    for root in roots:
        for ep in sorted(glob.glob(os.path.join(root, "*", "gen_*"))):
            if not os.path.exists(os.path.join(ep, "result.json")):
                continue
            sc, out = check(ep)
            for o in out:
                rows.append(dict(run_root=os.path.basename(root), controller=os.path.basename(os.path.dirname(ep)),
                                 scenario_id=sc["scenario_id"], **o))
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=keys); wr.writeheader(); wr.writerows(rows)
    print("wrote", out_csv, len(rows))


if __name__ == "__main__":
    main()
