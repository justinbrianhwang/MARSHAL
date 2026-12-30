"""CARLA instantiation check of generated scenes: the real executor for a few simulated seconds (cameras attached, no
frames written), recording whether the scene sets up (ego spawn and settled pose, traffic light, stop line, every required actor).

    python scripts/scenegen_instantiate_check.py <manifest.jsonl> <out_dir> [--per-station 1] [--extra 0] [--seed 0]

Picks, among VALID scenes, `--per-station` scenes for every station used, plus `--extra` more at random (fixed seed).
Writes <out_dir>/instantiate.csv. Episode folders go to <out_dir>/runs/ (scene logs only).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import scenegen_run as R  # noqa: E402
from marshal_bench.scenarios import _common as C  # noqa: E402

SIM_S = 4.0
POSE_T_S = 2.0


def _line_offset(sc, sl):
    """Resolved stop line minus the scene's boundary, along and across the ego heading (work-zone boundaries excluded)."""
    from marshal_bench.scenegen.compile import boundary_and_spawn
    import math
    if sl.get("x") is None or (sc["layout"].get("work_zone_offset_m") or 0):
        return dict(line_along_m=None, line_across_m=None)
    g = boundary_and_spawn(sc)
    y = math.radians(g["yaw_deg"]); dx, dy = sl["x"] - g["boundary_xy"][0], sl["y"] - g["boundary_xy"][1]
    return dict(line_along_m=round(dx * math.cos(y) + dy * math.sin(y), 3), line_across_m=round(-dx * math.sin(y) + dy * math.cos(y), 3))


def _settled_pose(ep: Path, sc) -> dict:
    """Ego pose POSE_T_S after spawn (on the approach, before any turn) vs the scene heading: a level, correctly
    oriented ego is the precondition of every expected behaviour (pitch/roll < 10 deg, heading within 15 deg)."""
    from marshal_bench.scenegen.compile import boundary_and_spawn
    last = None
    if (ep / "scene_trace.jsonl").exists():
        for line in open(ep / "scene_trace.jsonl", encoding="utf-8"):
            d = json.loads(line)
            if d["sim_time"] < POSE_T_S:
                continue
            last = next((x for x in d["actors"] if x.get("role") == "ego" and x.get("alive") and "yaw" in x), None)
            break
    if last is None:            # no ego sample at POSE_T_S (trace too short or ego gone): not settled
        return dict(ego_pitch=None, ego_roll=None, ego_yaw_err=None, pose_ok=False)
    err = abs((last["yaw"] - boundary_and_spawn(sc)["yaw_deg"] + 180.0) % 360.0 - 180.0)
    return dict(ego_pitch=last["pitch"], ego_roll=last["roll"], ego_yaw_err=round(err, 2),
                pose_ok=abs(last["pitch"]) < 10 and abs(last["roll"]) < 10 and err < 15)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest"); ap.add_argument("out")
    ap.add_argument("--per-station", type=int, default=1); ap.add_argument("--extra", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0); ap.add_argument("--controller", default="oracle_exp")
    a = ap.parse_args()
    rows = [json.loads(l) for l in open(a.manifest, encoding="utf-8")]
    valid = [r for r in rows if r["status"] == "VALID"]
    by_st = {}
    for r in valid:
        by_st.setdefault(r["layout"]["station"], []).append(r)
    rng = random.Random(a.seed)
    pick = []
    for st in sorted(by_st):
        pick += rng.sample(by_st[st], min(a.per_station, len(by_st[st])))
    rest = [r for r in valid if r not in pick]
    pick += rng.sample(rest, min(a.extra, len(rest)))
    orig_compile = R.compile_scene

    def short(sc):
        cfg = orig_compile(sc)
        cfg["timeout_sec"] = SIM_S
        cfg["episode_id"] = cfg["episode_id"] + "_inst"
        return cfg
    R.compile_scene = short

    def no_write(fn):
        def f(world, ego, frames_dir, *x, **k):
            cam = fn(world, ego, frames_dir, *x, **k)
            if cam is not None:
                cam.stop(); cam.listen(lambda img: None)
            return cam
        return f
    C.attach_chase_camera, C.attach_ego_camera = no_write(C.attach_chase_camera), no_write(C.attach_ego_camera)
    carla = R.import_carla()
    client = carla.Client("localhost", 2000); client.set_timeout(120.0)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    res = []
    for sc in pick:
        row = R.run_one(client, sc, a.controller, out / "runs")
        ep = Path(row.get("episode_dir") or "")
        rj = json.load(open(ep / "result.json", encoding="utf-8")) if (ep / "result.json").exists() else {}
        setup = ((rj.get("result") or {}).get("scene_setup") or {})
        ev = json.load(open(ep / "events.json", encoding="utf-8")) if (ep / "events.json").exists() else []
        req = next((e["payload"] for e in ev if e["name"] == "gen_required_actors"), {})
        tl = next((e["payload"] for e in ev if e["name"] == "traffic_light_setup"), {})
        sl = next((e["payload"] for e in ev if e["name"] == "stop_line_resolved"), {})
        res.append(dict(scenario_id=sc["scenario_id"], station=sc["layout"]["station"], layout_class=sc["layout"]["layout_class"],
                        exception=row.get("exception"), scene_valid=setup.get("valid"), setup_errors="; ".join(setup.get("errors") or [])[:300],
                        required_actors_valid=req.get("valid"), missing=";".join(map(str, req.get("missing") or [])),
                        traffic_light=tl.get("state"), stop_line_resolved=sl.get("resolved"),
                        **_line_offset(sc, sl), **_settled_pose(ep, sc), runtime_s=row.get("runtime_s")))
        r = res[-1]   # every stated condition; a scene without a signal device has no signal stop line to resolve
        r["instantiated"] = bool(r["scene_valid"] and r["required_actors_valid"] is not False and r["pose_ok"]   # None: officer only
                                 and (r["stop_line_resolved"] or sc.get("device") in (None, "none")))
        print(res[-1], flush=True)
    with open(out / "instantiate.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(res[0])); w.writeheader(); w.writerows(res)


if __name__ == "__main__":
    main()
