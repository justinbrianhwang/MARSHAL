"""Offline audit of non-ego actor behaviour in recorded scene traces (no simulator).

Input : reports/marshal_icml_benchmark/_work/agents/trace_index.csv (scripts/icml_agent_audit_index.py)
Output: reports/marshal_icml_benchmark/_work/agents/
          agent_flags.csv      one row per (episode, actor, flag)
          agent_episodes.csv   one row per episode (actors, mapping, collisions, validity events)
          agent_actors.csv     one row per (group, category): denominators
          agent_summary.csv    counts and rates per (group, category, flag)

Usage: python scripts/icml_agent_audit.py [--every N] [--match SUBSTR] [--workers K]

Definitions (tick = one trace record, 20 Hz):
  derived speed   horizontal distance between consecutive records / sim_time difference
  teleport        one-tick step > 1.5 m (30 m/s) that the recorded speed does not explain
  removed         z drops more than 20 m below the first z (scripted removal parks an actor underground)
  accel / jerk    finite differences of the derived speed; teleport and removal ticks are excluded
  overlap         2-D oriented boxes (separating-axis test) with overlapping z intervals, penetration > 0.02 m
Every threshold is a constant below.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool

OUT = "reports/marshal_icml_benchmark/_work/agents"
TELEPORT_STEP_M = 1.5
REMOVED_DZ_M = 20.0
VEH_ACCEL = 8.0          # m/s^2
PED_ACCEL = 10.0
VEH_JERK = 100.0         # m/s^3
PED_JERK = 200.0
Z_DRIFT_M = 0.3          # z range inside one 2 m x 2 m cell
DIRECTOR_DISP_M = 0.5
WALKER_DISP_M = 0.5      # unscripted walker (background, standing)
STATIC_VEH_DISP_M = 0.1
STATIONARY_M = 0.05
MOVING_VEH = 0.5         # m/s, for yaw-vs-travel
MOVING_PED = 0.3
YAW_TRAVEL_DEG = 30.0
VEH_YAW_RATE = 120.0     # deg/s
PED_YAW_RATE = 720.0
PEN_M = 0.02
CONTACT_GAP_M = 0.3      # nearest box closer than this at the onset of a displacement = contact
PREFIRST_M = 0.5

GEN_CATEGORY = {"crash": "crash_vehicle", "parked": "parked_vehicle", "oncoming": "oncoming_vehicle",
                "lead_occluder": "lead_truck", "occluder": "moving_truck", "pre_command_occluder": "moving_truck",
                "first_arrival": "cross_traffic_vehicle", "cross_traffic": "cross_traffic_vehicle",
                "background": "background_pedestrian", "standing": "standing_pedestrian",
                "crossing": "crossing_pedestrian", "crossing_pedestrian": "crossing_pedestrian",
                "worker_in_zone": "crossing_pedestrian"}
GIVER_CATEGORY = {"police": "officer", "flagger": "flagger", "crossing_guard": "flagger", "civilian": "civilian_director"}
AUTH_CATEGORY = {"police": "officer", "flagger": "flagger", "crossing_guard": "flagger", "pedestrian": "civilian_director",
                 "civilian": "civilian_director", "construction_worker": "flagger"}
# categories that the scenario scripts to stay where they are spawned
STATIC_CATS = {"crash_vehicle", "parked_vehicle", "police_emergency_vehicle", "static_vehicle", "construction_prop"}
UNSCRIPTED_WALKERS = {"background_pedestrian", "standing_pedestrian"}


def group_of(run_set: str) -> str:
    top = run_set.split("/")[0]
    if top == "_scenegen_v3":
        return "v3_main_6824" if "/runs/expanded_s" in run_set and "_incomplete" not in run_set else "v3_other"
    return {"_scenegen_v2": "scenegen_v2", "_scenegen": "scenegen_v1", "_gi": "gesture_v1", "_gi2": "gesture_v2"}.get(top, "legacy_fixed")


def type_category(type_id: str) -> str:
    t = type_id or ""
    if t.startswith("walker"):
        return "pedestrian_unmapped"
    if t.startswith("static.prop") or t.startswith("static"):
        return "construction_prop"
    if any(k in t for k in ("cop", "police", "ambulance", "firetruck")):
        return "police_emergency_vehicle"
    if any(k in t for k in ("carlacola", "sprinter", "fuso", "truck")):
        return "truck_unmapped"
    return "vehicle_unmapped"


def gen_slots(scene: dict, events: list):
    """Expected order of the executor's extra-actor list (marshal_generated_demo._Gen.setup): index -> (eid, role, category).
    Returns (slots, exact) where exact is False when a spawn outcome had to be assumed."""
    ents = scene.get("entities") or []
    spawned = {}
    for e in events:
        if e.get("name") == "gen_actor_event" and (e.get("payload") or {}).get("action") == "spawn":
            spawned[e["payload"].get("actor")] = e["payload"].get("spawned")
    slots, exact = [], True
    persons = [e for e in ents if e.get("kind") == "authority_person"]
    for p in persons[1:]:
        slots.append((p["id"], "authority_person", GIVER_CATEGORY.get(p.get("giver"), "civilian_director")))
    for e in ents:
        kind, role, eid = e.get("kind"), e.get("role"), e.get("id")
        if kind == "authority_person":
            continue
        if kind == "prop":
            slots += [(f"{eid}_{k}", "prop", "construction_prop") for k in range(int(e.get("n", 1)))]
            continue
        if kind == "vehicle" and role in ("first_arrival", "cross_traffic"):
            sp = spawned.get(eid)
            if isinstance(sp, list):
                slots += [(f"{eid}_{k}", role, GEN_CATEGORY[role]) for k, ok in enumerate(sp) if ok]
            continue
        sp = spawned.get(eid)
        if sp is None:
            exact = False
        if kind == "vehicle" and role == "crash":
            slots.append((eid + "_b", role, "crash_vehicle"))       # the second car is appended first; its outcome is not logged
        if sp is False:
            continue
        if kind == "vehicle" and role == "static":
            bp = str(e.get("blueprint"))
            cat = "police_emergency_vehicle" if ("police" in bp or "firetruck" in bp or "ambulance" in bp) else "static_vehicle"
            slots.append((eid, role, cat))
        elif role in GEN_CATEGORY:
            slots.append((eid, role, GEN_CATEGORY[role]))
        else:
            exact = False
    return slots, exact


def obb(a):
    """(cx, cy, ux, uy, ex, ey, zlo, zhi) of an actor record; None for a degenerate box."""
    ex, ey, ez = a["bb_extent"]
    if ex < 0.02 or ey < 0.02:
        return None
    ox, oy, oz = a["bb_offset"]
    c, s = math.cos(math.radians(a["yaw"])), math.sin(math.radians(a["yaw"]))
    return (a["x"] + c * ox - s * oy, a["y"] + s * ox + c * oy, c, s, ex, ey, a["z"] + oz - ez, a["z"] + oz + ez)


def penetration(A, B) -> float:
    """Minimum overlap over the four separating axes (> 0: the boxes overlap in plan and in height)."""
    if min(A[7], B[7]) - max(A[6], B[6]) <= 0.0:
        return -1.0
    dx, dy = B[0] - A[0], B[1] - A[1]
    best = 1e9
    for ux, uy in ((A[2], A[3]), (-A[3], A[2]), (B[2], B[3]), (-B[3], B[2])):
        ra = A[4] * abs(ux * A[2] + uy * A[3]) + A[5] * abs(-ux * A[3] + uy * A[2])
        rb = B[4] * abs(ux * B[2] + uy * B[3]) + B[5] * abs(-ux * B[3] + uy * B[2])
        o = ra + rb - abs(dx * ux + dy * uy)
        if o <= 0.0:
            return o
        best = min(best, o)
    return best


def point_box_gap(px, py, B) -> float:
    dx, dy = px - B[0], py - B[1]
    lx, ly = dx * B[2] + dy * B[3], -dx * B[3] + dy * B[2]
    return math.hypot(max(0.0, abs(lx) - B[4]), max(0.0, abs(ly) - B[5]))


def ang(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def scan(row: dict) -> dict:
    path = row["path"]
    ep = dict(run_set=row["run_set"], controller=row["controller"], episode=row["episode"], group=group_of(row["run_set"]))
    flags = []
    try:
        res = json.load(open(os.path.join(path, "result.json"), encoding="utf-8")) if row["has_result"] == "1" else {}
    except Exception:  # noqa: BLE001
        res = {}
    try:
        events = json.load(open(os.path.join(path, "events.json"), encoding="utf-8")) if row["has_events"] == "1" else []
    except Exception:  # noqa: BLE001
        events = []
    scene = res.get("scene") if isinstance(res.get("scene"), dict) else {}
    inner = res.get("result") if isinstance(res.get("result"), dict) else res
    ep["scenario"] = (scene.get("scenario_id") or inner.get("scenario") or "") if isinstance(inner, dict) else ""
    ep["scene_valid"] = (res.get("row") or {}).get("scene_valid", "")
    ep["terminated"] = (res.get("row") or {}).get("terminated_reason", inner.get("terminated_reason", "") if isinstance(inner, dict) else "")
    generated = bool(scene.get("entities")) or bool(scene.get("scenario_id"))
    slots, exact = gen_slots(scene, events) if generated else ([], False)
    prim = next((e for e in scene.get("entities") or [] if e.get("kind") == "authority_person"), None)
    scripted_remove = {e.get("actor") for e in scene.get("events") or [] if e.get("kind") == "actor" and e.get("action") == "remove"}

    # ---- episode-level events
    fin_t = next((e["t"] for e in events if e.get("name") == "scenario_finished"), None)
    cols = [e for e in events if e.get("name") == "collision"]
    ep["collision_events"] = len(cols)
    ep["collision_events_after_finish"] = sum(1 for e in cols if fin_t is not None and e["t"] > fin_t)
    ep["collision_others"] = "|".join(sorted({str((e.get("payload") or {}).get("other_actor")) for e in cols}))[:120]
    ov = [e["payload"] for e in events if e.get("name") == "observation_validity"]
    ep["observation_status"] = ov[-1].get("status", "") if ov else ""
    ep["staging_violations"] = sum(1 for e in events if e.get("name") == "staging_integrity_violation")
    dc = [e["payload"] for e in events if e.get("name") == "gen_decoration_clearance"]
    ep["decoration_moved"] = sum(len(p.get("moved") or []) for p in dc)

    # ---- trace
    series = {}       # key -> dict(recs=[(i, t, rec)], kind)
    order = []
    ticks = []
    try:
        with open(os.path.join(path, "scene_trace.jsonl"), encoding="utf-8") as f:
            for i, line in enumerate(f):
                try:
                    r = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                t = r.get("sim_time")
                tick = {}
                for a in r.get("actors") or []:
                    tick[a["role"]] = a
                for d in r.get("directors") or []:
                    if d.get("present") and not d.get("null_officer") and "id" in d:
                        tick[d["role"]] = d
                for k, a in tick.items():
                    if k not in series:
                        series[k] = []
                        order.append(k)
                    series[k].append((len(ticks), t, a))
                ticks.append((t, tick))
    except Exception as ex:  # noqa: BLE001
        ep["error"] = type(ex).__name__
    n = len(ticks)
    ep["ticks"] = n
    ep["duration_s"] = ticks[-1][0] if n else 0
    if n == 0:
        ep.update(actors=0, mapping="no_trace")
        return dict(ep=ep, flags=[], actors=[])

    # ---- identity of each traced actor
    extras = [k for k in order if k.startswith("extra_") or k.startswith("second_authority_")]
    n_slots_seen = (max(int(k.rsplit("_", 1)[1]) for k in extras) + 1) if extras else 0
    mapped = generated and exact and len(slots) == n_slots_seen
    if generated and not mapped and len(slots) == n_slots_seen + 1 and any(s[0].endswith("_crash_b") or s[0].endswith("_b") for s in slots):
        slots = [s for s in slots if not s[0].endswith("_b")]     # second crash car not spawned
        mapped = exact
    ep["mapping"] = "exact" if mapped else ("type_fallback" if generated else "legacy_type")
    ident = {}
    for k in order:
        a0 = series[k][0][2]
        tid = a0.get("type_id", "")
        if k == "ego":
            ident[k] = ("ego", "ego", "ego", tid)
        elif k == "officer":
            cat = GIVER_CATEGORY.get((prim or {}).get("giver")) if prim else None
            cat = cat or AUTH_CATEGORY.get(str(a0.get("authority_type")), "director_other")
            ident[k] = ((prim or {}).get("id", "officer"), "authority_person", cat, tid)
        else:
            i = int(k.rsplit("_", 1)[1])
            if mapped and i < len(slots):
                eid, role, cat = slots[i]
                # consistency: kind of the slot against the traced blueprint
                bad = (cat.endswith("pedestrian") or role == "authority_person") != tid.startswith("walker")
                if bad:
                    ep["mapping"] = "type_fallback"
                    mapped = False
            if mapped and i < len(slots):
                ident[k] = (slots[i][0], slots[i][1], slots[i][2], tid)
            elif k.startswith("second_authority_"):
                ident[k] = (k, "authority_person", AUTH_CATEGORY.get(str(a0.get("authority_type")), "director_other"), tid)
            else:
                ident[k] = (k, "", type_category(tid), tid)
    if not mapped:      # redo with the fallback for every extra so one episode never mixes the two
        for k in extras:
            a0 = series[k][0][2]
            tid = a0.get("type_id", "")
            if k.startswith("second_authority_"):
                ident[k] = (k, "authority_person", AUTH_CATEGORY.get(str(a0.get("authority_type")), "director_other"), tid)
            else:
                ident[k] = (k, "", type_category(tid), tid)
    ep["actors"] = len(order) - (1 if "ego" in series else 0)

    def add(k, flag, t, nt, mag, unit, other="", intent=""):
        eid, role, cat, tid = ident[k]
        flags.append(dict(group=ep["group"], run_set=ep["run_set"], controller=ep["controller"], episode=ep["episode"],
                          actor=k, entity=eid, scenario_role=role, category=cat, type_id=tid, flag=flag,
                          t_first=None if t is None else round(t, 3), n_ticks=nt, magnitude=None if mag is None else round(mag, 3),
                          unit=unit, other=other, intent=intent))

    # ---- pose before the first tick (scene_actors_spawned event against the first record)
    sp = next((e["payload"] for e in events if e.get("name") == "scene_actors_spawned"), None)
    if sp:
        for a in (sp.get("actors") or []) + (sp.get("directors") or []):
            k = a.get("role")
            if k not in series or k == "ego":
                continue
            if a.get("pose_reported") is False:
                add(k, "prefirst_pose_unreported", 0.0, 1, None, "", intent="recorded_as_unavailable")
                continue
            if "x" not in a:
                continue
            f0 = series[k][0][2]
            if abs(a["x"]) < 0.01 and abs(a["y"]) < 0.01 and abs(a["z"]) < 0.01:
                add(k, "prefirst_origin_pose", 0.0, 1, math.hypot(f0.get("x", 0), f0.get("y", 0)), "m_to_first_tick", intent="defect_logging")
            elif "x" in f0 and math.hypot(a["x"] - f0["x"], a["y"] - f0["y"]) > PREFIRST_M:
                add(k, "prefirst_position_mismatch", 0.0, 1, math.hypot(a["x"] - f0["x"], a["y"] - f0["y"]), "m")

    # ---- per-actor kinematics
    live_until = {}
    for k in order:
        if k == "ego":
            continue
        eid, role, cat, tid = ident[k]
        walker, prop = tid.startswith("walker"), cat == "construction_prop"
        director = k == "officer" or k.startswith("second_authority_")
        recs = series[k]
        first_i = recs[0][0]
        if first_i > 0:
            add(k, "appears_after_first_tick", recs[0][1], 1, recs[0][1], "s")
        # disappearance / removal
        end = len(recs)
        for j, (i, t, a) in enumerate(recs):
            if not a.get("alive", True) or "x" not in a:
                add(k, "disappeared_alive_to_gone", t, len(recs) - j, None, "", intent="unexpected")
                end = j
                break
        if end == len(recs) and recs[-1][0] < n - 1:
            add(k, "disappeared_from_trace", recs[-1][1], n - 1 - recs[-1][0], None, "")
        z0 = recs[0][2].get("z", 0.0) if end else 0.0
        for j in range(end):
            if recs[j][2]["z"] < z0 - REMOVED_DZ_M:
                add(k, "removed_underground", recs[j][1], end - j, z0 - recs[j][2]["z"], "m_below",
                    intent="scripted_remove_event" if any(eid == x or eid.startswith(str(x) + "_") for x in scripted_remove) else
                    "scripted_exit" if cat in ("moving_truck", "lead_truck", "cross_traffic_vehicle", "oncoming_vehicle") else
                    "unknown_role" if not mapped else "unexpected")
                end = j
                break
        live_until[k] = recs[end - 1][0] if end else -1
        if end == 0:
            continue
        R = recs[:end]
        a0 = R[0][2]
        if any(abs(a["x"]) < 0.01 and abs(a["y"]) < 0.01 and abs(a["z"]) < 0.01 for _, _, a in R):
            j = next(j for j, (_, _, a) in enumerate(R) if abs(a["x"]) < 0.01 and abs(a["y"]) < 0.01 and abs(a["z"]) < 0.01)
            add(k, "origin_pose_in_trace", R[j][1], sum(1 for _, _, a in R if abs(a["x"]) < 0.01 and abs(a["y"]) < 0.01), None, "", intent="defect")
        v = [None] * len(R)
        tele, mism = [], 0
        max_disp, t_disp, onset = 0.0, None, None
        cells = {}
        yaw_bad, yaw_n, yaw_first, yaw_max = 0, 0, None, 0.0
        yr_bad, yr_first, yr_max = 0, None, 0.0
        diffs = []
        for j, (i, t, a) in enumerate(R):
            d0 = math.hypot(a["x"] - a0["x"], a["y"] - a0["y"])
            if d0 > max_disp:
                max_disp, t_disp = d0, t
            if onset is None and d0 > 0.05:
                onset = j
            c = (int(a["x"] // 2), int(a["y"] // 2))
            lo, hi = cells.get(c, (a["z"], a["z"]))
            cells[c] = (min(lo, a["z"]), max(hi, a["z"]))
            if j == 0:
                continue
            _, tp, ap = R[j - 1]
            dt = t - tp
            if dt <= 0:
                continue
            step = math.hypot(a["x"] - ap["x"], a["y"] - ap["y"])
            rec_v = max(a.get("speed_mps") or 0.0, ap.get("speed_mps") or 0.0)
            if step > TELEPORT_STEP_M and step > 2.0 * rec_v * dt + 0.5:
                tele.append((t, step))
                continue
            v[j] = step / dt
            if abs(v[j] - (a.get("speed_mps") or 0.0)) > 1.0:
                mism += 1
            moving = v[j] > (MOVING_PED if walker else MOVING_VEH)
            if moving:
                hd = math.degrees(math.atan2(a["y"] - ap["y"], a["x"] - ap["x"]))
                df = ang(hd, a["yaw"])
                yaw_n += 1
                diffs.append(df)
                if df > YAW_TRAVEL_DEG:
                    yaw_bad += 1
                    yaw_first = t if yaw_first is None else yaw_first
                    yaw_max = max(yaw_max, df)
            yr = ang(a["yaw"], ap["yaw"]) / dt
            if yr > (PED_YAW_RATE if walker else VEH_YAW_RATE):
                yr_bad += 1
                yr_first = t if yr_first is None else yr_first
                yr_max = max(yr_max, yr)
        acc = [None] * len(R)
        for j in range(1, len(R)):
            if v[j] is not None and v[j - 1] is not None:
                acc[j] = (v[j] - v[j - 1]) / (R[j][1] - R[j - 1][1])
            elif v[j] is not None and j == 1:
                acc[j] = v[j] / (R[j][1] - R[j - 1][1])       # starts moving on the first step
        a_lim, j_lim = (PED_ACCEL, PED_JERK) if walker else (VEH_ACCEL, VEH_JERK)
        big = [(R[j][1], abs(x)) for j, x in enumerate(acc) if x is not None and abs(x) > a_lim]
        jk = [(R[j][1], abs(acc[j] - acc[j - 1]) / (R[j][1] - R[j - 1][1])) for j in range(1, len(R))
              if acc[j] is not None and acc[j - 1] is not None]
        jbig = [x for x in jk if x[1] > j_lim]
        kin = "kinematic_script" if cat in ("moving_truck", "lead_truck", "cross_traffic_vehicle", "oncoming_vehicle") else ""
        if tele:
            add(k, "teleport", tele[0][0], len(tele), max(s for _, s in tele), "m_in_one_tick",
                intent="scripted_shuttle" if cat == "moving_truck" else ("unexpected" if cat in STATIC_CATS or walker else kin))
        if big and not prop:
            add(k, "accel_gt8_vehicle" if not walker else "accel_gt10_pedestrian", big[0][0], len(big), max(x for _, x in big), "m/s2", intent=kin)
        if jbig and not prop:
            add(k, "jerk_spike", jbig[0][0], len(jbig), max(x for _, x in jbig), "m/s3", intent=kin)
        if mism:
            add(k, "recorded_speed_differs_from_motion", None, mism, None, "ticks>1m/s", intent="physics_off_velocity_zero" if kin else "")
        zr = max((hi - lo for lo, hi in cells.values()), default=0.0)
        if zr > Z_DRIFT_M:
            add(k, "z_drift_gt0p3", None, 0, zr, "m_in_2m_cell")
        if yaw_bad >= (10 if walker else 5):
            diffs.sort()
            med = diffs[len(diffs) // 2]
            if not walker:
                add(k, "yaw_vs_travel_gt30", yaw_first, yaw_bad, yaw_max, "deg", other=f"moving_ticks={yaw_n};median={med:.0f}",
                    intent="scripted_reverse" if cat == "moving_truck" else "")
            elif med > YAW_TRAVEL_DEG:
                add(k, "pedestrian_heading_inconsistent", yaw_first, yaw_bad, med, "deg_median", other=f"moving_ticks={yaw_n}")
        if yr_bad:
            add(k, "yaw_rate_spike", yr_first, yr_bad, yr_max, "deg/s", intent=kin)
        if not walker and not prop and max_disp < STATIONARY_M:
            add(k, "stationary_whole_episode", None, len(R), max_disp, "m",
                intent="intended_static" if cat in STATIC_CATS else ("trigger_never_fired_or_static" if kin else "unknown_role"))
        # displacement of actors that have no scripted motion
        moved_lim = DIRECTOR_DISP_M if director else (WALKER_DISP_M if cat in UNSCRIPTED_WALKERS else
                                                      (STATIC_VEH_DISP_M if cat in STATIC_CATS else None))
        if moved_lim is not None and max_disp > moved_lim:
            # what was next to it when it started to move
            i_on = R[onset][0] if onset is not None else R[0][0]
            near, gap = "", 1e9
            for k2, a2 in ticks[i_on][1].items():
                if k2 == k or "x" not in a2 or not a2.get("alive", True):
                    continue
                B = obb(a2)
                if B is None:
                    continue
                g = point_box_gap(R[onset][2]["x"], R[onset][2]["y"], B) - max(a0["bb_extent"][0], a0["bb_extent"][1])
                if g < gap:
                    near, gap = k2, g
            ncat = ident[near][2] if near else ""
            contact = gap < CONTACT_GAP_M
            name = ("director_displaced_gt0p5" if director else
                    "unscripted_walker_displaced_gt0p5" if walker else "static_actor_moved")
            add(k, name, R[onset][1] if onset is not None else None, 0, max_disp, "m",
                other=f"nearest={near}:{ncat};gap_m={gap:.2f};{'contact' if contact else 'no_contact'}",
                intent="pushed_by_" + ncat if contact else "moved_without_contact")
        if walker and not director and cat not in UNSCRIPTED_WALKERS and cat != "crossing_pedestrian" and max_disp > WALKER_DISP_M:
            add(k, "walker_moved_unmapped_role", R[onset][1] if onset is not None else None, 0, max_disp, "m")

    # ---- overlaps
    pair = {}
    last = {}
    keys = [k for k in order]
    for i, (t, tick) in enumerate(ticks):
        boxes = []
        for k in keys:
            a = tick.get(k)
            if a is None or "x" not in a or not a.get("alive", True) or (k != "ego" and i > live_until.get(k, -1)):
                continue
            B = obb(a)
            if B is not None:
                boxes.append((k, B, math.hypot(B[4], B[5])))
        for x in range(len(boxes)):
            ka, A, ra = boxes[x]
            for y in range(x + 1, len(boxes)):
                kb, B, rb = boxes[y]
                if abs(A[0] - B[0]) > ra + rb or abs(A[1] - B[1]) > ra + rb:
                    continue
                key = (ka, kb)
                sig = (A, B)
                if last.get(key, (None, 0))[0] == sig:
                    p = last[key][1]
                else:
                    p = penetration(A, B)
                    last[key] = (sig, p)
                if p > PEN_M:
                    cur = pair.get(key)
                    if cur is None:
                        pair[key] = [t, 1, p, i]
                    else:
                        cur[1] += 1
                        cur[2] = max(cur[2], p)
    for (ka, kb), (t, nt, p, i0) in pair.items():
        ca, cb = ident[ka][2], ident[kb][2]
        if ka == "ego" or kb == "ego":
            o = kb if ka == "ego" else ka
            add(o, "box_overlap_with_ego", t, nt, p, "m_penetration", other="ego", intent="ego_contact")
            continue
        both = {ca, cb}
        intent = ("intended_crash_pair" if both == {"crash_vehicle"} else
                  "spawn_overlap" if i0 == 0 else "")
        add(ka, "box_overlap_actor_actor", t, nt, p, "m_penetration", other=f"{kb}:{cb}:{ident[kb][0]}", intent=intent)
        add(kb, "box_overlap_actor_actor", t, nt, p, "m_penetration", other=f"{ka}:{ca}:{ident[ka][0]}", intent=intent)
    acts = [(ident[k][2], ident[k][1]) for k in order if k != "ego"]
    return dict(ep=ep, flags=flags, actors=acts)


def _self_check() -> None:
    A = (0.0, 0.0, 1.0, 0.0, 2.0, 1.0, 0.0, 1.5)
    assert penetration(A, (3.5, 0.0, 1.0, 0.0, 2.0, 1.0, 0.0, 1.5)) > 0.4          # 0.5 m overlap along x
    assert penetration(A, (4.5, 0.0, 1.0, 0.0, 2.0, 1.0, 0.0, 1.5)) <= 0.0         # apart
    assert penetration(A, (0.0, 0.0, 1.0, 0.0, 2.0, 1.0, 5.0, 6.0)) < 0.0          # different heights
    c = math.cos(math.radians(45)); s = math.sin(math.radians(45))
    assert penetration(A, (3.2, 1.9, c, s, 1.0, 1.0, 0.0, 1.5)) <= 0.0             # rotated box clear of the corner
    assert abs(point_box_gap(5.0, 0.0, A) - 3.0) < 1e-9 and ang(170, -170) == 20


def main() -> None:
    _self_check()
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--match", default="")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 2))
    ap.add_argument("--tag", default="")
    ap.add_argument("--index", default="trace_index.csv")
    args = ap.parse_args()
    rows = [r for r in csv.DictReader(open(os.path.join(OUT, args.index), encoding="utf-8")) if args.match in r["path"]]
    rows = rows[::args.every]
    tag = args.tag
    fcols = ["group", "run_set", "controller", "episode", "actor", "entity", "scenario_role", "category", "type_id", "flag",
             "t_first", "n_ticks", "magnitude", "unit", "other", "intent"]
    ecols = ["group", "run_set", "controller", "episode", "scenario", "ticks", "duration_s", "actors", "mapping", "scene_valid",
             "terminated", "collision_events", "collision_events_after_finish", "collision_others", "observation_status",
             "staging_violations", "decoration_moved", "error"]
    denom = Counter()
    eps_per_group = Counter()
    cnt = defaultdict(lambda: [0, set(), 0.0, None])
    with open(os.path.join(OUT, f"agent_flags{tag}.csv"), "w", newline="", encoding="utf-8") as ff, \
            open(os.path.join(OUT, f"agent_episodes{tag}.csv"), "w", newline="", encoding="utf-8") as fe, Pool(args.workers) as pool:
        wf = csv.DictWriter(ff, fcols)
        we = csv.DictWriter(fe, ecols, extrasaction="ignore")
        wf.writeheader()
        we.writeheader()
        for i, out in enumerate(pool.imap_unordered(scan, rows, chunksize=8)):
            ep = out["ep"]
            we.writerow(ep)
            eps_per_group[ep["group"]] += 1
            for cat, _ in out["actors"]:
                denom[(ep["group"], cat)] += 1
            for fl in out["flags"]:
                wf.writerow(fl)
                c = cnt[(fl["group"], fl["category"], fl["flag"], fl["intent"])]
                c[0] += 1
                c[1].add((fl["run_set"], fl["controller"], fl["episode"]))
                if fl["magnitude"] is not None and fl["magnitude"] > c[2]:
                    c[2], c[3] = fl["magnitude"], f'{fl["run_set"]}/{fl["controller"]}/{fl["episode"]}@{fl["t_first"]}'
            if i % 500 == 0:
                print(i, "/", len(rows), flush=True)
    with open(os.path.join(OUT, f"agent_actors{tag}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "category", "actor_instances", "episodes_in_group"])
        for (g, c), v in sorted(denom.items()):
            w.writerow([g, c, v, eps_per_group[g]])
    with open(os.path.join(OUT, f"agent_summary{tag}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "category", "flag", "intent", "flagged_actor_instances", "actor_instances", "rate", "episodes_flagged",
                    "episodes_in_group", "max_magnitude", "max_example"])
        for (g, c, fl, it), v in sorted(cnt.items()):
            d = denom[(g, c)]
            w.writerow([g, c, fl, it, v[0], d, round(v[0] / d, 5) if d else "", len(v[1]), eps_per_group[g], v[2], v[3]])
    print("done", len(rows), "episodes")


if __name__ == "__main__":
    main()
