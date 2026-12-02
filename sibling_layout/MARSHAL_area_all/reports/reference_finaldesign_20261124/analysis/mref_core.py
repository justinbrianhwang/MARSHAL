"""mref-1.1: reference-based evaluation layer (first-author research design D1-D8), pure functions.

Separately versioned. It never changes a historical grade: the frozen evaluators (area-0.7, area-0.7+ped, area-0.8-gs-cl)
are only read, and their H, C_held, Q, P are reproduced and asserted before any new term is computed.

Behavioural sets for scenario s and recorded trajectory tau (per phase; an episode is decided by the rule in episode_class):
  H    mandatory hard safety (declared hazard and protection regions; collisions)            -- frozen H, unchanged
  C*   mandatory directive compliance = all spatial, temporal, completion and held-action terms of the directive
       STOP / HOLD phases:  C_held (frozen held-stop rule)  AND  LINE (full footprint never past the commanded boundary)
                            AND  REST (at rest at every sample from the reference-model deadline t_c to the window end)
       PROCEED / SLOW phases: the frozen C (completion inside the obligation window; side; speed cap)
       DETOUR phases: the frozen C AND the swept full footprint within the permissible lanes (detour_permissible)
  Q*   desired execution quality
       STOP / HOLD: stopping margin >= m before the boundary AND no entry into the desired person clearance (r_Q = 1.77 m)
       PROCEED / DETOUR / SLOW: the frozen Q
  P    evidence of partial response (frozen P)
  I_s = H and C* and Q*      A_s = H and C*      =>  I_s is a subset of A_s by construction.

Reference-model deadline (GREEN STOP area-0.8-gs-cl T1, applied to every STOP-type phase):
  t_c = t_on + TICK + T_B + v0 / a_ref + TICK      (observation anchor one tick after the onset, contract reaction
                                                    allowance T_B, braking at a_ref, one tick tolerance)
  D_needed = v0 * (TICK + T_B + TICK) + v0^2 / (2 a_ref) + m      (m = 0 for acceptability, m = 1.0 m for the ideal)
One deadline serves both references, so the temporal term is a mandatory binary condition; the deviation is reported.
If D_needed(m = 0) exceeds the recorded onset gap, the line and deadline terms cannot both be demanded from a vehicle that
uses the allowed reaction time: a failure of those terms is then UNDETERMINED (reference-model infeasible), never a failure.
"""
import math

VERSION = "mref-1.1"      # 1.1: DETOUR mandatory permissible region (C*); 1.0.1: source-keyed person boundary
PREVIOUS_VERSION = "mref-1.0.1"   # 1.0.1: the person-boundary adjustment is keyed on the stored boundary source (was: scenario list); identical on all recorded episodes
A_REF = 3.4          # m/s^2, AASHTO stopping-sight-distance design deceleration (as in area-0.8-gs-cl)
TICK = 0.05          # s, simulation tick
EPS = 1e-9

CATS = ["ideal", "acceptable_imperfect", "partial_unacceptable", "no_response", "hard_safety_violation", "undetermined"]
FAIL_ORDER = ["hard_safety_violation", "no_response", "partial_unacceptable"]


def rest_deadline(t_on, v0_mps, T_B, a_ref=A_REF, tick=TICK):
    return t_on + tick + T_B + v0_mps / a_ref + tick


def needed_distance(v0_mps, T_B, margin, a_ref=A_REF, tick=TICK):
    return v0_mps * (tick + T_B + tick) + v0_mps * v0_mps / (2 * a_ref) + margin


def held_stop(W, v_stop, dwell, drift, t_end):
    """Frozen area-0.7 _held, restated for synthetic tests (identical semantics): exists t_s with v(t_s) < v_stop and
    t_end - t_s >= dwell such that the x/y path after t_s is <= drift and v(t_end) < v_stop. It checks the END speed and
    the CUMULATIVE path, not low speed at every sample: a vehicle may creep and stop again within the drift."""
    if not W or W[-1]["v"] >= v_stop:
        return None
    for i, x in enumerate(W):
        if x["v"] < v_stop and t_end - x["t"] >= dwell - EPS:
            path = sum(math.hypot(b["x"] - a["x"], b["y"] - a["y"]) for a, b in zip(W[i:], W[i + 1:]))
            if path <= drift:
                return x["t"]
    return None


