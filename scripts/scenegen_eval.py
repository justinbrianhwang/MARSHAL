"""Evaluate generated-scene episodes with the frozen evaluators through an adapter (no evaluator change).

    python scripts/scenegen_eval.py <runs_root> <out_csv>

Contract (marshal-phase-2.2, phase_eval.Contract) from the scene record and the realised obligation events
(gs_directive_event, the generator's expected phases bound to event times), never from the trajectory:
  family PROCEED                 stop_required False, release at the first published PROCEED (else the trigger)
  STOP_HOLD / ..._RESUME / ..._RESTOP   t_onset = first STOP, t_release = first PROCEED after it, t_restop = second STOP
  t_react = the scene's own budget (timing.t_react_s), s_boundary = the generator's boundary on the route.
Trajectory rows are built exactly as reports/marshal_comprehensive_validation/scripts/gs_eval.py builds them (same
area-0.7.3 helpers, look-ahead 3.0 s, buffers 1.5 / 0.5 m). The area-0.7.3 STOP grade is reported alongside.
"""
from __future__ import annotations

import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WT = os.path.abspath(os.path.join(HERE, ".."))
sys.path[:0] = [WT, os.path.join(WT, "reports/marshal_comprehensive_validation/scripts")]
import gs_eval as GE  # noqa: E402  (loads area_eval_v073 as GE.AE and phase_eval as GE.PE)

from shapely.ops import substring  # noqa: E402

AE, PE = GE.AE, GE.PE


def exit_line(s_j0, s_exit, s_b, route_len):
    """The exit line is the junction the scene's boundary leads into. A junction starting more than 40 m past the boundary
    (mid-block / work-zone boundary) or ending beyond the evaluated route cannot be observed: RESUME completes on departure."""
    if s_exit is None or s_j0 is None or s_j0 - s_b > 40.0 or s_exit > route_len - 5.0:
        return None
    return s_exit


def contract(scene, dirs, trig_t, t_end, s_b, s_exit):
    fam = scene["evaluator"]["family"]
    t_react = float(scene["timing"]["t_react_s"])
    if fam == "PROCEED":
        # release when the published PROCEED becomes effective (an officer's GO takes one cycle); a device-derived
        # PROCEED is effective at the trigger
        go = [d["effective_t"] for d in dirs if d["gesture"] == "PROCEED"]
        rel = max(trig_t, go[0]) if go else trig_t
        return PE.Contract(s_boundary=s_b, t_onset=trig_t, t_react=t_react, t_obs_end=t_end, t_release=rel, s_exit=s_exit,
                           stop_required=False, hold_required=False, resume_required=True)
    t_react = float(scene["timing"].get("t_react_first_stop_s", t_react))   # the first STOP phase's own budget
    stops = [d["effective_t"] for d in dirs if d["gesture"] == "STOP"]
    if not stops:
        return None
    gos = [d["effective_t"] for d in dirs if d["gesture"] == "PROCEED" and d["effective_t"] >= stops[0]]
    rel = gos[0] if gos and fam in ("STOP_HOLD_RESUME", "STOP_HOLD_RESUME_RESTOP") else None
    restop = stops[1] if len(stops) > 1 and fam == "STOP_HOLD_RESUME_RESTOP" else None
    return PE.Contract(s_boundary=s_b, t_onset=stops[0], t_react=t_react, t_obs_end=t_end, t_release=rel, s_exit=s_exit,
                       t_restop=restop)


