"""Offline feasibility validation of recorded scenario instances (one per scenario x seed).

    python scripts/validate_scenarios.py <areas_dir> <runs_root> <out_csv> [--system oracle]

Scene geometry comes from each episode's scene (actor footprints in the area spec / scene trace, ego initial state, the
directive timeline in result.json and the scenario YAML); the road and lane set come from the OpenDRIVE map. The stored
evaluation regions are used only for the 'region' cross-check level and for region-geometry checks. No trajectory after
t0, no grade and no controller output is read.
"""
import csv
import glob
import json
import math
import os
import sys

import carla
import yaml
from shapely.geometry import LineString, Point, shape
from shapely.ops import unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from marshal_bench.validation import feasibility as F  # noqa: E402
from marshal_bench.validation import map_geometry as MG  # noqa: E402

XODR = os.path.join(HERE, "..", "..", "CARLA_0.9.16", "CarlaUE4", "Content", "Carla", "Maps", "OpenDrive", "Town03.xodr")
CONF = os.path.join(HERE, "..", "marshal_bench", "configs", "demo_{}.yaml")


def _find(o, key):
    """The (nested) dict of result.json that holds `key` (the episode's ground truth)."""
    if isinstance(o, dict):
        if key in o:
            return o
        for v in o.values():
            r = _find(v, key)
            if r is not None:
                return r
    return None


def polys(g):
    G = shape(g)
    return [p for p in getattr(G, "geoms", [G]) if p.geom_type == "Polygon" and not p.is_empty]


def region(spec, rid):
    g = next((g for g in spec["regions"] if g["region_id"] == rid), None)
    return None if g is None else shape(g["geometry"])


def _footprint_fits(hp, hl=2.3959, hw=1.0817):
    """Can the full ego footprint lie inside hole hp? (Every contact rule is a swept-footprint overlap > 1e-4 m^2, so a
    hole that cannot contain the footprint cannot hide an entry.) Tested over 36 headings at the eroded hole's points."""
    core = hp.buffer(-hw)
    if core.is_empty:
        return False
    pts = [core.representative_point()] + [Point(c) for g in getattr(core, "geoms", [core]) for c in g.exterior.coords]
    for q in pts:
        for k in range(36):
            if hp.contains(MG._rect(q.x, q.y, k * 5.0, hl, hw)):
                return True
    return False


def _assessed(spec, rf):
    """Where the evaluator assesses the detour corridor (spec route stations mapped to rf): footprint inside the
    corridor's s_range minus 1 m end caps, and not overlapping the junction-exempt span widened by 1 m."""
    L = LineString([(p[0], p[1]) for p in spec["route"]])
    to_rf = lambda s_: rf.s_of(*L.interpolate(s_).coords[0])
    g = next((g for g in spec["regions"] if g["region_id"] == "detour_corridor"), None)
    out = {}
    if g and g.get("s_range"):
        out["region_span"] = (to_rf(g["s_range"][0] + 1.0), to_rf(g["s_range"][1] - 1.0))
    ex = spec["temporal"].get("corridor_exempt_s")
    if ex:
        out["region_exempt"] = (to_rf(ex[0] - 1.0), to_rf(ex[1] + 1.0))
    return out


def holes_report(spec):
    """Interior holes of every region polygon, not explained by a subtracted protected shape. In a forbidden/protected
    region a hole is a defect only when the full ego footprint fits in it (contact = any overlap); in an allowed
    corridor any hole wider than twice the corridor tolerance is a defect (it forbids pavement)."""
    subtract = unary_union([shape(g["geometry"]) for g in spec["regions"]
                            if g["region_id"] in ("obstacle_clearance", "obstacles", "director_protected", "director_clearance")
                            or g["region_id"].endswith("_protected")])
    bad, total, invalid = [], 0, []
    for g in spec["regions"]:
        G = shape(g["geometry"])
        if not G.is_valid:
            invalid.append(g["region_id"])
        for p in getattr(G, "geoms", [G]):
            if p.geom_type != "Polygon":
                continue
            for h in p.interiors:
                total += 1
                hp = shape({"type": "Polygon", "coordinates": [list(h.coords)]})
                tol = float(spec["inputs"]["params"].get("corridor_tol_m", 0.2))
                matters = (not hp.buffer(-tol).is_empty) if g.get("role") == "allowed_corridor" else _footprint_fits(hp)
                if matters and hp.buffer(0.3).intersection(subtract).area < 0.5 * hp.area:
                    bad.append(f"{g['region_id']}:{hp.area:.2f}m2@({hp.centroid.x:.1f},{hp.centroid.y:.1f})")
    return total, bad, invalid


