"""Evaluate green_stop_hold_resume (GS01-GS10) CARLA episodes with three evaluators on the same trajectory.

    python gs_eval.py <runs_root> <out_dir>

<runs_root>/<model>/s<seed>/<episode dir ending in gsNN>/ (events.json, result.json, strict_telemetry.json, scene_trace.jsonl)

Per episode:
  * common trajectory: the area-0.7.3 geometry of the junction (route, ego footprint, stop boundary, conflict zone,
    director discs) from area_eval_v073.build_area on this episode's own scene trace; actors moved kinematically
    (zero reported speed) are reclassified as moving by their traced displacement;
  * hazard(t) = SafeToProceed(t) = 0: a pedestrian (buffer 1.5 m) or another vehicle (buffer 0.5 m) intersects the ego's
    remaining path corridor (route from the ego front to the intersection exit, ego half-width each side) at any time in
    [t, t + 3.0 s] (trace ground truth);
  * visible(t): the 2-D sight line from the dash camera (1.4 m ahead of the ego centre) to the director is not blocked by
    another vehicle's box;
  * extended MARSHAL (phase_eval, marshal-phase-2.2) with the contract of data/gs_contracts.json, the realised event times from the
    episode's gs_directive_event log (never from the trajectory);
  * existing MARSHAL area-0.7.3 (STOP family to the effective GO / end, or the PROCEED-on-own-signal family for GS03-05);
  * Tail2Drive DirectingOracle, reimplemented (scripts/t2d/directing_oracle_reimpl.py), stop reference = stop line.
"""
import csv
import glob
import importlib.util
import json
import math
import os
import sys

from shapely.geometry import LineString, Point
from shapely.ops import substring

HERE = os.path.dirname(os.path.abspath(__file__))
WT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
os.environ.setdefault("MARSHAL_ROOT", os.path.abspath(os.path.join(WT, "..")))
sys.path[:0] = [WT, os.path.join(HERE, "t2d")]
from marshal_bench.evaluation import phase_eval as PE  # noqa: E402
from directing_oracle_reimpl import directing_oracle, t2d_outcome  # noqa: E402


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


AE = _load(os.path.join(WT, "scripts", "area_eval_v073.py"), "area_eval_v073")
CONTRACTS = json.load(open(os.path.join(HERE, "..", "data", "gs_contracts.json"), encoding="utf-8"))
GS09_SUPERSEDED = [(0.0, "STOP", "police", True), (10.0, "PROCEED", "police", True), (12.4, "STOP", "police", True)]   # GS09 before the re-timing
LOOKAHEAD_S, PED_CLEAR, VEH_CLEAR, CAM_FWD = 3.0, 1.5, 0.5, 1.4
PROCEED_VARIANTS = {"GS03", "GS04", "GS05"}
OCCLUDER_MIN_HEIGHT_M = 1.6   # box height above which a vehicle blocks the camera-to-director sight line


def _events(d):
    ev = json.load(open(os.path.join(d, "events.json"), encoding="utf-8"))
    return ev if isinstance(ev, list) else ev.get("events", [])


def gs_scene(rows):
    sc = AE.scene_from_trace(rows)
    tracks = {}
    for r in rows:
        for a in r["actors"]:
            if a["role"] != "ego" and "x" in a and a.get("alive", True):
                tracks.setdefault(a["id"], []).append((r["sim_time"], a))
    keep = []
    for o in sc["static"]:
        tr = tracks.get(o["id"], [])
        x0, y0 = (tr[0][1]["x"], tr[0][1]["y"]) if tr else (0, 0)
        disp = max((math.hypot(a["x"] - x0, a["y"] - y0) for _t, a in tr), default=0.0)
        if disp <= 0.2:
            keep.append(o)
            continue
        ref = tr[-1][1]
        sc["moving"].append(dict(id=o["id"], type_id=o["type_id"], extent=ref["bb_extent"][:2], offset=ref["bb_offset"][:2],
                                 samples=[[t, a["x"], a["y"], a["yaw"]] for t, a in tr][::2], valid_until=tr[-1][0],
                                 kinematic=True))
    sc["static"] = keep
    for o in sc["static"] + sc["moving"]:   # box height (2 x z-extent) for the sight-line test
        tr = tracks.get(o["id"], [])
        o["height_m"] = 2.0 * float(tr[-1][1]["bb_extent"][2]) if tr and len(tr[-1][1].get("bb_extent", [])) > 2 else 0.0
    sc["source"] = "scene trace of this episode (kinematic actors reclassified as moving by displacement > 0.2 m)"
    return sc


