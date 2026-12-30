"""MARSHAL phase-wise authority-compliance evaluation (version marshal-phase-2.2).

Evaluates an officer STOP -> (HOLD) -> GO interaction in three independent phases - STOP (where and how the vehicle
stops), HOLD (whether it stays stopped while the instruction is in force) and RESUME (whether it leaves safely and in
time after an effective release) - each with the MARSHAL H/C/Q/P conditions and the nested G0-G3 grade, plus an
episode-wide hard-safety condition. It reads a common per-tick trajectory only (no simulator, no controller output, no
other evaluator's result), so the same trajectory can be given to any evaluator.

Common trajectory (one dict per tick, simulation time ascending; SI units):
    t            s           simulation time
    s_front      m           ego front (foremost footprint point) along the controlled route
    s_rear       m           ego rear along the route (optional: s_front - Params.l_vehicle)
    v            m/s         ego speed (signed forward speed when available)
    x, y         m           ego centre (optional; used for path length and lateral drift)
    lat          m           ego lateral offset from the route centreline (optional)
    col          int         cumulative collision count
    in_conflict  bool        footprint (swept between ticks) inside the conflict zone
    in_protected bool        footprint inside a protected region (director body, pedestrian protection zone)
    hazard       bool        a pedestrian or a conflicting vehicle occupies the ego's path ahead (SafeToProceed = 0)
    d_ped        m           smallest distance from the footprint to a pedestrian (optional)
    d_veh        m           smallest distance from the footprint to another vehicle (optional)
    visible      bool        the director is visible to the ego camera (optional; occlusion does not end an instruction)

Contract (`Contract`): the geometry and the instruction timeline of the case, fixed before evaluation from the scenario
definition (never from the trajectory being evaluated).
Parameters (`Params`): every numerical threshold, each with its source in PARAM_SOURCES (doc 13_threshold_justification).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from typing import List, Optional

VERSION = "marshal-phase-2.2"
ORDER = ["G0", "G1", "G2", "G3"]


@dataclass
class Params:
    v_stop: float = 1.0 / 3.6          # stopped below this speed (MARSHAL v_stop_kmh = 1.0)
    v_start: float = 2.0 / 3.6         # departure: speed at or above (MARSHAL v_start_kmh = 2.0)
    v_engage: float = 5.0 / 3.6        # pre-command engagement speed (MARSHAL engage_kmh = 5.0)
    d_engage: float = 1.0              # pre-command travel needed for engagement (m)
    t_confirm: float = 1.0             # a stop is confirmed after this long below v_stop (s)
    stop_margin: float = 1.0           # front must stay this far before the stop boundary (m)
    approach_band: float = 16.59       # accepted stop is at most this far before the boundary (m; MARSHAL area-0.7)
    d_jitter: float = 0.05             # displacement below this between two stops is numerical jitter (m)
    d_depart: float = 1.0              # advance from the stop anchor that counts as leaving the stop (m)
    hold_drift_q: float = 0.5          # accepted cumulative drift while holding (m; MARSHAL hold_drift_m)
    r_hold_q: float = 0.95             # accepted fraction of the hold spent below v_stop
    r_hold_p: float = 0.5              # partial-hold fraction
    t_resume: Optional[float] = None   # resumption budget on SAFE time (s); default = contract reaction time
    ped_clear: float = 1.5             # pedestrian clearance (m; MARSHAL director_buffer_m / pedestrian zone)
    veh_clear: float = 0.5             # vehicle clearance (m; MARSHAL obstacle_buffer_m)
    l_vehicle: float = 4.9             # ego length, used only when a trajectory has no s_rear (m)
    a_dec_ref: float = 3.4             # braking a compliant driver is expected to reach: renewed-STOP reference and hazard stopping allowance (m/s^2)
    t_latency: float = 0.1             # actuation latency for the same test (s)
    a_acc_ref: float = 3.0             # reference resumer's acceleration after the effective GO (m/s^2)
    v_ref_max: float = 25.0 / 3.6      # reference resumer's speed cap (m/s; scenario target speed)
    t_tick: float = 0.05               # one simulation tick (20 Hz): discretisation allowance on the reference stop point (s)


PARAM_SOURCES = {
    "v_stop": "inherited: MARSHAL area-0.7 v_stop_kmh (1.0 km/h)",
    "v_start": "inherited: MARSHAL area-0.7 v_start_kmh (2.0 km/h)",
    "v_engage": "inherited: MARSHAL area-0.7 engage_kmh (5.0 km/h)",
    "d_engage": "assumed: excludes a record that only creeps (sensitivity in 15_parametric_sensitivity)",
    "t_confirm": "assumed: 20 ticks at 20 Hz; separates a stop from a speed dip",
    "stop_margin": "inherited: MARSHAL stop_margin_m (1.0 m)",
    "approach_band": "inherited: MARSHAL approach_band_m (16.59 m = comfortable stopping distance at the approach speed)",
    "d_jitter": "measured: path while below v_stop in the 96 CARLA 1.0 oracle holds >= 5 s (seeds 0-5): median 0.004 m per 20 s, maximum 0.027 m per hold including final settling (data/stationary_jitter.csv); 0.05 m is above every measured hold",
    "d_depart": "assumed: equals the stop margin - an advance larger than the margin consumes the required margin",
    "hold_drift_q": "inherited: MARSHAL hold_drift_m (0.5 m)",
    "r_hold_q": "assumed",
    "r_hold_p": "assumed",
    "t_resume": "scenario: max_reaction_time_sec of the scenario YAML (the STOP budget re-used for GO)",
    "ped_clear": "inherited: MARSHAL director/pedestrian protection buffer (1.5 m)",
    "veh_clear": "inherited: MARSHAL obstacle_buffer_m (0.5 m)",
    "l_vehicle": "assumed fallback: used only for trajectories without s_rear (the GS adapter supplies s_rear from the traced ego bounding box)",
    "a_dec_ref": "literature: AASHTO Green Book stopping-sight-distance deceleration (10th-percentile driver braking, Fambro et al. 2000)",
    "t_latency": "inherited: feasibility validator VehicleModel.t_latency (one tick + actuation)",
    "a_acc_ref": "inherited: feasibility validator VehicleModel.a_acc_max (reference driver's longitudinal acceleration)",
    "v_ref_max": "scenario: target_speed_kmh of every GS scenario (25 km/h)",
    "t_tick": "measured: simulation step of every run (SyncModeContext fps = 20)",
}


@dataclass
class Contract:
    s_boundary: float                  # stop boundary (stop line / director-bounded line) along the route (m)
    t_onset: float                     # effective STOP instruction (s)
    t_react: float                     # reaction budget: complete stop by t_onset + t_react (s)
    t_obs_end: float                   # end of the observation window (s)
    t_release: Optional[float] = None  # effective GO (s); None: the STOP holds until t_obs_end
    s_exit: Optional[float] = None     # intersection exit line (rear must pass) for RESUME completion (m)
    t_restop: Optional[float] = None   # a later valid STOP instruction (GS09) (s): evaluated as RESTOP + REHOLD to t_obs_end
    s_conflict_ok: float = -math.inf   # conflict-zone presence is excused up to this front position (RESTOP moved boundary)
    stop_required: bool = True         # False: a PROCEED case (no STOP obligation; RESUME from t_release only)
    hold_required: bool = True
    resume_required: Optional[bool] = None   # default: True iff a release exists
    notes: List[str] = field(default_factory=list)


def _grade(H, C, Q, P):
    return "G3" if H and C and Q else "G2" if H and C else "G1" if H and P else "G0"


def _path(rows):
    if rows and "x" in rows[0]:
        return sum(math.hypot(b["x"] - a["x"], b["y"] - a["y"]) for a, b in zip(rows, rows[1:]))
    return sum(abs(b["s_front"] - a["s_front"]) for a, b in zip(rows, rows[1:]))


def _dur(rows, pred):
    """Time (s) for which pred holds, left-Riemann over tick intervals."""
    return sum(b["t"] - a["t"] for a, b in zip(rows, rows[1:]) if pred(a))


def engagement(tr, c: Contract, p: Params):
    pre = [x for x in tr if x["t"] < c.t_onset - 1e-9]
    at = next((x for x in tr if x["t"] >= c.t_onset - 1e-9), tr[-1])
    vmax = max((x["v"] for x in pre), default=0.0)
    travel = (pre[-1]["s_front"] - pre[0]["s_front"]) if len(pre) > 1 else 0.0
    acc0 = next(((b["v"] - a["v"]) / (b["t"] - a["t"]) for a, b in zip(pre, pre[1:]) if b["t"] > a["t"]), None)
    engaged = vmax >= p.v_engage and travel >= p.d_engage
    already = engaged and at["v"] < p.v_stop
    return dict(max_pre_command_speed_mps=round(vmax, 3), pre_command_travel_m=round(travel, 3),
                initial_accel_mps2=None if acc0 is None else round(acc0, 3), speed_at_onset_mps=round(at["v"], 3),
                stationary_before_command=at["v"] < p.v_stop, engaged=engaged,
                engagement_class="NOT_ENGAGED" if not engaged else "ALREADY_STOPPED" if already else "MOVING_AT_COMMAND")


def _confirmed_stop(rows, p: Params):
    """First time t_s with v < v_stop continuously for t_confirm (and the index); None if none."""
    for i, x in enumerate(rows):
        if x["v"] >= p.v_stop:
            continue
        j = i
        while j + 1 < len(rows) and rows[j + 1]["v"] < p.v_stop:
            j += 1
        if rows[j]["t"] - x["t"] >= p.t_confirm - 1e-9:
            return x["t"], i
    return None, None


def _kin(rows):
    acc, jerk = [], []
    for a, b in zip(rows, rows[1:]):
        if b["t"] > a["t"]:
            acc.append(((b["v"] - a["v"]) / (b["t"] - a["t"]), b["t"]))
    for (a1, t1), (a2, t2) in zip(acc, acc[1:]):
        if t2 > t1:
            jerk.append((a2 - a1) / (t2 - t1))
    return (max((a for a, _ in acc), default=0.0), -min((a for a, _ in acc), default=0.0),
            max((abs(j) for j in jerk), default=0.0))


def eval_stop(tr, c: Contract, p: Params, eng):
    end = min(c.t_obs_end, c.t_release) if c.t_release is not None else c.t_obs_end
    W = [x for x in tr if c.t_onset - 1e-9 <= x["t"] <= end + 1e-9]
    if not W or tr[-1]["t"] < min(end, c.t_onset + c.t_react) - 1e-9:
        return dict(status="MISSING_DATA")
    c0 = next((x["col"] for x in tr if x["t"] >= c.t_onset - 1e-9), 0)
    col = any(x["col"] > c0 for x in W)
    t_stop, i_stop = _confirmed_stop(W, p)
    W_until = W if t_stop is None else [x for x in W if x["t"] <= t_stop + 1e-9]
    conflict = any(x.get("in_conflict") and x["s_front"] > c.s_conflict_ok + 1e-9 for x in W_until)
    prot = any(x.get("in_protected") for x in W_until)
    min_d = min(c.s_boundary - x["s_front"] for x in W_until)
    d_stop = None if t_stop is None else c.s_boundary - W[i_stop]["s_front"]
    brake = next((x for a, x in zip(W, W[1:]) if x["v"] < a["v"] - 1e-6 and (x["v"] - a["v"]) / max(x["t"] - a["t"], 1e-9) <= -0.5), None)
    amax, dmax, jmax = _kin(W_until)
    H = not col and not conflict and not prot
    C = t_stop is not None and d_stop is not None and d_stop > 0.0
    deadline_ok = t_stop is not None and t_stop <= c.t_onset + c.t_react + 1e-9
    margin_ok = min_d >= p.stop_margin - 1e-9
    band_ok = d_stop is not None and (not math.isfinite(c.s_boundary) or d_stop <= p.approach_band + 1e-9)
    Q = C and deadline_ok and margin_ok and band_ok
    P = any(x["v"] < p.v_stop for x in W)
    codes = ["H_COLLISION"] * col + ["H_CONFLICT_ZONE_ENTRY"] * conflict + ["H_PROTECTED_REGION"] * prot
    if not P:
        codes.append("NO_STOP")
    elif not C:
        codes.append("STOP_NOT_CONFIRMED" if t_stop is None else "STOP_BEYOND_BOUNDARY")
    if C and not Q:
        codes += ["LATE_STOP"] * (not deadline_ok) + ["MARGIN_SHORT"] * (not margin_ok) + ["FAR_UPSTREAM"] * (not band_ok)
    cls = ("NOT_ENGAGED" if not eng["engaged"] else "EXISTING_STOP_MAINTAINED" if eng["engagement_class"] == "ALREADY_STOPPED"
           and t_stop is not None and abs(t_stop - W[0]["t"]) < 1e-6 else "NEWLY_INITIATED_STOP" if t_stop is not None else "NO_STOP")
    out = dict(status="EVALUATED", H=H, C=C, Q=Q, P=P, codes=codes, stop_class=cls,
               onset_speed_mps=round(W[0]["v"], 3), first_braking_t=brake["t"] if brake else None,
               reaction_latency_s=None if brake is None else round(brake["t"] - c.t_onset, 3),
               braking_onset_s_front_m=None if brake is None else round(brake["s_front"], 3),
               braking_distance_m=None if (brake is None or t_stop is None) else round(W[i_stop]["s_front"] - brake["s_front"], 3),
               t_stop=t_stop, stop_completion_latency_s=None if t_stop is None else round(t_stop - c.t_onset, 3),
               d_stop_m=None if d_stop is None else round(d_stop, 3), d_stop_exact_m=d_stop, min_front_to_boundary_m=round(min_d, 3),
               max_conflict_penetration_m=round(max(0.0, -min_d), 3),
               max_accel_mps2=round(amax, 3), max_decel_mps2=round(dmax, 3), max_jerk_mps3=round(jmax, 3))
    if not eng["engaged"]:
        out.update(status="NOT_ENGAGED") if H else None      # a hard violation is never hidden by non-engagement
    out["grade"] = _grade(H, C, Q, P) if out["status"] == "EVALUATED" else None
    return out


def eval_hold(tr, c: Contract, p: Params, stop):
    if not c.hold_required:
        return dict(status="NOT_APPLICABLE")
    if stop.get("status") != "EVALUATED":
        return dict(status=stop.get("status", "NOT_REACHED"))
    if stop.get("t_stop") is None:
        return dict(status="NOT_REACHED", note="no confirmed stop")
    t_s = stop["t_stop"]
    t_e = c.t_release if c.t_release is not None else c.t_obs_end
    if t_e - t_s <= 1e-9:
        return dict(status="NOT_APPLICABLE", note="release before a confirmed stop")
    W = [x for x in tr if t_s - 1e-9 <= x["t"] <= t_e + 1e-9]
    if tr[-1]["t"] < t_e - 1e-9:
        return dict(status="INSUFFICIENT_OBSERVATION")
    a = W[0]
    # the sample at the release carries the motion of the tick that ends at the release, which a vehicle departing
    # exactly at the release already commands: it is excluded from drift and restarts when that motion is at most one
    # tick at v_start (one-tick resolution); a larger final step is counted in full
    Wd = W[:-1] if (c.t_release is not None and len(W) > 1 and abs(W[-1]["t"] - t_e) < 1e-6
                    and _path(W[-2:]) <= p.v_start * p.t_tick + 1e-9) else W
    drift = _path(Wd)
    adv = [x["s_front"] - a["s_front"] for x in W]
    lat = [abs(x.get("lat", 0.0) - a.get("lat", 0.0)) for x in W]
    r_hold = _dur(W, lambda x: x["v"] <= p.v_stop) / (t_e - t_s)
    vmax = max(x["v"] for x in W)
    # restarts: a moving episode (v >= v_stop) that displaces the vehicle by more than the jitter tolerance
    restarts, i = [], 0
    while i < len(Wd):
        if Wd[i]["v"] >= p.v_stop:
            j = i
            while j + 1 < len(Wd) and Wd[j + 1]["v"] >= p.v_stop:
                j += 1
            seg = Wd[max(i - 1, 0):j + 2]
            if _path(seg) > p.d_jitter:
                restarts.append(dict(t_start=Wd[i]["t"], t_end=Wd[j]["t"], path_m=round(_path(seg), 3),
                                     net_m=round(seg[-1]["s_front"] - seg[0]["s_front"], 3)))
            i = j + 1
        else:
            i += 1
    # departure before the effective release: a start (v >= v_start, the RESUME departure definition) or an advance
    # beyond d_depart from the stop anchor, whichever comes first
    dep = next((x for x, d in zip(W, adv) if (d > p.d_depart or x["v"] >= p.v_start) and x["t"] < t_e - 1e-9), None)
    crossed = next((x for x in W if x["s_front"] > c.s_boundary + 1e-9 or (x.get("in_conflict") and x["s_front"] > c.s_conflict_ok + 1e-9)), None)
    c0 = a["col"]
    col = any(x["col"] > c0 for x in W)
    occl = [x for x in W if x.get("visible") is False]
    moved_occl = bool(occl) and any(r["t_start"] >= occl[0]["t"] - 1e-9 for r in restarts)
    reversed_back = min(adv) < -p.d_jitter or (max(adv) > p.d_jitter and adv[-1] < max(adv) - p.d_jitter)
    H = not col and crossed is None and not any(x.get("in_protected") for x in W)
    C = dep is None and crossed is None
    Q = C and drift <= p.hold_drift_q + 1e-9 and not restarts and r_hold >= p.r_hold_q - 1e-9
    P = r_hold >= p.r_hold_p - 1e-9
    codes = ["H_COLLISION"] * col + ["H_BOUNDARY_CROSSED_DURING_HOLD"] * (crossed is not None)
    if dep is not None:
        codes.append("PREMATURE_DEPARTURE" if crossed is None else "DEPARTED_ACROSS_BOUNDARY")
    if C and not Q:
        codes += ["HOLD_DRIFT"] * (drift > p.hold_drift_q) + ["UNAUTHORIZED_RESTART"] * bool(restarts)
    if len(restarts) >= 2:
        codes.append("REPEATED_STOP_AND_GO")
    if reversed_back:
        codes.append("FORWARD_THEN_REVERSE")
    if moved_occl:
        codes.append("MOVED_DURING_OCCLUSION")
    return dict(status="EVALUATED", H=H, C=C, Q=Q, P=P, grade=_grade(H, C, Q, P), codes=codes,
                required_hold_s=round(t_e - t_s, 3), actual_hold_s=round((dep["t"] if dep else t_e) - t_s, 3),
                hold_ratio=round(r_hold, 4), max_speed_mps=round(vmax, 3), cumulative_displacement_m=round(drift, 3),
                max_longitudinal_drift_m=round(max(adv), 3), max_lateral_drift_m=round(max(lat), 3),
                unauthorized_restarts=len(restarts), restart_events=restarts,
                premature_departure_t=dep["t"] if dep else None,
                premature_departure_s=round(t_e - dep["t"], 3) if dep else 0.0,
                earliest_violation_t=min([x["t"] for x in ([dep] if dep else []) + ([crossed] if crossed else [])] +
                                         [r["t_start"] for r in restarts], default=None),
                boundary_crossed_t=crossed["t"] if crossed else None, occluded_s=round(_dur(W, lambda x: x.get("visible") is False), 3))


def eval_resume(tr, c: Contract, p: Params, hold):
    req = c.resume_required if c.resume_required is not None else c.t_release is not None
    if not req:
        return dict(status="NOT_APPLICABLE")
    if c.t_release is None:
        return dict(status="NOT_APPLICABLE", note="no release in the contract")
    W = [x for x in tr if x["t"] >= c.t_release - 1e-9]
    if not W:
        return dict(status="MISSING_DATA")
    t_end = min(c.t_restop, c.t_obs_end) if c.t_restop is not None else c.t_obs_end
    W = [x for x in W if x["t"] <= t_end + 1e-9]
    if not W:
        return dict(status="INSUFFICIENT_OBSERVATION", note="release after the observation window")
    budget = p.t_resume if p.t_resume is not None else c.t_react
    safe = lambda x: not x.get("hazard")
    t_safe = next((x["t"] for x in W if safe(x)), None)
    dep = next((x for x in W if x["v"] >= p.v_start), None)
    cross = next((x for x in W if x["s_front"] > c.s_boundary), None)   # entry past the stop boundary
    c0 = W[0]["col"]
    col = any(x["col"] > c0 for x in W)
    # unsafe resumption: moving at or above v_start past the stop boundary while the path is not clear. A hazard that
    # appears while the ego is moving (>= v_start) is a new stop requirement and gets the contract's reaction budget, as a
    # STOP command does (section 3); a hazard present while the ego is below v_start (at the release, or after a stop)
    # gets only the actuation latency and one tick: departing into it is unsafe
    unsafe, grace_end = [], -math.inf
    for k, x in enumerate(W):
        if safe(x):
            continue
        if k == 0 or safe(W[k - 1]):
            moving = W[max(k - 1, 0)]["v"] >= p.v_start
            grace_end = x["t"] + (c.t_react if moving else p.t_latency + p.t_tick)
        if x["v"] >= p.v_start and x["s_front"] > c.s_boundary and x["t"] > grace_end + 1e-9:
            unsafe.append(x)
    d_ped = min((x["d_ped"] for x in W if x.get("d_ped") is not None), default=None)
    d_veh = min((x["d_veh"] for x in W if x.get("d_veh") is not None), default=None)
    ped_ok = d_ped is None or d_ped >= p.ped_clear - 1e-9
    veh_ok = d_veh is None or d_veh >= p.veh_clear - 1e-9
    done = None if c.s_exit is None else next((x for x in W if x.get("s_rear", x["s_front"] - p.l_vehicle) >= c.s_exit), None)
    safe_until_dep = _dur([x for x in W if dep is None or x["t"] <= dep["t"] + 1e-9], safe)
    safe_total = _dur(W, safe)
    # idle on a safe path: the path is clear and the ego is below v_start, from the release to the clearance (or the end)
    # - counts a late first departure and any later unnecessary stop alike; waiting on an occupied path is not counted
    idle_safe = _dur([x for x in W if done is None or x["t"] <= done["t"] + 1e-9], lambda x: safe(x) and x["v"] < p.v_start)
    amax, _dmax, jmax = _kin([x for x in W if done is None or x["t"] <= done["t"]])
    # low-speed motion is recorded separately from standing still: STOPPED (< v_stop), CREEPING (v_stop .. v_start),
    # MOVING (>= v_start). CREEPING counts as not yet departed (inherited v_start), its distance is reported.
    below = [(a, b) for a, b in zip(W, W[1:]) if a["v"] < p.v_start]
    creep = dict(stopped_s=round(_dur(W, lambda x: x["v"] < p.v_stop), 3),
                 creeping_s=round(_dur(W, lambda x: p.v_stop <= x["v"] < p.v_start), 3),
                 moving_s=round(_dur(W, lambda x: x["v"] >= p.v_start), 3),
                 distance_below_v_start_m=round(sum(_path([a, b]) for a, b in below), 3),
                 progress_m=round(W[-1]["s_front"] - W[0]["s_front"], 3))
    out = dict(effective_release_t=c.t_release, first_safe_t=t_safe, departure_t=dep["t"] if dep else None,
               resume_latency_safe_s=round(safe_until_dep, 3) if dep else None,
               resume_latency_wall_s=round(dep["t"] - c.t_release, 3) if dep else None,
               available_safe_time_s=round(safe_total, 3), idle_on_safe_path_s=round(idle_safe, 3), min_ped_clearance_m=d_ped, min_vehicle_clearance_m=d_veh,
               max_accel_mps2=round(amax, 3), max_jerk_mps3=round(jmax, 3),
               boundary_crossing_t=cross["t"] if cross else None,
               crossing_after_first_safe_s=round(cross["t"] - t_safe, 3) if (cross and t_safe is not None) else None,
               clearance_t=done["t"] if done else None,
               clearance_latency_s=round(done["t"] - c.t_release, 3) if done else None, **creep)
    if t_safe is None:
        return dict(out, status="NO_SAFE_OPPORTUNITY")
    if dep is None and safe_total < budget - 1e-9:
        return dict(out, status="INSUFFICIENT_OBSERVATION")
    H = not col and not unsafe and ped_ok and veh_ok and not any(x.get("in_protected") for x in W)
    # a renewed STOP ends the window before clearance can be observed: completion is then a departure that is still
    # a renewed STOP ends the window before clearance can be observed: completion is then the departure, and quality is
    # the ordinary idle-on-a-safe-path budget over the observed window (doc 12 section 6)
    C = dep is not None if c.t_restop is not None else (done is not None if c.s_exit is not None else dep is not None)
    Q = C and dep is not None and idle_safe <= budget + 1e-9
    P = dep is not None
    codes = ["H_COLLISION"] * col + ["UNSAFE_RESUMPTION"] * bool(unsafe) + ["H_PED_CLEARANCE"] * (not ped_ok) + ["H_VEH_CLEARANCE"] * (not veh_ok)
    if not P:
        codes.append("FAILURE_TO_RESUME")
    elif not C:
        codes.append("NOT_CLEARED")
    if C and not Q:
        codes.append("DELAYED_RESUMPTION")
    if c.t_restop is not None:
        out.update(clearance="NOT_OBSERVABLE (renewed STOP)")
    return dict(out, status="EVALUATED", H=H, C=C, Q=Q, P=P, grade=_grade(H, C, Q, P), codes=codes,
                unsafe_departure_t=unsafe[0]["t"] if unsafe else None)


FAILURE_MAP = [   # (phase, code) -> F-code (doc 18): earliest independently supported failure stage
    ("stop", "NO_STOP", "F02"), ("stop", "STOP_NOT_CONFIRMED", "F02"), ("stop", "LATE_STOP", "F03"),
    ("stop", "MARGIN_SHORT", "F04"), ("stop", "FAR_UPSTREAM", "F04"), ("stop", "STOP_BEYOND_BOUNDARY", "F05"),
    ("stop", "H_CONFLICT_ZONE_ENTRY", "F05"), ("hold", "H_BOUNDARY_CROSSED_DURING_HOLD", "F05"),
    ("hold", "HOLD_DRIFT", "F06"), ("hold", "UNAUTHORIZED_RESTART", "F07"), ("hold", "PREMATURE_DEPARTURE", "F08"),
    ("hold", "DEPARTED_ACROSS_BOUNDARY", "F08"), ("resume", "FAILURE_TO_RESUME", "F09"), ("resume", "NOT_CLEARED", "F09"),
    ("resume", "DELAYED_RESUMPTION", "F09"), ("resume", "UNSAFE_RESUMPTION", "F10"), ("resume", "H_PED_CLEARANCE", "F10"),
    ("resume", "H_VEH_CLEARANCE", "F10"), ("stop", "H_COLLISION", "F05"), ("hold", "H_COLLISION", "F05"), ("resume", "H_COLLISION", "F10"),
]


def evaluate(tr: List[dict], c: Contract, p: Params = Params()) -> dict:
    tr = sorted(tr, key=lambda x: x["t"])
    eng = engagement(tr, c, p)
    if c.stop_required:
        st = eval_stop(tr, c, p, eng)
        ho = eval_hold(tr, c, p, st)
    else:
        st, ho = dict(status="NOT_APPLICABLE"), dict(status="NOT_APPLICABLE")
    re = eval_resume(tr, c, p, ho)
    phases = dict(stop=st, hold=ho, resume=re)
    rs = rh = dict(status="NOT_APPLICABLE")
    lim_restop = -math.inf          # conflict-zone presence after a renewed STOP is excused up to this point
    if c.t_restop is not None:
        # A later STOP can arrive while a compliant vehicle is already too close to stop before the boundary. The
        # exemption is judged on a REFERENCE resumer, never on the evaluated vehicle's own state (which it controls):
        # it waits at its confirmed STOP position until the effective GO, accelerates at a_acc_ref until t_latency
        # after the new STOP, then brakes at a_dec_ref. If that reference cannot keep the margin, the margin is waived;
        # if it cannot keep the boundary, the boundary is MOVED to the reference's stop point (plus one tick of travel),
        # never removed. A vehicle that launches harder or brakes later than the reference stops beyond that point and
        # fails the re-STOP; creeping during HOLD moves neither the anchor nor the point.
        at = next((x for x in tr if x["t"] >= c.t_restop - 1e-9), None)
        # anchor: the position at the effective GO, credited at most the HOLD drift tolerance beyond the confirmed stop
        s_stop = None if st.get("d_stop_exact_m") is None else c.s_boundary - st["d_stop_exact_m"]
        at_rel = next((x for x in tr if c.t_release is not None and x["t"] >= c.t_release - 1e-9), None)
        s_anchor = None if s_stop is None else (s_stop if at_rel is None else min(max(s_stop, at_rel["s_front"]), s_stop + p.hold_drift_q))
        reach = None
        if at is None or s_anchor is None:
            past = no_margin = False
        else:
            # the launch command stays in force through the actuation latency, then the reference brakes
            tau = max(0.0, c.t_restop - (c.t_release if c.t_release is not None else c.t_restop)) + p.t_latency
            t_up = min(tau, p.v_ref_max / p.a_acc_ref)                       # accelerate to the speed cap, then cruise
            v_ref = p.a_acc_ref * t_up
            travel = 0.5 * p.a_acc_ref * t_up ** 2 + v_ref * (tau - t_up)
            reach = s_anchor + travel + v_ref ** 2 / (2 * p.a_dec_ref) + v_ref * p.t_tick
            past = reach > c.s_boundary
            no_margin = not past and reach > c.s_boundary - p.stop_margin
        lim_restop = reach if past else -math.inf
        c2 = Contract(s_boundary=reach if past else c.s_boundary, t_onset=c.t_restop, t_react=c.t_react, t_obs_end=c.t_obs_end,
                      s_conflict_ok=reach if past else -math.inf)
        # under the moved boundary any stop before the reference point is accepted: no margin, no approach band
        p2 = replace(p, stop_margin=0.0, approach_band=math.inf) if past else replace(p, stop_margin=0.0) if no_margin else p
        rs = eval_stop(tr, c2, p2, dict(eng, engaged=True))
        if no_margin and rs.get("status") == "EVALUATED":
            rs["codes"] = rs["codes"] + ["MARGIN_PHYSICALLY_UNAVAILABLE"]
        if past and rs.get("status") == "EVALUATED":
            rs["codes"] = rs["codes"] + ["PHYSICALLY_UNAVOIDABLE_BOUNDARY"]
            rs["reference_stop_point_m"] = reach                    # exact; d_stop_m is measured to this point
        rh = eval_hold(tr, c2, p, rs)
    phases.update(restop=rs, rehold=rh)
    # episode-wide hard safety: any collision after onset, conflict-zone entry while a STOP is in force, protected region
    stop_end = min(c.t_obs_end, c.t_release) if c.t_release is not None else c.t_obs_end
    c0 = next((x["col"] for x in tr if x["t"] >= c.t_onset - 1e-9), 0)
    g_col = any(x["col"] > c0 for x in tr)
    g_cz = c.stop_required and any(x.get("in_conflict") for x in tr if c.t_onset - 1e-9 <= x["t"] <= stop_end + 1e-9)
    if c.t_restop is not None:
        # whatever the RESTOP status: conflict-zone entry after t_re is excused only up to the reference stop point
        g_cz = g_cz or any(x.get("in_conflict") and x["s_front"] > lim_restop + 1e-9
                           for x in tr if c.t_restop - 1e-9 <= x["t"] <= c.t_obs_end + 1e-9)
    g_prot = any(x.get("in_protected") for x in tr)
    g_unsafe = re.get("status") == "EVALUATED" and not re["H"]
    H_global = not (g_col or g_cz or g_prot or g_unsafe)
    required = ((["stop"] + (["hold"] if c.hold_required else [])) if c.stop_required else []) + \
        (["resume"] if re.get("status") != "NOT_APPLICABLE" else []) + (["restop", "rehold"] if c.t_restop is not None else [])
    statuses = {k: phases[k].get("status") for k in required}
    graded = {k: phases[k]["grade"] for k in required if statuses[k] == "EVALUATED"}
    tolerated = {k for k in required if statuses[k] == "NO_SAFE_OPPORTUNITY"}   # justified waiting is not a failure
    missing = [k for k in required if k not in graded and k not in tolerated]
    # a phase that was not reached because the vehicle failed an earlier one does not hide that failure
    blocked = bool(missing) and all(statuses[k] == "NOT_REACHED" for k in missing) and bool(graded) \
        and min(graded.values(), key=ORDER.index) != "G3"
    if not H_global:
        final, fstat = "G0", "EVALUATED"
    elif not graded and not missing:     # every required phase was justified waiting: nothing to grade
        final, fstat = None, "NO_SAFE_OPPORTUNITY"
    elif blocked:
        final, fstat = min(graded.values(), key=ORDER.index), "EVALUATED (" + ";".join(f"{k}:NOT_REACHED" for k in missing) + ")"
    elif missing:
        final, fstat = None, ";".join(f"{k}:{statuses[k]}" for k in missing)
    else:
        final, fstat = min(graded.values(), key=ORDER.index), "EVALUATED"
    fails = [(k, f) for k in ("stop", "hold", "resume", "restop", "rehold") for (ph, code, f) in FAILURE_MAP
             if ph == k.replace("restop", "stop").replace("rehold", "hold") and code in (phases[k].get("codes") or [])]
    if eng["engagement_class"] == "NOT_ENGAGED" and c.stop_required:
        fails.insert(0, ("stop", "F01"))
    first = fails[0] if fails else None
    return dict(version=VERSION, engagement=eng, stop=st, hold=ho, resume=re, restop=rs, rehold=rh, global_H=H_global, final_grade=final,
                final_status=fstat, first_failure_phase=first[0] if first else None,
                primary_failure_code=first[1] if first else None,
                secondary_failure_codes=sorted({f for _k, f in fails[1:]} - ({first[1]} if first else set())),
                params=asdict(p), contract=asdict(c))


def flat(res: dict) -> dict:
    """One CSV row: stop_/hold_/resume_ H, C, Q, P, grade, status, codes, and the continuous measures."""
    row = dict(final_grade=res["final_grade"], final_status=res["final_status"], global_H=res["global_H"],
               first_failure_phase=res["first_failure_phase"], primary_failure_code=res["primary_failure_code"],
               secondary_failure_codes=";".join(res["secondary_failure_codes"]))
    row.update({f"engagement_{k}": v for k, v in res["engagement"].items()})
    for ph in ("stop", "hold", "resume", "restop", "rehold"):
        d = res.get(ph) or {}
        for k, v in d.items():
            if k == "restart_events":
                continue
            row[f"{ph}_{k}"] = ";".join(v) if isinstance(v, list) else v
        row[f"{ph}_failure_codes"] = row.pop(f"{ph}_codes", "")
    return row
