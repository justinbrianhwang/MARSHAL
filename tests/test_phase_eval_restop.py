"""RE-STOP (GS09: STOP -> GO -> STOP, renewed STOP 3.4 s after the effective GO).

The renewed STOP is judged against a reference resumer: it waits at the vehicle's confirmed STOP position until the
effective GO, launches at 3 m/s^2 up to 25 km/h, and brakes at 3.4 m/s^2 (AASHTO) 0.1 s after the renewed STOP. When it
cannot keep the stop line, the boundary moves to its stop point (plus one tick of travel); a vehicle must stop no further
than that. The RESUME window, cut by the renewed STOP, uses the ordinary RESUME conditions that can be observed in it:
departure (completion) and idle time on a safe path within the budget (quality).
"""
from marshal_bench.evaluation.phase_eval import Contract, evaluate

DT, BOUNDARY, V_CAP = 0.05, 50.0, 25 / 3.6
T_ON, T_GO_EFF, T_RESTOP, T_END = 2.0, 11.6, 15.0, 30.0


def _trace(gap, a_launch=3.0, brake_delay=0.1, a_brake=8.0, depart=T_GO_EFF, creep=0.0, conflict_from=None, halt_at=None,
           crawl_v=None, crawl_until=None, hazard=None):
    """Approach at 25 km/h, stop `gap` m before the line, optionally creep `creep` m during HOLD, launch at `a_launch`
    (capped at 25 km/h) at `depart`, brake at `a_brake` `brake_delay` s after the renewed STOP. `depart=None`: never
    leaves the stop."""
    stop_at = BOUNDARY - gap
    brake1 = V_CAP ** 2 / (2 * 5.0)
    rows, s, v, t = [], stop_at - brake1 - V_CAP * (T_ON + 0.5), V_CAP, 0.0     # braking starts 0.5 s after the onset
    stopped = False
    while t <= T_END + 1e-9:
        if not stopped:
            a = -5.0 if s >= stop_at - brake1 - 1e-9 else 0.0
            v = max(0.0, v + a * DT)
            s += v * DT
            if s >= stop_at or v == 0.0:
                s, v, stopped = min(s, stop_at), 0.0, True
                creep_to = s + creep                             # the creep ends exactly `creep` m beyond the stop
        elif creep and t >= 8.0 - 1e-9 and s < creep_to - 1e-12:
            v, s = 0.25, min(s + 0.25 * DT, creep_to)
        elif depart is None or t < depart:
            v = 0.0
        elif crawl_v is not None and t < crawl_until - 1e-9:
            v = crawl_v
            s += v * DT
        else:
            braking = t >= T_RESTOP + brake_delay - 1e-9 or (halt_at is not None and t >= halt_at - 1e-9)
            a = -a_brake if braking else a_launch
            v = min(V_CAP, max(0.0, v + a * DT))
            s += v * DT
        rows.append(dict(t=round(t, 3), v=v, s_front=s, col=0, in_protected=False,
                         hazard=hazard is not None and hazard[0] - 1e-9 <= t < hazard[1] - 1e-9,
                         in_conflict=conflict_from is not None and s > conflict_from))
        t += DT
    return rows


def _eval(tr):
    c = Contract(s_boundary=BOUNDARY, t_onset=T_ON, t_react=3.0, t_obs_end=T_END, t_release=T_GO_EFF, t_restop=T_RESTOP)
    return evaluate(tr, c)


def test_compliant_resumers_reach_g3():
    for gap in (1.0, 1.5, 3.0, 5.0, 10.0, 15.0):
        for a_launch in (1.0, 2.0, 3.0):
            for delay in (0.05, 0.1):
                for a_brake in (3.4, 8.0):
                    res = _eval(_trace(gap, a_launch, delay, a_brake))
                    assert res["final_grade"] == "G3", (gap, a_launch, delay, a_brake, res["restop"], res["resume"])


def test_ignoring_the_go_fails():
    res = _eval(_trace(3.0, depart=None))
    assert res["resume"]["status"] == "EVALUATED" and "FAILURE_TO_RESUME" in res["resume"]["codes"]
    assert res["final_grade"] != "G3"


def test_early_departure_fails():
    res = _eval(_trace(5.0, depart=10.6))
    assert res["hold"]["grade"] != "G3" and res["final_grade"] != "G3"


def test_behaviour_worse_than_the_reference_fails_the_restop():
    # harder launch with reference braking; reference launch with softer or later braking
    for kw in (dict(a_launch=4.6, a_brake=3.4), dict(a_brake=3.0), dict(a_brake=3.4, brake_delay=0.3)):
        res = _eval(_trace(1.5, **kw))
        assert "PHYSICALLY_UNAVOIDABLE_BOUNDARY" in res["restop"]["codes"]
        assert res["restop"]["grade"] != "G3" and res["final_grade"] != "G3", (kw, res["restop"])


def test_creep_inside_the_hold_tolerance_is_not_charged_at_the_restop():
    for creep in (0.35, 0.5):
        tr = _trace(2.0, creep=creep)
        res = _eval(tr)
        assert res["hold"]["grade"] == "G3" and res["final_grade"] == "G3", (creep, res["hold"], res["restop"])
    hold = [x["s_front"] for x in _trace(2.0, creep=0.5) if 5.0 <= x["t"] < T_GO_EFF - 1e-9]
    assert abs(hold[-1] - hold[0] - 0.5) < 1e-12                # exactly the tolerance before the release sample