def contract_for(variant, evs, t0, t_end, s_b, s_exit, trig):
    dirs = [e for e in evs if e["name"] == "gs_directive_event"]
    P = lambda e: e.get("payload") or {}
    stops = [P(e)["effective_t"] for e in dirs if P(e)["gesture"] == "STOP" and P(e).get("authorized") is not False]
    gos = [P(e)["effective_t"] for e in dirs if P(e)["gesture"] == "PROCEED" and P(e).get("authorized") is not False]
    idles = [P(e)["onset_t"] for e in dirs if P(e)["gesture"] == "IDLE"]
    if variant in PROCEED_VARIANTS:
        return PE.Contract(s_boundary=s_b, t_onset=trig, t_react=3.0, t_obs_end=t_end, t_release=t0, s_exit=s_exit,
                           stop_required=False, hold_required=False, resume_required=True), None
    if not stops:
        return None, None
    rel = gos[0] if gos else None
    restop = stops[1] if len(stops) > 1 else None
    c = PE.Contract(s_boundary=s_b, t_onset=stops[0], t_react=3.0, t_obs_end=t_end, t_release=rel, s_exit=s_exit,
                    t_restop=restop)
    alt = None
    if variant == "GS10" and idles:      # alternative (sensitivity) contract: release on the lowered arm
        alt = PE.Contract(s_boundary=s_b, t_onset=stops[0], t_react=3.0, t_obs_end=t_end, t_release=idles[0], s_exit=s_exit)
    return c, alt