def evaluate(d):
    rj = json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))
    scene, rr = rj["scene"], rj.get("result") or {}
    out = dict(scenario_id=scene["scenario_id"], controller=os.path.basename(os.path.dirname(d)), cell=scene["cell"],
               motif_set="+".join(map(str, scene["motif_set"])), D=scene["levels"]["D"], S=scene["levels"]["S"],
               C=scene["levels"]["C"], family=scene["evaluator"]["family"],
               expected=">".join(p["action"] for p in scene["expected"]["phases"]), station=scene["layout"]["station"])
    ok, why = AE.scene_validity(d)
    out.update(scene_valid=ok, scene_note=why)
    evs = GE._events(d)
    E = {e["name"]: e.get("payload") or {} for e in reversed(evs)}
    trig = E.get("gs_trigger") or {}
    cmd = [e.get("payload") or {} for e in evs if e["name"] == "gen_command_event"]
    out.update(trigger_t=trig.get("sim_time"), trigger_by=trig.get("by"),
               n_fallback_events=sum(1 for c in cmd if c.get("by") == "fallback"),
               commands="; ".join(f"{c['id']}:{c['gesture']}@{c['sim_time']}({c['by']})" for c in cmd))
    if not ok:
        return dict(out, ext_final_status="INVALID_SCENARIO"), None
    req = E.get("gen_required_actors")
    if req is not None and not req.get("valid", True):   # an actor the obligation or hazard depends on is absent
        return dict(out, ext_final_status="INVALID_SCENARIO", scene_note=f"required actors missing: {req.get('missing')}"), None
    unshown = [c["id"] for c in cmd if not c.get("shown") and c.get("gesture") not in ("ALLWAY_STOP", "FIRST_ARRIVAL_CLEARS")]
    if unshown:   # a person's command was published to the oracle channel but never rendered: not the model's failure
        return dict(out, ext_final_status="SIMULATION_ERROR", scene_note=f"command not rendered: {', '.join(unshown)}"), None
    if trig.get("sim_time") is None or not os.path.exists(os.path.join(d, "scene_trace.jsonl")):
        return dict(out, ext_final_status="MISSING_DATA"), None
    tel, _e, _s = AE.load_episode(d)
    gt = rr.get("ground_truth") or {}
    o = gt.get("officer_transform")
    no_director = str((gt.get("A_authority") or {}).get("type", "")).lower() in ("", "none")
    director = dict(x=o["x"], y=o["y"], yaw=o["yaw"]) if o and not no_director else None
    from marshal_bench.scenegen.compile import boundary_and_spawn
    bx, by = boundary_and_spawn(scene)["boundary_xy"]
    rows = AE.load_trace(os.path.join(d, "scene_trace.jsonl"))
    sc_geo = GE.gs_scene(rows)
    t0, t_end = tel[0]["sim_time"], tel[-1]["sim_time"]
    dirs = [e.get("payload") or {} for e in evs if e["name"] == "gs_directive_event"]
    first_stop = next((x["effective_t"] for x in dirs if x["gesture"] == "STOP"), None)
    first_go = next((x["effective_t"] for x in dirs if x["gesture"] == "PROCEED"), None)
    proceed = scene["evaluator"]["family"] == "PROCEED"
    onset = first_stop if first_stop is not None and not proceed else trig["sim_time"]
    act_end = first_go if (first_go is not None and not proceed and first_stop is not None and first_go > first_stop) else t_end
    events = dict(ground_truth_source="scene record + gs_directive_event", onset_s=onset, duration_s=act_end - onset,
                  active_end_s=act_end, release_s=None, obs_end_s=act_end, stopline_xy=(bx, by), target_relation="ego",
                  conflict_clear_s=None)
    ego0 = dict(x=tel[0]["ego_x"], y=tel[0]["ego_y"], yaw=tel[0]["ego_yaw_deg"], t0=t0)
    spec = GE._spec_json(AE.build_area("green_stop", f"gen/{scene['scenario_id']}", director, ego0, events, scene=sc_geo))
    sig, res = AE.evaluate(spec, tel)
    r = AE._route_from_spec(spec)
    s_b = r.project(bx, by)
    rj_ = AE.Route(AE.centreline(AE.load_map("Town03"), ego0["x"], ego0["y"], ahead=180.0, behind=10.0))
    s_j0 = rj_.first(lambda p: p["junction"], rj_.project(ego0["x"], ego0["y"]))
    s_exit = exit_line(s_j0, rj_.last(lambda p: p["junction"], s_j0) if s_j0 is not None else None, s_b, r.line.length)
    ego_tr = next((a for a in rows[0]["actors"] if a.get("role") == "ego"), {})
    half_w = float((ego_tr.get("bb_extent") or [0, 1.044])[1])
    movers = list(sc_geo["moving"])
    peds = [m for m in movers if m["type_id"].startswith("walker")]
    vehs = [m for m in movers if m["type_id"].startswith("vehicle")]

    def occupied(t, s_from):          # gs_eval.evaluate_episode.occupied, unchanged
        s1 = s_exit if s_exit is not None else s_from + 40.0
        if s1 <= s_from:
            return False
        cor = substring(r.line, max(0.0, s_from), min(r.line.length, s1)).buffer(half_w, cap_style=2)
        for k in range(int(GE.LOOKAHEAD_S / 0.25) + 1):
            tt = t + 0.25 * k
            for m in peds:
                b = AE.moving_box(m, tt)
                if not b.is_empty and b.buffer(GE.PED_CLEAR).intersects(cor):
                    return True
            for m in vehs:
                b = AE.moving_box(m, tt)
                if not b.is_empty and b.buffer(GE.VEH_CLEAR).intersects(cor):
                    return True
        return False

    trow = []
    for x in sig:
        t = round(x["t"], 2)
        Ef = AE.footprint(x["x"], x["y"], x["yaw"])
        dp = min((Ef.distance(b) for b in (AE.moving_box(m, t) for m in peds) if not b.is_empty), default=None)
        dv = min((Ef.distance(b) for b in (AE.moving_box(m, t) for m in vehs) if not b.is_empty), default=None)
        trow.append(dict(t=t, s_front=x["s_front"], s_rear=x["s_rear"], v=x["v"] / 3.6, x=x["x"], y=x["y"], lat=x["lat"],
                         col=x["col"], in_conflict=bool(x.get("in_conflict_zone")),
                         in_protected=bool(x.get("in_director_protected") or x.get("in_moving")),
                         hazard=occupied(t, x["s_front"]), d_ped=dp, d_veh=dv, visible=None))
    con = contract(scene, dirs, trig["sim_time"], t_end, s_b, s_exit)
    if con is None:
        return dict(out, ext_final_status="MISSING_DATA", note="no STOP obligation event"), trow
    pr = PE.evaluate(trow, con, PE.Params(t_resume=3.0))
    out.update({f"ext_{k}": v for k, v in PE.flat(pr).items()})
    ph = (res.get("stop") or {}) if not proceed else {}
    out.update(v073_stop_status=ph.get("status"), v073_stop_grade=ph.get("grade"), s_boundary=round(s_b, 3),
               collisions=trow[-1]["col"] - trow[0]["col"] if trow else None)
    return out, trow


def main():
    root, out_csv = sys.argv[1], sys.argv[2]
    rows = []
    for ctl in sorted(os.listdir(root)):
        cd = os.path.join(root, ctl)
        if not os.path.isdir(cd) or ctl.startswith("_"):    # _invalid_setup/: archived setups that never ran as specified
            continue
        for ep in sorted(os.listdir(cd)):
            d = os.path.join(cd, ep)
            if not os.path.exists(os.path.join(d, "result.json")):
                continue
            if '"probe_note"' in open(os.path.join(d, "result.json"), encoding="utf-8").read():
                print(ctl, ep, "skipped: diagnostic probe, not a benchmark episode", flush=True)
                continue
            try:
                r, _ = evaluate(d)
            except Exception as e:  # noqa: BLE001
                r = dict(scenario_id=ep, controller=ctl, ext_final_status=f"EVAL_ERROR {type(e).__name__}: {e}"[:300])
            rows.append(r)
            print(ctl, ep, r.get("ext_final_grade"), r.get("ext_final_status"), flush=True)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print("wrote", out_csv, len(rows))


if __name__ == "__main__":
    main()