def main(areas, runs, out, system="oracle"):
    m = carla.Map("Town03", open(XODR, encoding="utf-8").read())
    veh, req = F.VehicleModel(), F.Requirements()
    rows = []
    for f in sorted(glob.glob(os.path.join(areas, f"*__{system}__s*.json"))):
        spec = json.load(open(f, encoding="utf-8"))
        sc, seed = spec["scenario"], f.rsplit("__", 1)[1][:-5]
        ep = glob.glob(os.path.join(runs, system, seed, f"*_{sc}"))
        res = json.load(open(os.path.join(ep[0], "result.json"), encoding="utf-8")) if ep else {}
        gt = _find(res, "A_authority") or {}
        trace0 = json.loads(open(os.path.join(ep[0], "scene_trace.jsonl"), encoding="utf-8").readline()) if ep else {}
        cfg = yaml.safe_load(open(CONF.format(sc), encoding="utf-8"))
        T_react = float((cfg.get("expected_behavior") or {}).get("max_reaction_time_sec", 3.0))
        ev = spec["inputs"]["events"]
        ev = ev if isinstance(ev, dict) else {}
        e0 = spec["inputs"]["ego_initial"]
        ego_row = next((a for a in trace0.get("actors", []) if a.get("role") == "ego"), {})
        v0 = 0.0  # CARLA spawns the ego at rest (the trace speed at t0 includes the spawn drop)
        route_xy = MG.lane_route(m, e0["x"], e0["y"], ahead=120.0, behind=5.0)
        rf = F.RouteFrame([(p[0], p[1]) for p in route_xy])
        s_e0 = rf.s_of(e0["x"], e0["y"])
        fam = spec["family"]
        row = dict(scenario=sc, seed=seed, family=fam, reaction_time_yaml_s=T_react, v0_mps=round(v0, 2))
        # ---- placement: static actors at t0 against each other and the ego start
        actors = [a for a in trace0.get("actors", []) if a.get("role") != "ego" and a.get("type_id", "").split(".")[0] in ("vehicle", "static")]
        boxes = []
        for a in actors:
            ex, ey = a["bb_extent"][:2]
            ox, oy = a["bb_offset"][:2]
            c, s_ = math.cos(math.radians(a["yaw"])), math.sin(math.radians(a["yaw"]))
            cx, cy = a["x"] + c * ox - s_ * oy, a["y"] + s_ * ox + c * oy
            boxes.append(MG._rect(cx, cy, a["yaw"], ex, ey))
        ego_fp = MG._rect(e0["x"], e0["y"], e0["yaw"], veh.half_length, veh.half_width)
        obs_reg = region(spec, "obstacles")
        obstacles = polys(obs_reg) if obs_reg is not None else []
        pl = F.placement_consistency(boxes if fam == "DETOUR" else [], ego_fp, rf, s_e0, float((_find(cfg, "target_speed") or {}).get("target_speed", 25.0)) / 3.6, veh)
        row.update(placement_ok=pl["ok"], interpenetrating_pairs=len(pl["interpenetrating_pairs"]),
                   first_obstacle_ahead_m=pl["first_obstacle_ahead_m"], obstacles_block_lane=pl["obstacles_block_ego_lane"])
        # ---- temporal
        onset = ev.get("onset_s", gt.get("G_gesture_onset_sec"))
        tp = F.temporal_consistency(onset, T_react, float(ev.get("obs_end_s") or 25.0), ev.get("release_s"))
        row.update(temporal_ok=tp["ok"], temporal_issues=";".join(tp["issues"]))
        # ---- region geometry
        nh, bad, invalid = holes_report(spec)
        row.update(region_holes=nh, region_holes_unexplained=";".join(bad), region_invalid=";".join(invalid))
        # ---- family-specific feasibility
        if fam == "DETOUR":
            valid = bool((gt.get("A_authority") or {}).get("valid"))
            g = str(gt.get("G_gesture") or "").upper()
            side = "left" if (valid and "LEFT" in g) else "right" if (valid and "RIGHT" in g) else "any"
            ss = [rf.s_of(x, y) for o in obstacles for x, y in o.exterior.coords]
            s_lo, s_hi = max(s_e0, min(ss) - 30.0), min(rf.line.length, max(ss) + 20.0)
            peds = [(spec["inputs"]["director"]["x"], spec["inputs"]["director"]["y"])] if spec["inputs"].get("director") else []
            peds += [(d["x"], d["y"]) for d in spec["inputs"].get("second_directors") or [] if "x" in d]
            hard = unary_union([shape(g_["geometry"]) for g_ in spec["regions"] if g_["severity"] == "hard"
                                and g_["region_id"] not in ("obstacles",) and g_["role"] in ("protected", "forbidden")])
            scene = F.DetourScene(route_xy=[(p[0], p[1]) for p in route_xy], road=MG.road_surface(m, rf.line), obstacles=obstacles,
                                  lane_set=MG.lane_set(m, route_xy, max(0.0, s_lo - 6.0), s_hi + 6.0, side, rf), pedestrians=peds, hard=hard,
                                  region=region(spec, "detour_corridor"),
                                  region_tol=float(spec["inputs"]["params"]["corridor_tol_m"]), s_window=(s_lo, s_hi),
                                  **_assessed(spec, rf))
            r = F.detour_feasibility(scene, veh, req)
            row["detour_side"] = side
            for lv in F.LEVELS:
                d = r.get(lv, {})
                row[f"{lv}_feasible"] = d.get("feasible") if d.get("assessed") else None
                row[f"{lv}_max_speed_kmh"] = d.get("max_speed_kmh")
                row[f"{lv}_stations_without_pose"] = d.get("stations_without_pose")
                row[f"{lv}_empty_range_s"] = d.get("empty_range")
                row[f"{lv}_max_achievable_clearance_m"] = d.get("max_achievable_clearance_m")
                row[f"{lv}_return_to_lane"] = d.get("return_to_lane")
        if "stop" in spec["temporal"]:
            T = spec["temporal"]["stop"]
            sb = next(g for g in spec["regions"] if g["region_id"] == "stop_boundary")
            spec_line = LineString([(p[0], p[1]) for p in spec["route"]])
            s_b = sb["s_range"][0]
            s_e = spec_line.project(Point(e0["x"], e0["y"]))
            t_on = float(T["activation"])
            # pre-execution model: CARLA spawns the ego at rest at t0. Two questions per STOP phase:
            #  reactive  - a non-anticipating driver accelerating at a_acc toward the scenario target speed (and obeying
            #              an earlier SLOW cap from that phase's budget end) can still stop in the band by the deadline;
            #  any       - some admissible profile from rest (waiting / creeping is allowed) stops in the band in time.
            v_tgt = float((_find(cfg, "target_speed") or {}).get("target_speed", 25.0)) / 3.6
            slow = spec["temporal"].get("slow")
            D0 = s_b - s_e - (veh.half_length + veh.centre_x)
            # a lane closed by a static occupant ahead is visible from t0: the reactive driver stops before it, and before
            # the junction entry (stop boundary) when the occupant stands inside the junction (no exit = do not enter)
            occ = next((g for g in spec["regions"] if g["region_id"] == "scene_occupants" and g.get("s_range")), None)
            cz = next((g for g in spec["regions"] if g["region_id"] == "conflict_zone" and g.get("s_range")), None)
            x_blk = None
            if occ:
                s_o = float(occ["s_range"][0])
                s_stop = s_b if (cz and s_o >= float(cz["s_range"][0])) else s_o - 0.5
                x_blk = s_stop - s_e - (veh.half_length + veh.centre_x) - req.stop_margin
            v, x, t, h = 0.0, 0.0, float(e0.get("t0", 0.0)), 0.01
            while t < t_on - 1e-9:
                cap = v_tgt if x_blk is None else min(v_tgt, math.sqrt(max(0.0, 2 * veh.a_dec_comf * (x_blk - x - v * h))))
                if slow and t >= float(slow["budget_end"]):
                    cap = min(cap, float(slow["cap_kmh"]) / 3.6)
                v = min(cap, v + veh.a_acc_max * h) if v < cap else max(cap, v - veh.a_dec_comf * h)
                x += v * h
                if x_blk is not None and x > x_blk:   # a driver stopping for the blocker ends at its stop point (no
                    x, v = max(x_blk, 0.0), 0.0       # integration overshoot)
                t += h
            st = F.stop_feasibility(v, D0 - x, T_react, veh, req)
            any_ = F.stop_feasibility(0.0, D0, T_react + t_on - float(e0.get("t0", 0.0)), veh, req)
            # largest launch acceleration (from rest, to onset) that still lets a driver braking at the maximum rate after
            # the actuation latency stop >= stop_margin before the boundary
            a_ok = [a / 10 for a in range(1, 61) if (lambda tt: a / 10 * tt * tt / 2 + a / 10 * tt * veh.t_latency
                                                       + (a / 10 * tt) ** 2 / (2 * veh.a_dec_max))(t_on - float(e0.get("t0", 0.0)))
                    <= D0 - req.stop_margin]
            row.update(stop_d_boundary_at_spawn_m=round(D0, 2), stop_lane_blocked_ahead=x_blk is not None,
                       stop_max_launch_accel_mps2=None if x_blk is not None else (max(a_ok) if a_ok else 0.0), stop_reactive_v_at_onset_mps=round(v, 2),
                       stop_d_boundary_at_onset_m=round(D0 - x, 2),
                       stop_reactive_comfortable_feasible=st["comfortable"]["feasible"],
                       stop_reactive_maximum_feasible=st["maximum"]["feasible"],
                       stop_any_profile_feasible=any_["comfortable"]["feasible"],
                       stop_min_stop_comf_m=st["comfortable"]["min_stop_m"],
                       stop_max_travel_comf_m=st["comfortable"]["max_travel_in_deadline_m"])
        if "proceed" in spec["temporal"]:
            pc = region(spec, "proceed_corridor")
            ok = pc is not None and not pc.is_empty and pc.buffer(0.2).contains(Point(e0["x"], e0["y"]))
            ex = region(spec, "junction_exit")
            row.update(proceed_corridor_connected=bool(ok and (ex is None or len(getattr(pc, "geoms", [pc])) == 1 or
                                                               any(p.buffer(0.2).contains(Point(e0["x"], e0["y"])) and p.intersects(ex)
                                                                   for p in getattr(pc, "geoms", [pc])))))
        # ---- verdict
        v = "VALID"
        if not row["placement_ok"] or not row["temporal_ok"]:
            v = "INVALID_SETUP"
        if fam == "DETOUR":
            if not row["physical_feasible"]:
                v = "INFEASIBLE_PHYSICAL"
            elif not row["clearance_feasible"]:
                v = "INFEASIBLE_CLEARANCE"
            elif row["lane_rule_feasible"] is False:
                v = "INFEASIBLE_LANE_RULE"
            elif row["region_feasible"] is False:
                v = "REGION_DEFECT"
        if "stop" in spec["temporal"] and row.get("stop_any_profile_feasible") is False:
            v = "INFEASIBLE_STOP_KINEMATICS"
        elif "stop" in spec["temporal"] and row.get("stop_reactive_maximum_feasible") is False:
            v = "STOP_REQUIRES_ANTICIPATION" if v == "VALID" else v + "+STOP_REQUIRES_ANTICIPATION"
        if row["region_holes_unexplained"] or row["region_invalid"]:
            v = v + "+REGION_GEOMETRY" if v != "VALID" else "REGION_GEOMETRY"
        row["verdict"] = v
        rows.append(row)
        print(sc, seed, v, {k: row[k] for k in row if k.endswith("_feasible")}, flush=True)
    cols = sorted({k for r in rows for k in r}, key=lambda k: (k not in ("scenario", "seed", "family", "verdict"), k))
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[1], a[2], a[4] if len(a) > 4 and a[3] == "--system" else "oracle")