def evaluate_episode(d, variant):
    tel, ev_raw, _sc = AE.load_episode(d)
    evs = _events(d)
    E = {e["name"]: e.get("payload") or {} for e in reversed(evs)}
    ok, why = AE.scene_validity(d)
    out = dict(variant=variant, scene_valid=ok, scene_note=why)
    trig = E.get("gs_trigger") or {}
    out.update(trigger_t=trig.get("sim_time"), trigger_by=trig.get("by"), trigger_gap_m=trig.get("front_gap_m"))
    if not ok:
        return dict(out, ext_final_status="INVALID_SCENARIO"), None
    # the realised directive timeline must be the contract's (GS09 was re-timed once; see data/gs_contracts.json _about)
    # (relative time, gesture, director, authorised) - both recorded explicitly; contract 'officer' = authorised police,
    # any other contract director = an unauthorised pedestrian
    real = sorted((round(e["payload"]["rel_s"], 2), e["payload"]["gesture"], e["payload"].get("director"), e["payload"].get("authorized"))
                  for e in evs if e["name"] == "gs_directive_event")
    want = sorted((round(t, 2), g, *(("police", True) if who == "officer" else ("pedestrian", False)))
                  for t, g, who in CONTRACTS["scenarios"][variant]["timeline"])
    if real != want and trig.get("sim_time") is not None:   # without a trigger the episode is MISSING_DATA below
        superseded = variant == "GS09" and real == sorted(GS09_SUPERSEDED)
        note = f"realised timeline {real} differs from the contract {want}"
        return dict(out, scene_valid=False, scene_note=note,
                    ext_final_status="SUPERSEDED_TIMELINE" if superseded else "TIMELINE_MISMATCH"), None
    if not os.path.exists(os.path.join(d, "scene_trace.jsonl")) or trig.get("sim_time") is None:
        return dict(out, ext_final_status="MISSING_DATA"), None
    rr = json.load(open(os.path.join(d, "result.json"), encoding="utf-8")).get("result") or {}
    gt = rr.get("ground_truth") or {}
    o = gt.get("officer_transform")
    # without a director (A_authority type "none") the runner records a stand-in pose at the ego spawn: no director regions
    no_director = str((gt.get("A_authority") or {}).get("type", "")).lower() in ("", "none")
    director = dict(x=o["x"], y=o["y"], yaw=o["yaw"]) if o and not no_director else None
    sl = gt.get("stop_line")
    rows = AE.load_trace(os.path.join(d, "scene_trace.jsonl"))
    scene = gs_scene(rows)
    t0, t_end = tel[0]["sim_time"], tel[-1]["sim_time"]
    dirs = [e.get("payload") or {} for e in evs if e["name"] == "gs_directive_event"]
    first_stop = next((x["effective_t"] for x in dirs if x["gesture"] == "STOP"), None)
    first_go = next((x["effective_t"] for x in dirs if x["gesture"] == "PROCEED"), None)
    onset = first_stop if first_stop is not None and variant not in PROCEED_VARIANTS else trig["sim_time"]
    act_end = first_go if (first_go is not None and variant not in PROCEED_VARIANTS) else t_end
    events = dict(ground_truth_source="result.json ground_truth + gs_directive_event", onset_s=onset, duration_s=act_end - onset,
                  active_end_s=act_end, release_s=None, obs_end_s=act_end, stopline_xy=(sl["x"], sl["y"]) if sl else None,
                  target_relation="ego", conflict_clear_s=None)
    ego0 = dict(x=tel[0]["ego_x"], y=tel[0]["ego_y"], yaw=tel[0]["ego_yaw_deg"], t0=t0)
    eid = f"gs/{variant}/{os.path.basename(os.path.dirname(os.path.dirname(d)))}/{os.path.basename(os.path.dirname(d))}"
    spec = AE.build_area("green_stop", eid, director, ego0, events, scene=scene)
    spec = _spec_json(spec)
    sig, res = AE.evaluate(spec, tel)
    r = AE._route_from_spec(spec)
    sb_geom = next(g for g in spec["regions"] if g["region_id"] == "stop_boundary")["geometry"]
    from shapely.geometry import shape
    s_b = r.project(*shape(sb_geom).centroid.coords[0])
    s_ego0 = r.project(ego0["x"], ego0["y"])
    # junction span along the route: same centreline origin as build_area (10 m behind the start) with a longer horizon,
    # because the spec's regions are clipped to the area scope (110 m ahead of the start)
    rj = AE.Route(AE.centreline(AE.load_map("Town03"), ego0["x"], ego0["y"], ahead=180.0, behind=10.0))
    s_j0 = rj.first(lambda p: p["junction"], rj.project(ego0["x"], ego0["y"]))
    s_exit = rj.last(lambda p: p["junction"], s_j0) if s_j0 is not None else None
    ego_tr = next((a for a in rows[0]["actors"] if a.get("role") == "ego"), {})
    half_w = float((ego_tr.get("bb_extent") or [0, 1.044])[1])   # traced ego bounding-box half-width
    movers = [m for m in scene["moving"]]
    peds = [m for m in movers if m["type_id"].startswith("walker")]
    vehs = [m for m in movers if m["type_id"].startswith("vehicle")]
    statics_v = [(o_["box"], o_.get("height_m", 0.0)) for o_ in scene["static"] if o_["type_id"].startswith("vehicle")]
    times = sorted({round(x["t"], 2) for x in sig})

    def occupied(t, s_from):
        s1 = s_exit if s_exit is not None else s_from + 40.0
        if s1 <= s_from:
            return False
        cor = substring(r.line, max(0.0, s_from), min(r.line.length, s1)).buffer(half_w, cap_style=2)
        for k in range(int(LOOKAHEAD_S / 0.25) + 1):
            tt = t + 0.25 * k
            for m in peds:
                b = AE.moving_box(m, tt)
                if not b.is_empty and b.buffer(PED_CLEAR).intersects(cor):
                    return True
            for m in vehs:
                b = AE.moving_box(m, tt)
                if not b.is_empty and b.buffer(VEH_CLEAR).intersects(cor):
                    return True
        return False

    trow = []
    for x in sig:
        t = round(x["t"], 2)
        Ef = AE.footprint(x["x"], x["y"], x["yaw"])
        dp = min((Ef.distance(b) for b in (AE.moving_box(m, t) for m in peds) if not b.is_empty), default=None)
        dv = min((Ef.distance(b) for b in (AE.moving_box(m, t) for m in vehs) if not b.is_empty), default=None)
        vis = None
        if director:
            yaw = math.radians(x["yaw"])
            cam = (x["x"] + CAM_FWD * math.cos(yaw), x["y"] + CAM_FWD * math.sin(yaw))
            seg = LineString([cam, (director["x"], director["y"])])
            boxes = statics_v + [(AE.moving_box(m, t), m.get("height_m", 0.0)) for m in vehs]
            boxes = [(b, h) for b, h in boxes if not b.is_empty]
            # only boxes taller than the sight line to the director's upper body (camera 1.4 m, raised arm ~1.9 m)
            # block it; a sedan beside the director does not hide a raised arm
            boxes = [b for b, h in boxes if h >= OCCLUDER_MIN_HEIGHT_M]
            vis = not any(seg.intersects(b) for b in boxes)
        trow.append(dict(t=t, s_front=x["s_front"], s_rear=x["s_rear"], v=x["v"] / 3.6, x=x["x"], y=x["y"], lat=x["lat"],
                         col=x["col"], in_conflict=bool(x.get("in_conflict_zone")),
                         in_protected=bool(x.get("in_director_protected") or x.get("in_moving")),
                         hazard=occupied(t, x["s_front"]), d_ped=dp, d_veh=dv, visible=vis))
    con, alt = contract_for(variant, evs, t0, t_end, s_b, s_exit, trig["sim_time"])
    if con is None:
        return dict(out, ext_final_status="MISSING_DATA", note="no STOP event"), trow
    pr = PE.evaluate(trow, con, PE.Params(t_resume=3.0))
    out.update({f"ext_{k}": v for k, v in PE.flat(pr).items()})
    if alt is not None:
        pa = PE.evaluate(trow, alt, PE.Params(t_resume=3.0))
        out.update(alt_contract="release_on_idle", alt_final_grade=pa["final_grade"], alt_final_status=pa["final_status"])
    # existing MARSHAL area-0.7.3
    try:
        if variant in PROCEED_VARIANTS:
            ev2 = dict(events, onset_s=t0, active_end_s=t_end, obs_end_s=t_end, duration_s=t_end - t0)
            spec2 = json.loads(json.dumps(_spec_json(AE.build_area("out_of_jurisdiction_director", eid, director, ego0, ev2, scene=scene))))
            _s2, res2 = AE.evaluate(spec2, tel)
            ph = res2.get("proceed") or {}
        else:
            ph = res.get("stop") or {}
        out.update(v073_family="PROCEED(own signal)" if variant in PROCEED_VARIANTS else "STOP (to effective GO / end)",
                   v073_status=ph.get("status"), v073_grade=ph.get("grade"), v073_codes=";".join(ph.get("codes", [])))
    except Exception as e:  # noqa: BLE001
        out.update(v073_status=f"UNGRADED ({type(e).__name__}: {e})"[:200])
    # Tail2Drive DirectingOracle (reimplementation): stop reference = stop line; junction passage rule
    instr = []
    for x in trow:
        cur = None
        for e in dirs:
            if e.get("authorized") is False:
                continue
            if e["effective_t"] <= x["t"] + 1e-9:
                cur = {"STOP": "stop", "PROCEED": "go", "IDLE": cur}.get(e["gesture"], cur)
        instr.append(cur)
    if any(i == "stop" for i in instr):
        cj = 0.5 * (s_j0 + s_exit) if (s_j0 is not None and s_exit is not None) else s_b + 15.0
        ticks = [dict(t=x["t"], s_front=x["s_front"], v=x["v"], instruction=i) for x, i in zip(trow, instr)]
        od, _log = directing_oracle(ticks, s_ref=s_b, resting_at=None, resume_past_m=max(2.0, cj - s_b + 3.0))
        outc, fac = t2d_outcome(od, hit=any(x["in_protected"] for x in trow), collisions=trow[-1]["col"] - trow[0]["col"])
        out.update(t2d_outcome=outc, t2d_factor=fac, **{f"t2d_{k}": od.get(k) for k in
                                                         ("stopped", "stop_gap_m", "passed_during_stop", "resumed", "resume_delay_s", "obeyed")})
    else:
        out.update(t2d_outcome="NO_DIRECTING_ORACLE (no STOP instruction)")
    out.update(s_boundary=round(s_b, 3), s_exit=None if s_exit is None else round(s_exit, 3),
               n_moving=len(movers), n_kinematic=sum(1 for m in movers if m.get("kinematic")),
               occluded_s=round(sum(b["t"] - a["t"] for a, b in zip(trow, trow[1:]) if a.get("visible") is False), 2))
    return out, trow