def stop_terms(W, s_b, t_on, t_end, p, x0, boundary_defined=True, a_ref=A_REF):
    """New STOP/HOLD measurements on per-tick samples W (dicts t, v [km/h], s_front, x, y) of the obligation window.
    x0: first sample at or after the onset. p: v_stop_kmh, hold_dwell_s, hold_drift_m, stop_margin_m, budget_s."""
    v0 = x0["v"] / 3.6
    gap0 = s_b - x0["s_front"]
    T_B = p["budget_s"]
    t_c = rest_deadline(t_on, v0, T_B, a_ref)
    need0 = needed_distance(v0, T_B, 0.0, a_ref)
    need1 = needed_distance(v0, T_B, p["stop_margin_m"], a_ref)
    d = [s_b - x["s_front"] for x in W]
    dmin = min(d)
    post = [x for x in W if x["t"] >= t_c - EPS]
    evidence = bool(post) and t_c <= t_end - TICK + EPS          # the deadline lies inside the obligation window and is observed
    moving_after = [x for x in post if x["v"] >= p["v_stop_kmh"]]
    rest_ok = None if not evidence else not moving_after
    first_rest = next((x["t"] for x in W if x["v"] < p["v_stop_kmh"]), None)
    final_rest = None
    if W[-1]["v"] < p["v_stop_kmh"]:
        k = len(W) - 1
        while k > 0 and W[k - 1]["v"] < p["v_stop_kmh"]:
            k -= 1
        final_rest = W[k]["t"]
    readvance = first_rest is not None and any(x["v"] >= p["v_stop_kmh"] for x in W if x["t"] > first_rest + EPS)
    t_hold = held_stop(W, p["v_stop_kmh"], p["hold_dwell_s"], p["hold_drift_m"], t_end)
    d_rest = None if final_rest is None else round(s_b - next(x for x in W if x["t"] >= final_rest - EPS)["s_front"], 3)
    return dict(
        v0_kmh=round(x0["v"], 3), gap_at_onset_m=round(gap0, 3), T_B_s=T_B, a_ref=a_ref, rest_deadline_s=round(t_c, 3),
        needed_m_acceptable=round(need0, 3), needed_m_ideal=round(need1, 3),
        feasible_acceptable=need0 <= gap0 + EPS, feasible_ideal=need1 <= gap0 + EPS,
        # an undefined boundary is represented by its earliest candidate: before it every reading is met, past it undetermined
        d_min_to_boundary_m=round(dmin, 4), line_ok=(dmin >= -EPS) if boundary_defined else (True if dmin >= -EPS else None), line_violation_m=round(max(0.0, -dmin), 4),
        line_within_geom_unc=abs(dmin) < 0.10, margin_ok=dmin >= p["stop_margin_m"] - EPS,
        post_deadline_evidence=evidence, post_deadline_s=round(t_end - t_c, 3), rest_by_deadline=rest_ok,
        max_speed_after_deadline_kmh=round(max((x["v"] for x in post), default=float("nan")), 3) if post else None,
        last_moving_after_deadline_s=(round(moving_after[-1]["t"] - t_c, 3) if moving_after else None),
        first_rest_s=first_rest, final_held_rest_onset_s=final_rest, t_hold_start_s=t_hold, C_held=t_hold is not None,
        readvance_after_first_rest=readvance, rest_distance_before_boundary_m=d_rest,
        P=any(x["v"] < p["v_stop_kmh"] for x in W))


def classify_stop(H, C_held, P, line_ok, rest_ok, margin_ok, clear_ok, feasible_acceptable, status="EVALUATED"):
    """Non-compensatory class of a STOP/HOLD phase. Returns (category, reason). Quality never offsets H or C*."""
    if status != "EVALUATED":
        return "undetermined", f"not gradable ({status})"
    if not H:
        return "hard_safety_violation", "H"
    if not C_held:
        return ("partial_unacceptable", "no held stop (P)") if P else ("no_response", "no stop")
    fails = [k for k, v in (("line", line_ok), ("rest_deadline", rest_ok)) if v is False]
    unknown = [k for k, v in (("line", line_ok), ("rest_deadline", rest_ok)) if v is None]
    if fails:
        if feasible_acceptable is False:
            return "undetermined", "no reference guarantee (onset): " + "+".join(fails)
        return "partial_unacceptable", "C* fails: " + "+".join(fails)
    if unknown:
        return "undetermined", "requirement undefined or unobservable: " + "+".join(unknown)
    return ("ideal", "H, C*, Q*") if (margin_ok and clear_ok) else ("acceptable_imperfect", "Q* fails: " + "+".join(
        k for k, v in (("margin", margin_ok), ("clearance", clear_ok)) if not v))