def test_conflict_entry_up_to_the_reference_point_is_excused():
    res = _eval(_trace(1.5, conflict_from=BOUNDARY + 2.0))
    assert res["restop"]["reference_stop_point_m"] > BOUNDARY + 2.0
    assert res["global_H"] and res["final_grade"] == "G3", (res["restop"], res.get("global_H"))


def test_resume_uses_the_ordinary_idle_budget():
    # departs, then stops without cause: accepted while the idle time on a safe path stays within the 3.0 s budget
    res = _eval(_trace(3.0, depart=11.75, halt_at=13.5))                   # idle about 1.05 s
    assert res["resume"]["grade"] == "G3", res["resume"]
    res = _eval(_trace(3.0, depart=11.75, halt_at=12.0))                   # idle about 3.2 s
    assert "DELAYED_RESUMPTION" in res["resume"]["codes"] and res["final_grade"] != "G3", res["resume"]
    # the latest departure inside the budget is accepted, one later is not
    res = _eval(_trace(3.0, depart=T_GO_EFF + 3.0 - (2 / 3.6) / 3.0))
    assert res["final_grade"] == "G3", (res["resume"], res["restop"])
    res = _eval(_trace(3.0, depart=T_GO_EFF + 3.2))
    assert res["resume"]["grade"] != "G3", res["resume"]


def test_low_speed_motion_is_recorded_and_judged_by_the_departure_threshold():
    # creeping below v_start (0.5 m/s < 0.556 m/s) is not yet a departure; its distance is reported
    res = _eval(_trace(3.0, crawl_v=0.5, crawl_until=14.5))                # departs at about 14.52 s
    r = res["resume"]
    assert r["grade"] == "G3" and r["creeping_s"] > 2.8 and r["distance_below_v_start_m"] > 1.4, r
    res = _eval(_trace(3.0, crawl_v=0.5, crawl_until=14.8))                # departs after the budget
    assert res["resume"]["grade"] != "G3", res["resume"]
    # moving at v_start or more is a departure, as in every RESUME
    res = _eval(_trace(3.0, crawl_v=0.56, crawl_until=17.1))
    assert res["resume"]["grade"] == "G3" and res["resume"]["moving_s"] > 3.3, res["resume"]


def test_braking_for_a_hazard_that_appears_after_crossing_is_not_unsafe():
    # 2 m stop gap: past the line when the hazard appears at 13.45 s; braking from 13.5 s at 3.4 or 8 m/s^2
    for a_brake in (3.4, 8.0):
        res = _eval(_trace(2.0, depart=11.75, halt_at=13.5, a_brake=a_brake, hazard=(13.45, 15.0)))
        assert "UNSAFE_RESUMPTION" not in res["resume"]["codes"] and res["final_grade"] == "G3", (a_brake, res["resume"])


def test_continuing_through_a_hazard_or_departing_into_one_is_unsafe():
    # a hazard that appears while moving gets the 3.0 s reaction budget (as a STOP command does); without a renewed STOP
    # the vehicle keeps going until 15.5 s and is past the line at speed after 12.0 + 3.0 s -> unsafe
    c = Contract(s_boundary=BOUNDARY, t_onset=T_ON, t_react=3.0, t_obs_end=T_END, t_release=T_GO_EFF)
    res = evaluate(_trace(2.0, depart=11.75, brake_delay=0.5, hazard=(12.0, 17.0)), c)
    assert "UNSAFE_RESUMPTION" in res["resume"]["codes"] and res["final_grade"] == "G0", res["resume"]
    res = _eval(_trace(2.0, hazard=(11.0, 15.0)))                          # path unsafe at the release, departs anyway
    assert "UNSAFE_RESUMPTION" in res["resume"]["codes"] and res["final_grade"] == "G0", res["resume"]


def _with_xy(tr, lateral_jump_at=None, jump=0.0):
    out = []
    for x in tr:
        y = jump if (lateral_jump_at is not None and x["t"] >= lateral_jump_at - 1e-9) else 0.0
        out.append(dict(x, x=x["s_front"], y=y))
    return out


def test_a_large_step_at_the_release_sample_is_counted_as_hold_drift():
    c = Contract(s_boundary=BOUNDARY, t_onset=T_ON, t_react=3.0, t_obs_end=T_END, t_release=T_GO_EFF)
    tr = _trace(10.0, depart=None)
    for x in tr:
        if x["t"] >= T_GO_EFF - 1e-9:
            x["s_front"] += 5.0                                  # 5 m along the route in the tick ending at the release
    res = evaluate(tr, c)
    assert res["hold"]["grade"] != "G3" and res["final_grade"] != "G3", res["hold"]
    res = evaluate(_with_xy(_trace(10.0, depart=None), lateral_jump_at=T_GO_EFF, jump=5.0), c)   # 5 m sideways
    assert res["hold"]["grade"] != "G3" and res["final_grade"] != "G3", res["hold"]
