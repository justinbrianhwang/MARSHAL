"""Experimental oracle (oracle_exp.py): the two changed _gs_control branches, without CARLA."""
from types import SimpleNamespace

from marshal_bench.controllers.oracle_exp import OracleExpController


def _ctl(events, front, obst, clear=False):
    c = OracleExpController(config={"scene": {"_gs_runtime": {"events": events}}})
    c._target_speed_kmh, c._speed_int = 25.0, 0.0
    c._gs_stop_key, c._gs_held, c._gs_hold_v, c._gs_hist, c._gs_obst_gap = None, False, None, {}, None
    c._copy_control = lambda base: SimpleNamespace(throttle=0.0, brake=0.0, steer=0.0)
    c._gs_front_gap = lambda obs: front
    c._reaction_time_s = lambda: 4.72

    def path_clear(t):
        c._gs_obst_gap = obst
        return clear
    c._gs_path_clear = path_clear
    return c


def test_blocked_path_beyond_the_line_keeps_speed_until_a_comfortable_stop_is_due():
    # actor 44 m ahead (beyond the line), line 31 m ahead, 7.2 m/s: no 3 m/s creep (E1)
    u = _ctl([], front=31.0, obst=42.0)._gs_control(None, 4.6, 7.2, {})
    assert u.brake == 0.0 and u.throttle > 0.0
    # close to the waiting point the ego brakes
    u = _ctl([], front=12.0, obst=30.0)._gs_control(None, 8.0, 7.2, {})
    assert u.brake > 0.0
    # an actor before the line sets the stopping point
    u = _ctl([], front=31.0, obst=12.0)._gs_control(None, 4.6, 7.2, {})
    assert u.brake > 0.0


def test_stop_at_low_speed_far_from_the_line_holds_speed_then_brakes():
    stop = [{"gesture": "STOP", "effective_t": 6.45}]
    c = _ctl(stop, front=20.8, obst=40.0)
    u = c._gs_control(None, 6.45, 3.3, {})          # E2: 1.5 m/s^2 would stop 14 m short; budget allows holding
    assert u.brake == 0.0 and c._gs_hold_v == 3.3
    u = c._gs_control(None, 9.5, 3.3, {})           # budget used up: frozen braking, never holds again
    assert u.brake > 0.0 and c._gs_hold_v == -1.0
    u = _ctl(stop, front=20.8, obst=5.0)._gs_control(None, 6.45, 3.3, {})   # actor before the target: brake
    assert u.brake > 0.0