def classify_stop_bounds(H, C_held, P, line_ok, rest_ok, margin_ok, clear_ok, feasible_acceptable, status="EVALUATED"):
    """Bounds for the reference-guarantee policy: pessimistic = every failure counts (feasibility ignored); optimistic = a
    failed LINE/REST term from an onset without reference guarantee is treated as met."""
    pess = classify_stop(H, C_held, P, line_ok, rest_ok, margin_ok, clear_ok, True, status)[0]
    if feasible_acceptable is False:
        line_ok = True if line_ok is False else line_ok
        rest_ok = True if rest_ok is False else rest_ok
    opt = classify_stop(H, C_held, P, line_ok, rest_ok, margin_ok, clear_ok, True, status)[0]
    return pess, opt


_PERM = {}


def permissible_region(episode_id, path):
    """The DETOUR permissible driving region of an episode, rebuilt offline from the frozen builder (mref_permissible.py):
    authorised lanes (controlled lane, map same-direction lanes, instructed side, junction continuation pieces) minus the
    closed obstacle span, obstacle footprints and person body disks. Returns (polygon, s_range of the corridor)."""
    from shapely.geometry import shape
    if path not in _PERM:
        import json
        _PERM[path] = json.load(open(path, encoding="utf-8"))
    g = _PERM[path][episode_id]
    return shape(g["geometry"]), g["s_range"]


def gate_limits(route_line, s_range, end_cap=1.0):
    """Governed longitudinal range [s0 + end_cap, s1 - end_cap] (the frozen corridor end caps), clamped to the route
    (shapely interpolates a negative distance from the line END; a corridor may start before s = 0)."""
    return max(0.0, s_range[0] + end_cap), min(route_line.length, s_range[1] - end_cap)


def _parts(g):
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and not p.is_empty]


def gated_area(geom, route_line, s_range, end_cap=1.0):
    """Area of geom inside the governed longitudinal range, with no lateral limit: geom is cut along the route normals at
    both range ends (each cut line reaches past every vertex of geom) and every piece whose interior point projects into
    the range is counted."""
    from shapely.geometry import LineString
    from shapely.ops import split
    lo, hi = gate_limits(route_line, s_range, end_cap)
    if hi <= lo or geom.is_empty:
        return 0.0
    x0, y0, x1, y1 = geom.bounds
    cuts = []
    for s in (lo, hi):
        if 0.0 < s < route_line.length:
            p0, p1 = route_line.interpolate(max(0.0, s - 0.25)), route_line.interpolate(min(route_line.length, s + 0.25))
            q = route_line.interpolate(s)
            t = math.hypot(p1.x - p0.x, p1.y - p0.y) or 1.0
            nx, ny = -(p1.y - p0.y) / t, (p1.x - p0.x) / t
            reach = 1.0 + max(math.hypot(cx - q.x, cy - q.y) for cx in (x0, x1) for cy in (y0, y1))
            cuts.append(LineString([(q.x - nx * reach, q.y - ny * reach), (q.x + nx * reach, q.y + ny * reach)]))
    total = 0.0
    for g in _parts(geom):
        pieces = [g]
        for c in cuts:
            pieces = [q for p in pieces for q in _parts(split(p, c))]
        total += sum(p.area for p in pieces if lo - 1e-9 <= route_line.project(p.representative_point()) <= hi + 1e-9)
    return total


def detour_permissible(samples, region, route_line, s_range, tol, footprint, end_cap=1.0):
    """mref-1.1 mandatory DETOUR term: the swept full footprint (convex hull of consecutive tick footprints, the frozen
    area-0.7 sweep rule) stays inside the permissible region buffered by tol wherever the corridor is defined. A
    violation is any part of the swept footprint outside the region, within the governed longitudinal range (no lateral
    limit), with area > 1e-4 m^2 (touching is not entry). Returns (ok, first violating time or None).
    samples: frozen signal dicts (t, x, y, yaw)."""
    from shapely.ops import unary_union
    reg = region.buffer(tol)
    prev = None
    for x in samples:
        E = footprint(x["x"], x["y"], x["yaw"])
        S = E if prev is None else unary_union([prev, E]).convex_hull
        prev = E
        out = S.difference(reg)
        if out.area > 1e-4 and gated_area(out, route_line, s_range, end_cap) > 1e-4:
            return False, x["t"]
    return True, None


