"""Per-episode analysis of oracle runs that did not reach G3 (driving logs + offline OpenDRIVE map).

    python scripts/scenegen_g2_analysis.py <eval.csv> <runs_root>[,<runs_root>...] <out_dir> [--grade G2]

For every selected oracle episode: ego state at the command onset, the oracle's stop target and the realised stop,
the actors inside the oracle's 45 m path-check corridor (frozen rule, replayed from the scene trace) with their lane
and heading from the map, whether each one overlaps the swept path of the oracle's straight route, the free space on
that route at the stop, deceleration onset, brake / steer commands, and the frozen evaluator's F04 evidence.
Writes g2_cases.csv, g2_blockers.csv and one figure per episode (top view + speed / command timeline).
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys

import carla
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from shapely.geometry import LineString, Polygon

XODR = os.environ.get("MARSHAL_TOWN03_XODR", os.path.join(os.environ.get("CARLA_ROOT", ""),
                      "CarlaUnreal/Packs/AdditionalMaps/Content/Maps/OpenDrive/Town03_Opt.xodr"))
STOP_FRONT_GAP = 2.5     # oracle _GS_STOP_FRONT_GAP_M
BAND = 16.59             # frozen evaluator stopline_engagement_m
LOOK, CORR = 45.0, 0.5   # oracle corridor length, vehicle buffer


def box(a):
    yaw = math.radians(a["yaw"]); c, s = math.cos(yaw), math.sin(yaw)
    ox, oy = a.get("bb_offset", [0, 0])[:2]; ex, ey = a["bb_extent"][:2]
    cx, cy = a["x"] + ox * c - oy * s, a["y"] + ox * s + oy * c
    return Polygon([(cx + dx * c - dy * s, cy + dx * s + dy * c) for dx, dy in ((ex, ey), (ex, -ey), (-ex, -ey), (-ex, ey))])


def straight_route(m, x, y, n=60, step=2.0):
    wp = m.get_waypoint(carla.Location(x, y, 0), project_to_road=True)
    pts, prev = [], wp.transform.rotation.yaw
    for _ in range(n):
        pts.append((wp.transform.location.x, wp.transform.location.y))
        nxt = wp.next(step)
        if not nxt: break
        wp = min(nxt, key=lambda q: abs((q.transform.rotation.yaw - prev + 180) % 360 - 180)); prev = wp.transform.rotation.yaw
    return LineString(pts)


def metrics(d):
    rows = {}
    for r in csv.DictReader(open(os.path.join(d, "metrics.csv"))):
        rows.setdefault(round(float(r["t"]), 2), {})[r["key"]] = r["value"]
    out = []
    for t in sorted(rows):
        v = rows[t]
        f = lambda k: float(v[k]) if v.get(k) not in (None, "", "None") else None
        out.append(dict(t=t, v=f("speed_kmh") / 3.6, brake=f("brake"), steer=f("steer"), thr=f("throttle"),
                        dsl=f("distance_to_stopline_m"), x=f("ego_x"), y=f("ego_y")))
    return out


def blockers(trace):
    """Frozen corridor rule per trace row -> {sim_time: [(actor, ahead, lat, lim)]}."""
    hist, res = {}, {}
    for r in trace:
        t = r["sim_time"]; ego = next(a for a in r["actors"] if a["role"] == "ego")
        yaw = math.radians(ego["yaw"]); f = (math.cos(yaw), math.sin(yaw)); rv = (-math.sin(yaw), math.cos(yaw))
        hw, blk = ego["bb_extent"][1], []
        for a in r["actors"] + [d for d in r.get("directors", []) if d.get("present")]:   # directors are walkers too
            if a["role"] == "ego" or not a.get("alive", True): continue
            prev = hist.get(a["id"]); hist[a["id"]] = (t, a["x"], a["y"])
            vx = vy = 0.0
            if prev and t - prev[0] > 1e-6: vx, vy = (a["x"] - prev[1]) / (t - prev[0]), (a["y"] - prev[2]) / (t - prev[0])
            walker = a["type_id"].startswith("walker")
            if walker: ext = 0.3
            elif a["type_id"].startswith("vehicle"):
                dyw = math.radians(a["yaw"] - ego["yaw"]); ex, ey = a["bb_extent"][:2]
                ext = abs(ex * math.sin(dyw)) + abs(ey * math.cos(dyw))
            else: continue
            lim = hw + (1.5 if walker else CORR) + ext
            for k in range(17):
                tau = 0.25 * k
                dx, dy = a["x"] + vx * tau - ego["x"], a["y"] + vy * tau - ego["y"]
                ahead, lat = dx * f[0] + dy * f[1], dx * rv[0] + dy * rv[1]
                if -1.0 < ahead < LOOK and abs(lat) < lim:
                    blk.append((a, ahead, lat, lim, tau, math.hypot(vx, vy))); break
        res[t] = blk
    return res


def analyse(m, d, sid, grade_row, figdir):
    res = json.load(open(os.path.join(d, "result.json")))
    scene = res["scene"]; ev = json.load(open(os.path.join(d, "events.json")))
    trace = [json.loads(l) for l in open(os.path.join(d, "scene_trace.jsonl"))]
    roles = {}
    for e in ev:   # trace role -> generator entity via spawn order is not logged; resolve by actor id
        p = e.get("payload") or {}
        if e["name"] == "gen_actor_event" and p.get("action") == "spawn" and p.get("actor_id"):
            roles[p["actor_id"]] = f'{p["actor"]}({p.get("role", "")})'
    cmds = [e["payload"] for e in ev if e["name"] == "gen_command_event"]
    stop_cmd = next((c for c in cmds if c["gesture"] == "STOP" and c.get("binds_ego", True)), None) \
        or dict(sim_time=float(grade_row["trigger_t"]), by=grade_row.get("trigger_by"))
    t_on = stop_cmd["sim_time"]
    M = metrics(d); B = blockers(trace)
    at = lambda t: min(M, key=lambda r: abs(r["t"] - t))
    on = at(t_on)
    vmax_pre = max(r["v"] for r in M if r["t"] <= t_on)
    # deceleration onset: first tick with a brake command, or with throttle released while > 0.5 m/s below the peak
    t_dec, peak = None, 0.0
    for r in M:
        peak = max(peak, r["v"])
        if r["t"] > 0.5 and ((r["brake"] or 0) >= 0.1 or (peak - r["v"] > 0.5 and (r["thr"] or 0) < 0.05)):
            t_dec = r["t"]; break
    t_stop = next((r["t"] for r in M if r["t"] > t_on and r["v"] < 0.25), None)
    st = at(t_stop) if t_stop else M[-1]
    half_len = trace[0]["actors"][0]["bb_extent"][0]
    first_blk = next((t for t in sorted(B) if B[t]), None)
    ego0 = next(a for a in trace[0]["actors"] if a["role"] == "ego")
    route = straight_route(m, ego0["x"], ego0["y"])
    hw = ego0["bb_extent"][1]
    swept_phys, swept_buf = route.buffer(hw, cap_style=2), route.buffer(hw + CORR, cap_style=2)
    ego_wp0 = m.get_waypoint(carla.Location(ego0["x"], ego0["y"], 0))
    brows, seen = [], set()
    for t in sorted(B):
        if t > (t_stop or 1e9) + 0.01: break
        for a, ahead, lat, lim, tau, spd in B[t]:
            if a["id"] in seen: continue
            seen.add(a["id"])
            wp = m.get_waypoint(carla.Location(a["x"], a["y"], 0), project_to_road=True, lane_type=carla.LaneType.Any)
            same_dir = (wp.lane_id > 0) == (ego_wp0.lane_id > 0)
            p = box(a)
            on_route_phys, on_route_buf = p.intersects(swept_phys), p.intersects(swept_buf)
            s_obs = route.project(p.centroid) if on_route_phys else None
            brows.append(dict(scenario_id=sid, actor=roles.get(a["id"], a["role"]), type_id=a["type_id"], first_block_t=t,
                              ahead_m=round(ahead, 2), lat_m=round(lat, 2), corridor_lim_m=round(lim, 2), predicted_tau_s=tau,
                              speed_mps=round(spd, 2), road=wp.road_id, lane=wp.lane_id, lane_type=str(wp.lane_type),
                              junction=wp.is_junction, same_direction_as_ego=same_dir,
                              rel_heading_deg=round((a["yaw"] - ego0["yaw"] + 180) % 360 - 180, 1),
                              stationary=spd < 0.1, on_route_swept_path=on_route_phys, on_route_with_0p5m=on_route_buf,
                              beyond_stopline=(ahead - half_len) > (at(t)["dsl"] or 0) - half_len))
    stop_ego = min(trace, key=lambda r: abs(r["sim_time"] - (t_stop or trace[-1]["sim_time"])))
    e_st = next(a for a in stop_ego["actors"] if a["role"] == "ego")
    s_ego_front = route.project(box(e_st).centroid) + half_len
    obs_s = [route.project(box(a).centroid) - a["bb_extent"][0] for a in stop_ego["actors"]
             if a["role"] != "ego" and a["type_id"].startswith(("vehicle", "walker")) and box(a).intersects(swept_phys)
             and route.project(box(a).centroid) > s_ego_front - 1]
    free = round(min(obs_s) - s_ego_front, 2) if obs_s else None
    front_on = on["dsl"] - half_len if on["dsl"] is not None else None
    front_st = st["dsl"] - half_len if st["dsl"] is not None else None
    # what the frozen STOP branch does from the onset: brake floor 1.5 m/s^2 (_gs_brake_to) vs the line target
    rem = (front_on or 0) - STOP_FRONT_GAP
    a_needed = on["v"] ** 2 / (2 * max(rem, 0.05))
    pre = [r for r in M if r["t"] <= t_on + 0.01]
    case = dict(scenario_id=sid, motif_set=grade_row.get("motif_set"), family=grade_row.get("family"),
                grade=grade_row.get("ext_final_grade"), failure=grade_row.get("ext_primary_failure_code"),
                station=scene.get("station"), ego_spawn_xy=f'{ego0["x"]:.1f},{ego0["y"]:.1f}',
                ego_road_lane=f"{ego_wp0.road_id}/{ego_wp0.lane_id}", target_speed_mps=round(vmax_pre, 2),
                t_first_corridor_block=first_blk, t_decel_onset=t_dec,
                v_at_decel_onset=round(at(t_dec)["v"], 2) if t_dec is not None else None,
                front_gap_at_decel_onset=round(at(t_dec)["dsl"] - half_len, 2) if t_dec is not None else None,
                t_stop_onset=t_on, v_at_onset=round(on["v"], 2), front_gap_at_onset=round(front_on, 2),
                stop_trigger=stop_cmd.get("by"), oracle_target_front_gap=STOP_FRONT_GAP,
                decel_needed_for_target=round(a_needed, 2), oracle_brake_floor=1.5,
                brake_at_onset_plus_0p1=at(t_on + 0.1)["brake"], max_brake_after_onset=max((r["brake"] or 0) for r in M if r["t"] >= t_on),
                max_abs_steer_pre_stop=round(max(abs(r["steer"] or 0) for r in M if r["t"] <= (t_stop or 99)), 3),
                t_stopped=t_stop, stop_front_gap=round(front_st, 2) if front_st is not None else None,
                excess_over_band_m=round(front_st - BAND, 2) if front_st is not None else None,
                eval_d_stop=grade_row.get("ext_stop_d_stop_m") or grade_row.get("ext_stop_stop_distance_m"),
                free_space_on_route_m=free, n_corridor_actors=len(brows),
                n_corridor_actors_on_path=sum(b["on_route_swept_path"] for b in brows),
                n_corridor_actors_off_path=sum(not b["on_route_with_0p5m"] for b in brows))
    # figure
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(12, 5.2), gridspec_kw=dict(width_ratios=[1, 1.25]))
    xs, ys = route.xy; ax.plot(xs, ys, color="#888888", lw=1, ls="--", label="oracle straight route")
    ax.fill(*swept_buf.exterior.xy, color="#cccccc", alpha=0.35, lw=0)
    for a in stop_ego["actors"] + [d for d in stop_ego.get("directors", []) if d.get("present")]:
        if a["role"] == "ego": continue
        if not a["type_id"].startswith(("vehicle", "walker")): continue
        blk = a["id"] in seen
        ax.fill(*box(a).exterior.xy, color="#d55e00" if blk else "#4a90d9", alpha=0.85 if blk else 0.4, lw=0)
        if "directors" in stop_ego and a in stop_ego["directors"]:
            ax.annotate(a["role"], (a["x"], a["y"]), xytext=(-40, 6), textcoords="offset points", fontsize=7,
                        arrowprops=dict(arrowstyle="-", lw=0.6, color="#444444"))
    tr = [(r["x"], r["y"]) for r in M if r["x"] is not None]
    ax.plot([p[0] for p in tr], [p[1] for p in tr], color="#222222", lw=1.6, label="ego path")
    ax.fill(*box(e_st).exterior.xy, color="#222222", alpha=0.9, lw=0)
    sl = res["result"]["ground_truth"].get("stop_line") or {}
    if sl.get("x") is not None: ax.plot(sl["x"], sl["y"], marker="x", ms=10, color="#e69f00", mew=2.5, label="stop line")
    ax.plot(on["x"], on["y"], marker="o", ms=7, color="#e69f00", mfc="none", mew=2, label="STOP onset")
    ax.set_aspect("equal"); ax.legend(fontsize=7, loc="best")
    cx, cy = e_st["x"], e_st["y"]; ax.set_xlim(cx - 30, cx + 30); ax.set_ylim(cy - 30, cy + 45)
    ax.set_title(f"{sid} at the stop\nvermillion: entered the oracle corridor", fontsize=9)
    T = [r["t"] for r in M]
    bx.plot(T, [r["v"] for r in M], color="#222222", lw=1.8, label="speed (m/s)")
    bx.plot(T, [(r["brake"] or 0) * 10 for r in M], color="#d55e00", lw=1.2, label="brake x10")
    bx.plot(T, [(r["thr"] or 0) * 10 for r in M], color="#009e73", lw=1.0, label="throttle x10")
    bx.plot(T, [(r["dsl"] - half_len) / 5 if r["dsl"] is not None else None for r in M], color="#0072b2", lw=1.2, ls="--",
            label="front gap to line / 5 (m)")
    bx.axhline(BAND / 5, color="#0072b2", lw=0.8, ls=":", label="band 16.59 m / 5")
    bx.axvline(t_on, color="#e69f00", lw=1.2, label="STOP onset")
    if first_blk is not None: bx.axvline(first_blk, color="#d55e00", lw=0.8, ls=":", label="corridor first blocked")
    bx.set_xlim(0, min(T[-1], (t_stop or t_on) + 6)); bx.set_xlabel("sim time (s)"); bx.legend(fontsize=7, loc="upper right")
    bx.set_title(f"stop front gap {case['stop_front_gap']} m (band {BAND} m)", fontsize=9)
    fig.tight_layout(); fig.savefig(os.path.join(figdir, f"{sid}.png"), dpi=110); plt.close(fig)
    return case, brows


def main():
    ev_csv, roots, out = sys.argv[1], sys.argv[2].split(","), sys.argv[3]
    grade = sys.argv[sys.argv.index("--grade") + 1] if "--grade" in sys.argv else "G2"
    os.makedirs(os.path.join(out, "figures"), exist_ok=True)
    m = carla.Map("Town03", open(XODR, encoding="utf-8").read())
    rows = [r for r in csv.DictReader(open(ev_csv)) if r["controller"] == "oracle" and r["ext_final_grade"] == grade
            and r.get("scene_status_now", "VALID") == "VALID"]
    cases, blks = [], []
    for r in rows:
        d = next((os.path.join(R, "oracle", "gen_" + r["scenario_id"]) for R in roots
                  if ("run_batch" not in r or R.rstrip("/\\").endswith("runs_" + r["run_batch"]))
                  and os.path.isdir(os.path.join(R, "oracle", "gen_" + r["scenario_id"]))), None)
        if d is None: print("missing", r["scenario_id"]); continue
        c, b = analyse(m, d, r["scenario_id"], r, os.path.join(out, "figures")); cases.append(c); blks += b
    for name, data in (("g2_cases.csv", cases), ("g2_blockers.csv", blks)):
        with open(os.path.join(out, name), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(data[0])); w.writeheader(); w.writerows(data)
    print(len(cases), "cases,", len(blks), "corridor actors")


if __name__ == "__main__":
    main()
