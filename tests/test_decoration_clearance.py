import math

import pytest

from marshal_bench.scenarios.marshal_generated_demo import DECORATION_CLEARANCE_M, push_clear


def _clearance(px, py, r, cx, cy, yaw, ex, ey):
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    lx, ly = (px - cx) * c + (py - cy) * s, -(px - cx) * s + (py - cy) * c
    return math.hypot(max(0.0, abs(lx) - ex), max(0.0, abs(ly) - ey)) - r


CAR = (4.28, 98.87, -90.36, 2.7956, 1.0733)   # parked car of the recorded scene


def test_recorded_contact_is_pushed_clear():
    xy = push_clear(5.579, 99.864, 0.4, *CAR)     # walker spawned 0.07 m into the car box
    assert xy is not None
    assert _clearance(*xy, 0.4, *CAR) == pytest.approx(DECORATION_CLEARANCE_M, abs=1e-6)
    assert math.hypot(xy[0] - 5.579, xy[1] - 99.864) < 0.5


def test_clear_walker_untouched():
    assert push_clear(8.0, 99.0, 0.4, *CAR) is None


@pytest.mark.parametrize("p", [(4.3, 98.9), (4.9, 98.0), (3.5, 100.5)])
def test_walker_inside_box_leaves_box(p):
    xy = push_clear(*p, 0.4, *CAR)
    assert _clearance(*xy, 0.4, *CAR) >= DECORATION_CLEARANCE_M - 1e-6


def test_gap_below_margin_without_contact_is_left_as_generated():
    # 0.1 m from the car box: below the 0.3 m margin but not a contact
    c, s = math.cos(math.radians(CAR[2])), math.sin(math.radians(CAR[2]))
    lx, ly = 0.0, CAR[4] + 0.4 + 0.1
    p = (CAR[0] + lx * c - ly * s, CAR[1] + lx * s + ly * c)
    assert push_clear(*p, 0.4, *CAR) is None