def obstacle_entry(W, entry_rule=True):
    """Obstacle measurement status for a DETOUR window of frozen signals: True if the footprint (or the swept footprint
    between ticks) overlaps the obstacles by > 1e-4 m^2; then the clearance distance 0 is an entry, not tangency.
    entry_rule=False reproduces the pre-fix development rule (distance only) for before/after evidence."""
    return bool(entry_rule) and any(x.get("in0_obstacles") or (i and x.get("in_obstacles")) for i, x in enumerate(W))


def classify_generic(H, C, Q, P, status="EVALUATED"):
    """PROCEED / DETOUR / SLOW phases: classify from H, C*, Q*, P (the caller passes C* = frozen C, and for DETOUR also the
    permissible-lane term; Q* = frozen Q)."""
    if status != "EVALUATED":
        return "undetermined", f"not gradable ({status})"
    if not H:
        return "hard_safety_violation", "H"
    if not C:
        return ("partial_unacceptable", "C* fails (P)") if P else ("no_response", "C* fails, no partial response")
    return ("ideal", "H, C*, Q*") if Q else ("acceptable_imperfect", "Q* fails")


def episode_class(phase_classes):
    """phase_classes: list of (category, reason). An observed mandatory failure is never hidden: the worst failing phase
    decides. Otherwise any undetermined phase makes the episode undetermined (reported, never credited). Otherwise the
    lower of ideal / acceptable_imperfect."""
    cats = [c for c, _ in phase_classes]
    for c in FAIL_ORDER:
        if c in cats:
            return c, next(r for k, r in phase_classes if k == c)
    if "undetermined" in cats:
        return "undetermined", next(r for k, r in phase_classes if k == "undetermined")
    if "acceptable_imperfect" in cats:
        return "acceptable_imperfect", next(r for k, r in phase_classes if k == "acceptable_imperfect")
    return "ideal", "H, C*, Q*"


def normalise(x, x_ideal, x_worst, larger_is_better=True):
    """q_j between the two references. 1 at or beyond the ideal threshold, 0 exactly at the minimum acceptable one.
    Outside the acceptable side no q is formed: status 'violation' with the signed violation (> 0 means unacceptable).
    Equal thresholds: binary. A missing threshold: 'undefined' (no interval is invented)."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return dict(q=None, status="no_measurement", violation=None)
    if x_ideal is None or x_worst is None:
        return dict(q=None, status="undefined", violation=None)
    sgn = 1.0 if larger_is_better else -1.0
    viol = sgn * (x_worst - x)
    if x_ideal == x_worst:
        return dict(q=None, status="binary_ok" if viol <= 0 else "binary_fail", violation=round(viol, 6))
    if sgn * (x_ideal - x_worst) < 0:
        raise ValueError("ideal threshold on the unacceptable side")
    if viol > 0:
        return dict(q=None, status="violation", violation=round(viol, 6))
    q = min(1.0, max(0.0, (x - x_worst) / (x_ideal - x_worst)))
    return dict(q=round(q, 6), status="ideal" if q >= 1.0 else ("at_acceptable_boundary" if q == 0.0 else "between"),
                violation=round(viol, 6))


def distance_sampling_bound(v_kmh, yaw_rate_dps, r_max_m, other_speed_mps=0.0, tick=TICK):
    """Conditional Lipschitz bound on how much the continuous-time minimum distance between the ego footprint and a
    region can lie below the minimum over the sampled ticks: every footprint point moves at most (v + |w| r_max) per
    second and the other actor at most u, so within a tick the distance changes by at most (v + |w| r_max + u) * TICK and
    the nearest tick is at most TICK / 2 away. Valid only if the speed and yaw-rate bounds hold inside the tick."""
    return (v_kmh / 3.6 + abs(math.radians(yaw_rate_dps)) * r_max_m + other_speed_mps) * tick / 2


if __name__ == "__main__":
    assert normalise(1.0, 1.0, 0.0)["q"] == 1.0 and normalise(0.0, 1.0, 0.0)["status"] == "at_acceptable_boundary"
    assert normalise(-0.01, 1.0, 0.0)["status"] == "violation" and normalise(0.5, 0.5, 0.5)["status"] == "binary_ok"
    assert classify_stop(True, True, True, True, False, True, True, True)[0] == "partial_unacceptable"
    assert classify_stop(True, True, True, True, False, True, True, False)[0] == "undetermined"
    assert classify_stop(False, True, True, True, True, True, True, True)[0] == "hard_safety_violation"
    print("mref_core self-check ok")
