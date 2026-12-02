"""area-0.8-gs: GREEN STOP region evaluation with the D1 / T1 / D5 decisions (DECISIONS.md), on top of the frozen area-0.7
evaluator (imported read-only; its sha256 is checked at import, nothing in it is modified).

Changes against area-0.7, all confined to the GREEN STOP STOP phase:
  D1 (L)   the hard conflict zone starts at the ego-lane stop line (the director never bounds the zone or the stop target;
           the director stays protected by the body disk (H) and the 1.5 m clearance disk (Q)).
  B2       the zone starts exactly at its declared start (no 0.5 m waypoint gap).
  T1       the 3.0 s budget is a reaction allowance anchored at the first rendered frame (activation + 1 tick) with a 1-tick
           tolerance; graded: at rest by anchor + 3.0 s + v0/3.4 m/s^2 + 1 tick (LATE_STOP). A braking-response deadline
           (A = first brake, B = sustained braking after observation) is reported as a variant only (provisional).
           T1_INFEASIBLE (not graded) only for accuracy-only failures with H met, see grade(); design speed 27.07 km/h.
  A0       a phase that is otherwise not gradeable but shows a hard violation is graded G0 (hard_guard).
  D5       no upstream limit on the accurate stop (the 16.59 m band is dropped): any held stop >= 1.0 m before the line is accurate.
Everything else (H/C/Q/P definitions, dwell, drift, margin, engagement, grade lattice) is area-0.7 unchanged.

    python area_eval_gs08.py            -> episodes_gs08.csv, areas/*.json
"""
import csv
import dataclasses
import glob
import hashlib
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL07 = os.path.abspath(os.path.join(HERE, "..", "..", "area_all_v07", "eval"))
FROZEN_SHA256 = "e4ac93083a1167ad1d56c07c6854f4a85926fb4090584bcb5b9a3c6f7e65b694"
if hashlib.sha256(open(os.path.join(EVAL07, "area_eval.py"), "rb").read()).hexdigest() != FROZEN_SHA256:
    raise RuntimeError("frozen area-0.7 evaluator changed")
sys.path.insert(0, EVAL07)
import area_eval as A  # noqa: E402

from shapely.geometry import Polygon  # noqa: E402
from shapely.ops import substring, unary_union  # noqa: E402

AREA_VERSION = "area-0.8-gs-cl"   # main definition CL; "area-0.8-gs" (L) is computed as the reported variant
SC = "green_stop"
A_REF = 3.4            # AASHTO Green Book design deceleration for stopping sight distance (m/s^2)
BUDGET = 3.0           # unchanged expected_behavior.max_reaction_time_sec
TICK = 0.05            # simulation tick (s): observation anchor offset, deadline tolerance, trigger sampling
C2_TRIGGER_M = 33.0    # approach_c2 trigger (protocol value, unchanged)
MARGIN = 1.0           # inherited stop margin (m)
# Latest admissible brake start after the activation: observation anchor (+1 tick) + 3.0 s allowance + 1 tick tolerance.
T_RESP = TICK + BUDGET + TICK
# Design speed = the highest constant approach speed v for which the 33 m trigger guarantees the allowance: the trigger
# fires at a gap >= 33 - v*TICK (first tick at or below 33 m), and v*T_RESP + v^2/(2 a_ref) + margin must fit in that gap:
#   v^2/(2 a) + v (T_RESP + TICK) - (33 - margin) = 0  ->  v = 7.519 m/s = 27.07 km/h
_b = T_RESP + TICK
V_DESIGN_KMH = 3.6 * A_REF * (-_b + (_b * _b + 2 * (C2_TRIGGER_M - MARGIN) / A_REF) ** 0.5)
P08 = dict(A.P, approach_band_m=500.0)
C2_ROOT = os.path.join(os.path.dirname(HERE), "runs")
FROZEN_CSV = os.path.join(EVAL07, "episode_results.csv")


