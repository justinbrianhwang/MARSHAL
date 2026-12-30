"""What made the frozen reference oracle creep before the first STOP of a generated scene.

    python scripts/scenegen_creep_trigger.py <out.csv> <compare scenes.csv> <run_root> [<run_root> ...]

For each reference-oracle episode with a STOP phase, replays the frozen corridor rule of OracleController._gs_path_clear
on the scene trace (actors ahead of the ego -1..45 m, lateral |lat| < ego half width + buffer + actor half extent;
walker buffer 1.5 m and half extent 0.3 m, vehicle buffer 0.5 m and oriented half extent; constant-velocity look-ahead
4 s from the traced displacement; walker.* and vehicle.* actors only, as in the oracle). The blocking actor reported is the
nearest corridor actor at the first blocked tick; the oracle itself only needs one. Records the first tick before the STOP with an actor in the corridor, which entity
it is, where it stands relative to the stop line, and the ego's speed and gap at the STOP.
"""
from __future__ import annotations

import csv
import glob
import json
import math
import os
import sys
from multiprocessing import Pool

LOOK, STEP = 4.0, 0.25


def corridor_hits(ego, actors, prev, dt):
    yaw = math.radians(ego["yaw"]); f, r = (math.cos(yaw), math.sin(yaw)), (-math.sin(yaw), math.cos(yaw))
    hw = ego["bb_extent"][1]
    out = []
    for a in actors:
        walker = a["type_id"].startswith("walker")
        if walker:
            ext, buf = 0.3, 1.5
        else:
            d = math.radians(a["yaw"] - ego["yaw"])
            ext, buf = abs(a["bb_extent"][0] * math.sin(d)) + abs(a["bb_extent"][1] * math.cos(d)), 0.5
        p = prev.get(a["id"])
        vx = vy = 0.0
        if p is not None and dt > 1e-6:
            vx, vy = (a["x"] - p[0]) / dt, (a["y"] - p[1]) / dt
        for k in range(int(LOOK / STEP) + 1):
            tau = STEP * k
            dx, dy = a["x"] + vx * tau - ego["x"], a["y"] + vy * tau - ego["y"]
            ahead, lat = dx * f[0] + dy * f[1], dx * r[0] + dy * r[1]
            if -1.0 < ahead < 45.0 and abs(lat) < hw + buf + ext:
                out.append((a, ahead, tau))
                break
    return out


def one(ep):
    try:
        ev = json.load(open(os.path.join(ep, "events.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    stop = next((e for e in ev if e["name"] == "gs_directive_event" and e["payload"].get("gesture") == "STOP"), None)
    bxy = next((e["payload"].get("boundary_xy") for e in ev if e["name"] == "scenario_intent"), None)   # generator boundary
    sl = None if not bxy else dict(x=float(bxy[0]), y=float(bxy[1]))
    if stop is None or sl is None:
        return None
    t_stop = float(stop["payload"]["onset_t"])
    name = {e["payload"].get("actor_id"): e["payload"].get("actor") for e in ev
            if e["name"] == "gen_actor_event" and e["payload"].get("actor_id") is not None}
    sc = json.load(open(os.path.join(ep, "result.json"), encoding="utf-8"))["scene"]
    role = {e["id"]: e.get("role") or e.get("kind") for e in sc["entities"]}
    first, prev, tprev, at_stop = None, {}, None, None
    with open(os.path.join(ep, "scene_trace.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            t = rec["sim_time"]
            ego = next((a for a in rec["actors"] if a["role"] == "ego"), None)
            if ego is None:
                continue
            # the oracle's corridor sees walker.* and vehicle.* actors only (props are not checked)
            others = [a for a in rec["actors"] if a["role"] != "ego" and a.get("alive", True)
                      and a["type_id"].startswith(("walker.", "vehicle."))]
            others += [dict(d, role="director") for d in rec.get("directors") or [] if d.get("present") and "x" in d]
            yaw = math.radians(ego["yaw"])
            line_ahead = (sl["x"] - ego["x"]) * math.cos(yaw) + (sl["y"] - ego["y"]) * math.sin(yaw)
            if t <= t_stop + 1e-6 and first is None:
                hits = corridor_hits(ego, others, prev, (t - tprev) if tprev is not None else 0.0)
                if hits:
                    a, ahead, tau = min(hits, key=lambda h: h[1])
                    ent = "director" if a["role"] == "director" else name.get(a["id"], a["role"])
                    base = ent.rsplit("_", 1)[0] if ent not in role and "_" in ent else ent
                    first = dict(first_block_t=round(t, 2), block_entity=ent, block_role=role.get(base, a["role"]),
                                 block_type=a["type_id"], block_ahead_m=round(ahead, 2), block_tau_s=tau,
                                 block_beyond_line_m=round(ahead - line_ahead, 2), line_ahead_at_block_m=round(line_ahead, 2))
            if at_stop is None and t >= t_stop - 1e-6:
                v = ego.get("speed_mps", 0.0)
                at_stop = dict(t_stop=t_stop, speed_at_stop=round(v, 2), line_ahead_at_stop_m=round(line_ahead, 2))
            prev = {a["id"]: (a["x"], a["y"]) for a in others}
            tprev = t
            if at_stop is not None and first is not None:
                break
    parts = ep.replace("\\", "/").split("/")
    return dict(run=parts[-3], episode=parts[-1], **(at_stop or {}), **(first or dict(block_entity="")))


if __name__ == "__main__":
    out, comp, roots = sys.argv[1], sys.argv[2], sys.argv[3:]
    grade = {r["scenario_id"]: r for r in csv.DictReader(open(comp, encoding="utf-8"))}
    eps = [p for r in roots for p in glob.glob(f"{r}/oracle/gen_*")]
    with Pool(8) as p:
        rows = [x for x in p.map(one, eps, chunksize=20) if x]
    for x in rows:
        g = grade.get(x["episode"][4:], {})
        x.update(grade_oracle=g.get("grade_oracle"), grade_oracle_exp=g.get("grade_oracle_exp"), cell=g.get("cell"))
    keys = sorted({k for x in rows for k in x}, key=lambda k: list(rows[0]).index(k) if k in rows[0] else 99)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys); w.writeheader(); w.writerows(rows)
    print(len(rows))