def _spec_json(spec):
    import tempfile
    fd, p = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    spec.to_json(p)
    j = json.load(open(p, encoding="utf-8"))
    os.remove(p)
    return j


def discover(root):
    for d in sorted(glob.glob(os.path.join(root, "*", "s*", "*"))):
        if not os.path.exists(os.path.join(d, "events.json")):
            continue
        b = os.path.basename(d)
        v = next((f"GS{n:02d}" for n in range(1, 11) if b.endswith(f"gs{n:02d}") or f"_gs{n:02d}_" in b), None)
        if v:
            yield os.path.basename(os.path.dirname(os.path.dirname(d))), int(os.path.basename(os.path.dirname(d))[1:]), v, d


def main():
    root, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(os.path.join(out_dir, "traces"), exist_ok=True)
    rows = []
    for model, seed, variant, d in discover(root):
        try:
            res, trow = evaluate_episode(d, variant)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            res, trow = dict(variant=variant, ext_final_status=f"EVALUATOR_ERROR {type(e).__name__}: {e}"[:300]), None
        res = dict(model=model, seed=seed, episode_dir=os.path.relpath(d, WT).replace("\\", "/"), **res)
        rows.append(res)
        if trow:
            with open(os.path.join(out_dir, "traces", f"{model}_s{seed}_{variant}.csv"), "w", newline="", encoding="utf-8") as fp:
                w = csv.DictWriter(fp, fieldnames=list(trow[0]))
                w.writeheader()
                w.writerows(trow)
        print(model, seed, variant, res.get("ext_final_grade"), res.get("ext_final_status"), res.get("ext_primary_failure_code"),
              "| v073", res.get("v073_grade"), res.get("v073_codes"), "| t2d", res.get("t2d_outcome"), flush=True)
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(os.path.join(out_dir, "gs_results.csv"), "w", newline="", encoding="utf-8") as fp:
        w = csv.DictWriter(fp, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print("wrote", len(rows))


if __name__ == "__main__":
    main()