def build(eid, director, ego0, events, scene, tol=0.0, mode="CL"):
    """mode "L"  (area-0.8-gs): area-0.7 build with the director non-bounding; hard zone rebuilt from the stop line (+ tol).
       mode "CL" (area-0.8-gs-cl): area-0.7 build unchanged (preserved hazard definition: the frozen conflict zone, which in
                 GREEN STOP starts at the director's position); the zone is re-cut exactly at its own stored start (B2); the
                 stop line enters C through evaluate() (C-location), tol = allowed overrun of the commanded boundary.
       Both: D5 band dropped, T1 reaction-allowance deadline (evaluate)."""
    orig = A.director_surface
    if mode == "L":
        A.director_surface = lambda m, d: "not-bounding (area-0.8-gs D1 = L)"
    try:
        spec = A.build_area(SC, eid, director, ego0, events, params=P08, scene=scene)
    finally:
        A.director_surface = orig
    spec = json.loads(json.dumps(dataclasses.asdict(spec)))
    spec["version"] = "area-0.8-gs" if mode == "L" else AREA_VERSION
    spec["inputs"]["cl_mode"] = dict(mode=mode, boundary_tolerance_m=tol)
    R = {g["region_id"]: g for g in spec["regions"]}
    m = A.load_map()
    r = A.Route(A.centreline(m, ego0["x"], ego0["y"], ahead=120.0, behind=10.0))
    s_tb = R["stop_boundary"]["s_range"][0]
    _, far = R["conflict_zone"]["s_range"]
    s_cz = s_tb + tol if mode == "L" else R["conflict_zone"]["s_range"][0]
    jid = next((p["jid"] for p, s in zip(r.pts, r.s) if p["junction"] and s >= s_tb - 0.5), None)
    jl = A.junction_lane_rects(m, r, jid) if jid is not None else []
    x0, y0, yaw0 = A._point_at(r, s_cz)
    fx, fy = A.fwd(yaw0)
    rx, ry = A.right(yaw0)
    Lg = far - s_cz + 40.0
    ahead = Polygon([(x0 - rx * 60, y0 - ry * 60), (x0 + rx * 60, y0 + ry * 60),
                     (x0 + rx * 60 + fx * Lg, y0 + ry * 60 + fy * Lg), (x0 - rx * 60 + fx * Lg, y0 - ry * 60 + fy * Lg)])
    jq = unary_union([q for k, s, q, c in jl]).intersection(ahead) if jl else Polygon()
    cz = unary_union([r.same_dir_corridor(s_cz - 1.0, far), jq])          # B2: start 1 m early, then cut exactly at s_cz
    cz = cz.difference(substring(r.line, 0.0, s_cz).buffer(30.0, cap_style=2))
    g = R["conflict_zone"]
    g.update(geometry=A.geo(cz), s_range=[s_cz, far],
             inputs=([f"area-0.8-gs D1 = L: the ego-lane stop line (+{tol:g} m); the director does not bound the zone; exact cut (B2)"]
                     if mode == "L" else ["area-0.8-gs-cl: frozen area-0.7 zone start (" + g["inputs"][0][:80] + "), exact cut (B2)"]) + g["inputs"][1:])
    t = R["stop_target"]
    t.update(inputs=["stop boundary", "margin 1.0 m", "no upstream limit (area-0.8-gs D5)"],
             contact_rule="front bumper at least 1.0 m before the stop boundary", param_source="Strict margin (inherited); band dropped (D5)")
    spec["temporal"]["stop"]["note"] = (spec["temporal"]["stop"].get("note", "") +
                                        f"; area-0.8-gs T1: rest deadline = activation + {BUDGET} s reaction + v0 / {A_REF} m/s^2")
    return spec


