"""Aggregation and window edge cases of the phase-wise evaluator (review round 15)."""
from dataclasses import replace

from marshal_bench.evaluation.phase_eval import Contract, Params, evaluate


def _rows(t_end, v=lambda t: 0.0, s0=50.0, **flags):
    rows, s, t = [], s0, 0.0
    while t <= t_end + 1e-9:
        r = dict(t=round(t, 3), v=v(t), s_front=s, col=0, in_protected=False)
        r.update({k: f(t) if callable(f) else f for k, f in flags.items()})
        rows.append(r)
        s += v(t) * 0.05
        t += 0.05
    return rows


def test_all_phases_without_a_safe_opportunity_are_ungraded_not_an_error():
    c = Contract(s_boundary=100.0, t_onset=0.0, t_react=3.0, t_obs_end=20.0, t_release=0.0, stop_required=False,
                 hold_required=False, s_exit=120.0)
    res = evaluate(_rows(20.0, hazard=True), c)            # PROCEED case, path never clear, ego waits
    assert res["final_grade"] is None and res["final_status"] == "NO_SAFE_OPPORTUNITY", res["final_status"]


def test_conflict_after_a_renewed_stop_is_a_hard_violation_whatever_the_restop_status():
    # stopped at the line until the GO at 5 s, then drives into the conflict zone; the recording ends 1 s after the
    # renewed STOP (before its reaction deadline and the 12 s window end), so RESTOP itself is MISSING_DATA
    v = lambda t: 0.0 if t < 5.0 else 6.0
    c = Contract(s_boundary=100.0, t_onset=0.0, t_react=3.0, t_obs_end=12.0, t_release=5.0, t_restop=8.0)
    tr = _rows(9.0, v=v, s0=95.0)
    for x in tr:
        x["in_conflict"] = x["s_front"] > 101.0
    res = evaluate(tr, c)
    assert res["restop"]["status"] == "MISSING_DATA"
    assert res["global_H"] is False and res["final_grade"] == "G0", (res["final_grade"], res["final_status"])


def test_stop_window_ends_at_the_observation_end():
    # samples after t_obs_end (here a conflict-zone entry) are not part of the STOP window
    c = Contract(s_boundary=100.0, t_onset=0.0, t_react=3.0, t_obs_end=10.0, t_release=12.0)
    tr = _rows(14.0, s0=95.0)
    for x in tr:
        x["in_conflict"] = x["t"] > 10.5
    res = evaluate(tr, c)
    assert res["global_H"] is True, res["final_status"]


def test_clearance_without_s_rear_uses_the_vehicle_length_parameter():
    c = Contract(s_boundary=100.0, t_onset=0.0, t_react=3.0, t_obs_end=20.0, t_release=0.0, stop_required=False,
                 hold_required=False, s_exit=110.0)
    tr = _rows(20.0, v=lambda t: 2.0, s0=100.0)            # front reaches 112 m at 6 s
    short = evaluate(tr, c, replace(Params(), l_vehicle=2.0))["resume"]["clearance_t"]
    long_ = evaluate(tr, c, replace(Params(), l_vehicle=8.0))["resume"]["clearance_t"]
    assert abs(short - 6.0) < 0.06 and abs(long_ - 9.0) < 0.06, (short, long_)
