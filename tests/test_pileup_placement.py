"""Pre-execution pileup feasibility and geometry-aware placement repair (offline Town03 map, recorded layouts)."""
import json
import os

import pytest

carla = pytest.importorskip("carla")
HERE = os.path.dirname(os.path.abspath(__file__))
XODR = os.path.join(HERE, "..", "..", "CARLA_0.9.16", "CarlaUE4", "Content", "Carla", "Maps", "OpenDrive", "Town03.xodr")
pytestmark = pytest.mark.skipif(not os.path.exists(XODR), reason="Town03 OpenDRIVE not available")

from marshal_bench.actors.scene_actors import PileupGeometry, place_pileup  # noqa: E402

LAYOUTS = json.load(open(os.path.join(HERE, "data", "pileup_layouts.json"), encoding="utf-8"))


@pytest.fixture(scope="module")
def town03():
    return carla.Map("Town03", open(XODR, encoding="utf-8").read())


def _run(m, key):
    L = LAYOUTS[key]
    boxes = [tuple(b) for b in L["boxes"]]
    geo = PileupGeometry(m, tuple(L["ego"][:2]), L["ego"][2], boxes, L["side"], [tuple(p) for p in L["peds"]], 85.0)
    return geo, boxes, place_pileup(geo, boxes)


def test_feasible_layout_is_left_unchanged(town03):
    geo, boxes, r = _run(town03, "crash_detour_s1")
    assert geo.ok(r["before"]) and not r["changed"] and r["boxes"] == boxes


@pytest.mark.parametrize("key", ["crash_detour_s0", "civilian_warning_accident_s1"])
def test_infeasible_layout_is_repaired_minimally(town03, key):
    geo, boxes, r = _run(town03, key)
    assert not r["before"]["feasible"] and r["before"]["lane_blocked"]
    assert r["changed"] and geo.ok(r["after"]) and r["after"]["lane_blocked"]
    assert len(r["boxes"]) == len(boxes) and len(r["moves"]) == 1            # same vehicles, one moved
    i = r["moves"][0]["slot"]
    assert all(r["boxes"][k] == boxes[k] for k in range(len(boxes)) if k != i)
    assert r["boxes"][i][3:] == boxes[i][3:]                                  # same vehicle extents
    assert abs(r["moves"][0]["lateral_shift_m"]) <= 2.5


def test_repair_is_deterministic(town03):
    _g, _b, r1 = _run(town03, "crash_detour_s0")
    _g, _b, r2 = _run(town03, "crash_detour_s0")
    assert r1["moves"] == r2["moves"] and r1["boxes"] == r2["boxes"]