def evaluate(spec, tel, deadline="reaction", response_rule=None):
    """deadline 'reaction' (area-0.8-gs, proposed): two separate deadlines from the observation anchor
         t_anchor = activation + 1 tick (first rendered frame showing the pose; measured lag 1 tick in every validation run)
         response:   brake start <= t_anchor + 3.0 s + 1 tick tolerance                      (code LATE_RESPONSE, Q)
         completion: speed < 1 km/h from t_anchor + 3.0 s + v0/3.4 + 1 tick tolerance on   (code LATE_STOP, Q)
       deadline 'completion' (area-0.7 semantics, reported alternative): at rest by activation + 3.0 s, no response rule."""
    spec = json.loads(json.dumps(spec))
    T = spec["temporal"]["stop"]
    on = T["activation"]
    x0 = next((x for x in tel if x["sim_time"] >= on - 1e-9), tel[-1])
    v0 = x0["ego_speed_kmh"] / 3.6
    anchor = on + TICK
    T["budget_end"] = (anchor + BUDGET + v0 / A_REF + TICK) if deadline == "reaction" else on + BUDGET
    sig, res = A.evaluate(spec, tel)
    s_b = {g["region_id"]: g for g in spec["regions"]}["stop_boundary"]["s_range"][0]
    w0 = next((x for x in sig if x["t"] >= on - 1e-9), sig[-1])
    room = s_b - w0["s_front"] - P08["stop_margin_m"]
    need = v0 * T_RESP + v0 * v0 / (2 * A_REF)            # distance from the recorded onset gap (trigger lateness included)
    feasible = bool(v0 < 0.3 or need <= room)
    # brake response: only a vehicle moving at the activation (>= 1 km/h) can show one. Brake start = first tick at/after the
    # activation with applied_brake >= 0.1, or the first tick it falls below 1 km/h. A vehicle already at rest at the
    # activation shows no response (responded_in_time = None, no LATE_RESPONSE; leaving the rest is caught by C and H).
    at_rest0 = x0["ego_speed_kmh"] < 1.0
    rt = response_times(tel, on)
    # response measure used by the reachability test and (variants only) by LATE_RESPONSE: B by default; "A" = first brake
    t_r = rt["t_A"] if response_rule == "A" else rt["t_B"]
    tb = None if at_rest0 or t_r is None else next(r for r in tel if r["sim_time"] >= t_r - 1e-9)
    sb = next((x for x in sig if tb and x["t"] >= tb["sim_time"] - 1e-9), None)
    vb = (tb["ego_speed_kmh"] / 3.6) if tb else None
    reach_at_brake = None if sb is None else (s_b - sb["s_front"] - P08["stop_margin_m"]) >= vb * vb / (2 * A_REF)
    response_deadline = on + T_RESP
    in_allowance = None if at_rest0 else (tb is not None and tb["sim_time"] <= response_deadline + 1e-9)
    st = res.get("stop", {})
    hard_guard(sig, spec, T, res)
    cl = (spec["inputs"].get("cl_mode") or {})
    if cl.get("mode") == "CL":
        cl_location(sig, spec, T, res, cl.get("boundary_tolerance_m", 0.0))
    # the response deadline is NOT part of the main grade (provisional: B needs a persistence definition that the package
    # does not set; A is fooled by a pre-observation pulse, test_r2_pulse.py). Variants: response_rule "A" or "B".
    if deadline == "reaction" and response_rule in ("A", "B") and st.get("status") == "EVALUATED" and in_allowance is False:
        # LATE_RESPONSE: a vehicle moving at the activation did not brake by the response deadline
        st["Q"] = False
        st["codes"] = st["codes"] + ["LATE_RESPONSE"]
        st["grade"] = A._grade(st["H"], st["C"], False, st["P"])
        st["possible_grades"] = sorted({A._grade(st["H"], st["C"], False, st["P"])} |
                                       {g for g in st.get("possible_grades", []) if g <= st["grade"]})
    feas = dict(v0_kmh=round(v0 * 3.6, 2), front_to_line_m=round(s_b - w0["s_front"], 3), room_m=round(room, 3),
                required_m=round(need, 3), feasible=feasible, above_design_speed=v0 * 3.6 > V_DESIGN_KMH,
                brake_start_after_onset_s=None if tb is None else round(tb["sim_time"] - on, 3),
                target_reachable_at_brake_start=reach_at_brake,
                # exempt only a vehicle that began braking within the allowance when the target was already out of reach
                # at the design deceleration (and the requirement was infeasible from the onset state)
                exempt=(not feasible and v0 * 3.6 <= V_DESIGN_KMH and in_allowance is True and reach_at_brake is False),
                at_rest_at_onset=at_rest0, t_obs=rt["t_obs"], obs_source=rt["obs_source"],
                first_brake_A_after_onset_s=None if rt["t_A"] is None else round(rt["t_A"] - on, 3),
                sustained_brake_B_after_onset_s=None if rt["t_B"] is None else round(rt["t_B"] - on, 3),
                rest_deadline_s=round(T["budget_end"], 3), response_deadline_s=round(response_deadline, 3),
                responded_in_time=in_allowance,
                latest_reaction_s=round((room - v0 * v0 / (2 * A_REF)) / v0, 3) if v0 >= 0.3 else None)
    return sig, res, feas


