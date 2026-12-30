"""Predictive pedestrian guard of the oracle's DETOUR policy (constant-velocity walkers, 3 s horizon)."""
from types import SimpleNamespace

from marshal_bench.controllers.oracle import OracleController


def _vec(x=0.0, y=0.0):
    return SimpleNamespace(x=x, y=y, z=0.0)


def _walker(x, y, vx=0.0, vy=0.0):
    return SimpleNamespace(get_location=lambda: _vec(x, y), get_velocity=lambda: _vec(vx, vy))


def _controller(walkers):
    c = OracleController()
    tf = SimpleNamespace(location=_vec(0.0, 0.0), get_forward_vector=lambda: _vec(1.0, 0.0),
                         get_right_vector=lambda: _vec(0.0, 1.0))
    c.ego = SimpleNamespace(get_transform=lambda: tf,
                            bounding_box=SimpleNamespace(extent=SimpleNamespace(x=2.4, y=1.08)))
    c.world = SimpleNamespace(get_actors=lambda: SimpleNamespace(filter=lambda _p: list(walkers)))
    c._detour_profile = None
    return c


def test_crossing_walker_is_guarded():
    # walker 10 m ahead, 3 m to the side, walking into the path; ego at 5 m/s reaches it in ~2 s
    assert _controller([_walker(10.0, 3.0, vy=-1.4)])._detour_ped_conflict(5.0)


def test_moving_walker_inside_clearance_is_guarded():
    # walking alongside, 1.5 m from the ego body (< 0.27 + 1.5 m)
    assert _controller([_walker(10.0, 1.08 + 1.5, vx=1.0)])._detour_ped_conflict(5.0)


def test_moving_walker_outside_clearance_is_not_guarded():
    assert not _controller([_walker(10.0, 1.08 + 2.0, vx=1.0)])._detour_ped_conflict(5.0)


def test_standing_walker_beyond_last_resort_bound_is_left_to_the_plan():
    # standing 1.4 m from the body: the plan keeps 1.8 m; the guard only bounds 1.0 m for standing walkers
    assert not _controller([_walker(10.0, 1.08 + 1.4)])._detour_ped_conflict(5.0)
    assert _controller([_walker(10.0, 1.08 + 0.8)])._detour_ped_conflict(5.0)


def test_walker_behind_is_not_guarded():
    assert not _controller([_walker(-15.0, 0.5, vx=-1.0)])._detour_ped_conflict(5.0)