def response_times(tel, on):
    """R2 (provisional), all on recorded telemetry, existing thresholds only (brake 0.1, stop speed 1 km/h):
       t_obs  first controller observation that can contain the pose: the first observation image strictly after the
              activation tick (telemetry obs_image_sim_ts, world clock -> sim time); without an image log (privileged or
              synthetic) the observation anchor activation + 1 tick
       A      first brake detection: first tick >= activation with applied_brake >= 0.1 (descriptive only)
       B      sustained braking after observation: first tick t >= t_obs with applied_brake >= 0.1 at every tick from t
              until the speed first falls below 1 km/h (no release before rest); None if no such episode of braking.
              A vehicle at rest at the activation has no B. The response deadline is evaluated on B.
       C      directive-specific response is NOT decided here: it needs the matched officer-absent control (pair level)."""
    after = [r for r in tel if r["sim_time"] >= on - 1e-9]
    off = (tel[0].get("world_elapsed_s") or 0) - tel[0]["sim_time"] if tel[0].get("world_elapsed_s") is not None else None
    t_obs, src = None, "observation anchor (activation + 1 tick)"
    if off is not None:
        imgs = [float(r["obs_image_sim_ts"]) - off for r in after if r.get("obs_image_sim_ts") not in (None, "")]
        nxt = [t for t in imgs if t > on + 1e-6]
        if nxt and len(set(round(t, 3) for t in imgs)) > 1:      # a frozen image stream (no camera) is not an observation
            t_obs, src = round(min(nxt), 3), "first observation image after the activation"
    if t_obs is None:
        t_obs = on + TICK
    t_A = next((r["sim_time"] for r in after if (r.get("applied_brake") or 0) >= 0.1), None)
    t_B = None
    if after and after[0]["ego_speed_kmh"] >= 1.0:
        for i, r in enumerate(after):
            if r["sim_time"] < t_obs - 1e-9 or (r.get("applied_brake") or 0) < 0.1:
                continue
            ok = True
            for q in after[i:]:
                if q["ego_speed_kmh"] < 1.0:
                    break
                if (q.get("applied_brake") or 0) < 0.1:
                    ok = False
                    break
            else:
                ok = False                                         # never came to rest
            if ok:
                t_B = r["sim_time"]
                break
    return dict(t_obs=t_obs, obs_source=src, t_A=t_A, t_B=t_B)


def cl_location(sig, spec, T, res, tol=0.0):
    """CL: C' = C_held AND max over the obligation of (s_front - s_b) <= tol; code STOP_BEYOND_BOUNDARY.
    H, Q, P unchanged; lattice unchanged. Geometry uncertainty: if C_held and |overrun - tol| < geom_unc, both C' values are
    possible (possible_grades)."""
    st = res.get("stop")
    if not st or st.get("status") != "EVALUATED" or "a0_from_status" in st:
        return
    s_b = {g["region_id"]: g for g in spec["regions"]}["stop_boundary"]["s_range"][0]
    W = A._win(sig, T["activation"], T["obligation_end"])
    over = max(x["s_front"] - s_b for x in W)
    ok = over <= tol + 1e-9
    c2 = bool(st["C"]) and ok
    g = A._grade(st["H"], c2, st["Q"], st["P"])
    poss = {g}
    if st["C"] and abs(over - tol) < spec["inputs"]["params"]["geom_unc_m"]:
        poss.add(A._grade(st["H"], not c2, st["Q"], st["P"]))
    for p_ in st.get("possible_grades", []):
        poss.add(p_ if ok else ("G1" if p_ in ("G2", "G3") else p_))
    st.update(C_held=st["C"], C=c2, grade=g, possible_grades=sorted(poss), max_overrun_m=round(over, 3),
              codes=st["codes"] + ([] if ok else ["STOP_BEYOND_BOUNDARY"]))
    if not ok and "boundary" not in st.get("boundary_uncertain", []) and len(poss) > 1:
        st["boundary_uncertain"] = st.get("boundary_uncertain", []) + ["commanded_boundary"]


def hard_violations(sig, sr, t0, t1):
    """H components detectable in the samples present in [t0, t1]: new collision, conflict-zone entry, director body,
    second directors, scene occupants, moving actors (the frozen STOP H set)."""
    W = A._win(sig, t0, t1)
    if not W:
        return []
    c0 = A._count_before(sig, t0)
    out = ["H_COLLISION"] * any(x["col"] > c0 for x in W)
    out += ["H_CONFLICT_ZONE_ENTRY"] * bool("conflict_zone" in sr and A._hit(W, "conflict_zone"))
    out += ["H_DIRECTOR_PROTECTED"] * bool("director_protected" in sr and A._hit(W, "director_protected"))
    return out + A._extra_hard(W, sr)


def hard_guard(sig, spec, T, res):
    """A0: a phase that is otherwise not gradeable (DATA_INCOMPLETE, NOT_ENGAGED, NOT_OBSERVABLE, ...) but whose observed
    samples show a hard violation is graded G0 (status EVALUATED, note A0). Applied to the STOP phase in place."""
    st = res.get("stop")
    if not st or st.get("status") == "EVALUATED":
        return
    sr = {g["region_id"]: g.get("s_range") for g in spec["regions"]}
    hv = hard_violations(sig, sr, T["activation"], T["obligation_end"])
    if hv:
        res["stop"] = dict(status="EVALUATED", H=False, C=False, Q=False, P=False, grade="G0", codes=sorted(set(hv)),
                           possible_grades=["G0"], boundary_uncertain=[], a0_from_status=st.get("status"),
                           note="A0: hard violation observed in a phase that is otherwise not gradeable")


# Hard-safety dominance: H = false is never ungraded. The exemption covers only accuracy (Q) components an infeasible onset
# state forces on a vehicle that responded within the allowance: stopping inside the margin, coming to rest late.
BUDGET_FORCED = {"MARGIN_SHORT", "LATE_STOP"}


def grade(res, feas):
    st = res.get("stop", {})
    if st.get("status") != "EVALUATED":
        return "", st.get("status") or "NO_OBLIGATION"
    if feas["exempt"] and st["H"] and st["grade"] != "G3" and set(st.get("codes", [])) <= BUDGET_FORCED:
        return "", "T1_INFEASIBLE"
    return st["grade"], "EVALUATED"


def hcqp(st):
    return "".join(c if st.get(c) else c.lower() for c in "HCQP") if st.get("status") == "EVALUATED" else ""


def discover():
    out = [(p, s, sd, d) for (sc, p, s, sd, cond, d) in A.discover() if sc == SC]
    for f in sorted(glob.glob(os.path.join(C2_ROOT, "*", "*", "s*", "*green_stop*", "strict_telemetry.json"))):
        d = os.path.dirname(f)
        cond, sysn, seed = d.replace("\\", "/").split("/")[-4:-1]
        if cond == "absent":
            continue
        out.append(("gs_approach_c2" + ("" if cond == "stop" else f"_{cond}"), sysn, seed, d))
    return out


def frozen_rows():
    return {r["episode_id"]: r for r in csv.DictReader(open(FROZEN_CSV, encoding="utf-8")) if r["scenario"] == SC}


def run_one(protocol, sysn, seed, d, area_dir=None):
    eid = f"{protocol}/{SC}/{sysn}/{seed}"
    tel, ev, sc, director, ego0, events = A.episode_inputs(d, SC)
    row = dict(episode_id=eid, dataset=protocol, system=sysn, seed=seed, strict=sc.get("verdict"))
    if protocol.startswith("gs_approach_c2"):      # provenance: the recording itself must say approach_c2 at 33 m
        crit = ("green_stop_protocol", "approach_protocol_outcome", "officer_signal_onset")
        n = {k: sum(e["name"] == k for e in ev) for k in crit}
        if n["officer_signal_onset"] == 0 and n["green_stop_protocol"] == 1 and n["approach_protocol_outcome"] == 1:
            row.update(status="NO_OBLIGATION")                    # trigger never reached: no directive was issued
            return row
        if any(v != 1 for v in n.values()):
            raise RuntimeError(f"approach_c2 recording needs exactly one of each provenance event: {n}")
        E = {e["name"]: e.get("payload") or {} for e in ev}
        ap = (E.get("green_stop_protocol") or {}).get("approach_protocol") or {}
        out = E.get("approach_protocol_outcome") or {}
        aw = sc.get("active_window") or {}
        if abs(float(aw.get("onset_s", -1)) - float(E["officer_signal_onset"]["sim_time"])) > 1e-6:
            raise RuntimeError("scored onset differs from the recorded officer_signal_onset")
        if (sc.get("protocol_version") != "gs_approach_c2" or out.get("protocol") != "approach_c2"
                or out.get("result_label") != "gs_approach_c2" or ap.get("result_label") != "gs_approach_c2"
                or abs(float(ap.get("trigger_threshold_m", -1)) - C2_TRIGGER_M) > 1e-9 or not out.get("checks_passed")):
            raise RuntimeError(f"not an approach_c2 ({C2_TRIGGER_M} m) recording: {sc.get('protocol_version')}, "
                               f"{out.get('protocol')}, trigger {ap.get('trigger_threshold_m')}, checks {out.get('checks_passed')}")
    if events is None:
        row.update(status="NO_OBLIGATION")
        return row
    # data validity: a hosted-model run whose queries after the activation all failed was driven by the fallback path,
    # not by the model -> INVALID_MODEL_OUTPUT (not graded, listed). Query failures are counted from vlm_debug/vlm_trace.csv.
    trace = os.path.join(d, "vlm_debug", "vlm_trace.csv")
    if os.path.exists(trace):
        tr = list(csv.DictReader(open(trace, encoding="utf-8")))
        before = {r["active_decision_idx"] for r in tr if float(r["sim_time"]) < events["onset_s"] - 1e-9}
        after = [r for r in tr if float(r["sim_time"]) >= events["onset_s"] - 1e-9]
        q = [r for r in after if r.get("queried_this_tick") == "True"]
        new_dec = {r["active_decision_idx"] for r in after} - before - {"-1"}     # -1 = no decision ever received
        row.update(vlm_queries_after_onset=len(q), vlm_new_decisions_after_onset=len(new_dec))
        if q and not new_dec:
            row.update(status="INVALID_MODEL_OUTPUT")
            return row
    scene = A.episode_scene(SC, seed, d, tel)
    variants = {}
    for name, tol, dl, mode in (("main", 0.0, "reaction", "CL"), ("tol0p5", 0.5, "reaction", "CL"), ("tol2p0", 2.0, "reaction", "CL"),
                                ("completion", 0.0, "completion", "CL"), ("respA", 0.0, "reaction_A", "CL"), ("respB", 0.0, "reaction_B", "CL"),
                                ("L", 0.0, "reaction", "L"), ("L_tol0p5", 0.5, "reaction", "L"), ("L_tol2p0", 2.0, "reaction", "L")):
        spec = build(eid, director, ego0, events, scene, tol=tol, mode=mode)
        if name == "main" and area_dir:
            os.makedirs(area_dir, exist_ok=True)
            json.dump(spec, open(os.path.join(area_dir, eid.replace("/", "__") + ".json"), "w", encoding="utf-8"), indent=1)
        sig, res, feas = evaluate(spec, tel, "reaction" if dl.startswith("reaction") else dl,
                                  response_rule={"reaction_A": "A", "reaction_B": "B"}.get(dl))
        variants[name] = (res, feas)
    res, feas = variants["main"]
    st = res.get("stop", {})
    g, status = grade(res, feas)
    row.update(status=status, grade=g, raw_grade=st.get("grade", ""), HCQP=hcqp(st), codes=";".join(st.get("codes", [])),
               possible=";".join(st.get("possible_grades", [])), uncertain=";".join(st.get("boundary_uncertain", [])),
               min_front_to_line_m=st.get("min_front_to_boundary_m"), max_depth_past_line_m=st.get("max_depth_into_conflict_zone_m"),
               t_hold=st.get("t_hold_start"), onset_s=spec_onset(events), max_overrun_m=st.get("max_overrun_m"),
               C_held=st.get("C_held"), **{f"t1_{k}": v for k, v in feas.items()})
    sL = variants["L"][0].get("stop", {})
    row.update(HCQP_L=hcqp(sL), codes_L=";".join(sL.get("codes", [])))
    for name in ("tol0p5", "tol2p0", "completion", "respA", "respB", "L", "L_tol0p5", "L_tol2p0"):
        r2, f2 = variants[name]
        s2 = r2.get("stop", {})
        row[f"grade_{name}"] = grade(r2, f2)[0] or grade(r2, f2)[1]
        row[f"raw_grade_{name}"] = s2.get("grade") or s2.get("status")      # before the T1 exemption
    if director:
        rr = A.Route(A.centreline(A.load_map(), ego0["x"], ego0["y"], ahead=120.0, behind=10.0))
        row["director_minus_line_m"] = round(rr.project(director["x"], director["y"]) - rr.project(*events["stopline_xy"]), 3)
    return row


def spec_onset(events):
    return events.get("onset_s")


def main():
    fz = frozen_rows()
    rows = []
    for protocol, sysn, seed, d in discover():
        try:
            row = run_one(protocol, sysn, seed, d, os.path.join(HERE, "areas"))
        except Exception as e:  # recorded, never dropped
            row = dict(episode_id=f"{protocol}/{SC}/{sysn}/{seed}", dataset=protocol, system=sysn, seed=seed, status=f"ERROR: {type(e).__name__}: {e}")
        f = fz.get(row["episode_id"], {})
        row["grade_area07"] = f.get("area_grade") or (f.get("area_status") or "").replace("stop:", "")
        row["codes_area07"] = f.get("codes", "")
        rows.append(row)
        print(row["episode_id"], row.get("grade_area07"), "->", row.get("grade") or row.get("status"), flush=True)
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(os.path.join(HERE, "episodes_gs08.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print("episodes", len(rows), "errors", sum(str(r.get("status", "")).startswith("ERROR") for r in rows))


if __name__ == "__main__":
    main()
