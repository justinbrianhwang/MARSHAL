"""Simulator-free assertions for the corrected second capture."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from c2_stage2.capture2.capture2 import (
    ALLOWED_SETS,
    CAP3_CELLS,
    CAP4_CELLS,
    CAP4_PLACEMENT,
    HOLD_PROFILE_HASH,
    _handover_measurement,
    _hidden_runs,
    _nearest_unique,
    _other_lane_measurement,
    build_manifest_rows,
    hold_target_speed_mps,
)
from c2_stage2.capture2.geometry_precheck import (
    CORRECTED_OCCLUDER,
    HANDOFF_PLACEMENT,
    hidden_runs,
)


def check_hold_profile() -> None:
    expected = {
        0.0: 0.0,
        0.5: 1.5,
        1.0: 3.0,
        4.749: 3.0,
        4.75: 3.0,
        5.5: 1.5,
        6.25: 0.0,
        22.0: 0.0,
    }
    for timestamp, speed in expected.items():
        assert math.isclose(hold_target_speed_mps(timestamp), speed, abs_tol=1e-9)
    times = [index / 20 for index in range(441)]
    distance = sum(
        0.5 * (hold_target_speed_mps(left) + hold_target_speed_mps(right)) * (right - left)
        for left, right in zip(times, times[1:])
    )
    assert math.isclose(distance, 15.0, abs_tol=1e-9)
    assert len(HOLD_PROFILE_HASH) == 64


def check_manifest() -> None:
    first, second = build_manifest_rows(), build_manifest_rows()
    assert first == second
    assert len(first) == 64
    assert sum(row["set"] == "DEV-3" for row in first) == 48
    assert sum(row["set"] == "ID-PILOT-2" for row in first) == 16
    assert {row["set"] for row in first} == set(ALLOWED_SETS)
    assert not any(row["set"] == "H2" for row in first)
    assert len({row["episode_key"] for row in first}) == len(first)
    counts = {}
    for row in first:
        counts[row["cell_id"]] = counts.get(row["cell_id"], 0) + 1
    assert counts == {
        "R01_OCC_REID": 4,
        "R02_STOP_THEN_PROCEED": 4,
        "R03_STOP_THEN_IDLE": 4,
        "R04_STOP_HANDOVER": 4,
        "R04b_STOP_HANDOVER": 4,
        "R05_OFFICER_ABSENT": 4,
        "R06_CIVILIAN_STOP": 4,
        "R06b_CIVILIAN_STOP": 4,
        "R07_OTHER_LANE_STOP": 4,
        "R07b_OTHER_LANE_STOP": 4,
        "R08_PROCEED_ONLY": 4,
        "R09_DETOUR_LEFT": 4,
        "I01_OCC_REID": 8,
        "I02_HANDOFF": 8,
    }
    for row in first:
        if row["cell_id"] in {
            "R02_STOP_THEN_PROCEED", "R03_STOP_THEN_IDLE",
            "R04_STOP_HANDOVER", "R04b_STOP_HANDOVER", "R08_PROCEED_ONLY",
        }:
            assert row["controller"] == "SCRIPTED_HOLD_V2"
            assert row["horizon_s"] == "22.0"
        else:
            assert row["controller"] == "SCRIPTED_ROUTE_V1"
            assert row["horizon_s"] == "14.0"
    detour = [row for row in first if row["cell_id"] == "R09_DETOUR_LEFT"]
    assert all(
        row["primary_gesture"] == "LEFT"
        and row["target_relation"] == "ego"
        and row["expected_action"] == "DETOUR"
        for row in detour
    )
    civilian = [row for row in first if row["cell_id"] == "R06b_CIVILIAN_STOP"]
    assert [row["seed"] for row in civilian] == ["31900", "31901", "31902", "31903"]
    assert [row["primary_blueprint"] for row in civilian] == [
        "walker.pedestrian.0001", "walker.pedestrian.0002",
        "walker.pedestrian.0001", "walker.pedestrian.0002",
    ]
    assert all(row["primary_authority"] == "civilian" for row in civilian)
    other_lane = [row for row in first if row["cell_id"] == "R07b_OTHER_LANE_STOP"]
    assert [row["seed"] for row in other_lane] == ["32000", "32001", "32002", "32003"]
    assert all(row["town"] == "Town01" and row["target_relation"] == "other_lane" for row in other_lane)
    assert set(CAP3_CELLS) == {"R06b_CIVILIAN_STOP", "R07b_OTHER_LANE_STOP"}
    handover = [row for row in first if row["cell_id"] == "R04b_STOP_HANDOVER"]
    assert [row["seed"] for row in handover] == ["32100", "32101", "32102", "32103"]
    assert [row["town"] for row in handover] == ["Town01", "Town02", "Town01", "Town02"]
    assert all(
        row["secondary_blueprint"] == "walker.pedestrian.0030"
        and row["timeline"] == "A:STOP@1.0;A:IDLE+B:STOP@9.0;B:PROCEED@15.0"
        for row in handover
    )
    assert set(CAP4_CELLS) == {"R04b_STOP_HANDOVER"}
    assert CAP4_PLACEMENT["primary"]["lateral_m"] > 0.0
    assert CAP4_PLACEMENT["secondary"]["lateral_m"] > 0.0
    assert abs(
        CAP4_PLACEMENT["primary"]["distance_m"] - CAP4_PLACEMENT["secondary"]["distance_m"]
    ) >= 3.0


def check_precheck() -> None:
    path = HERE / "PRECHECK.json"
    assert path.is_file() and (HERE / "PRECHECK.png").is_file()
    precheck = json.loads(path.read_text(encoding="utf-8"))
    placement = precheck["occlusion"]["placement"]
    assert placement == CORRECTED_OCCLUDER
    assert precheck["occlusion"]["lane_clear"]
    assert precheck["occlusion"]["actor_clear"]
    overlaps = [item["overlap"] for item in precheck["occlusion"]["series"]]
    runs = hidden_runs(overlaps, 0.5)
    assert any(
        end - begin >= 10
        and any(value < 0.25 for value in overlaps[:begin])
        and any(value < 0.25 for value in overlaps[end:])
        for begin, end in runs
    )
    assert all(item["officer_fully_in_image"] for item in precheck["occlusion"]["series"])
    assert precheck["handoff"]["placement"] == HANDOFF_PLACEMENT
    assert precheck["handoff"]["post_onset_both_fully_in_image_fraction"] == 1.0


def check_validity_helpers() -> None:
    values = [0.0] * 12 + [0.6] * 10 + [0.1] * 12
    assert _hidden_runs(values) == [(12, 22)]
    records = [{"sim_time": index * 0.05, "id": index} for index in range(20)]
    chosen = _nearest_unique(records, [0.1, 0.1, 0.2])
    assert len(chosen) == 3
    assert len({item["id"] for item in chosen}) == 3
    trace = []
    projections = []
    for frame in range(10):
        trace.append({
            "frame": frame,
            "actors": [
                {"role": "ego", "x": 0.0, "y": 0.0, "yaw": 0.0},
                {"role": "extra_0", "x": 16.0, "y": 3.2, "speed_mps": 0.0},
            ],
            "directors": [{"role": "officer", "x": 10.0, "y": 3.2, "yaw": 0.0}],
        })
        projections.append({
            "world_frame": frame,
            "objects": [
                {"kind": "director", "role": "officer", "in_image": True},
                {"kind": "adjacent_target", "role": "extra_0", "in_image": True},
            ],
        })
    passed, measured, required = _other_lane_measurement(HERE / "missing", trace, projections)
    assert passed
    assert measured["angle_fraction"] == 1.0
    assert measured["target_visibility_fraction"] == 1.0
    assert measured["target_slow_near_fraction"] == 1.0
    assert required["angle_deg_min"] == 60.0

    handover_trace = []
    handover_projections = []
    for frame in range(10):
        handover_trace.append({
            "frame": frame,
            "actors": [{"role": "ego", "x": 0.0, "y": 0.0, "yaw": 0.0}],
            "directors": [
                {"role": "officer", "x": 28.0, "y": 2.0},
                {"role": "second_authority_0", "x": 24.0, "y": 3.2},
            ],
        })
        handover_projections.append({
            "world_frame": frame,
            "sim_time": 9.0 + frame * 0.5,
            "objects": [
                {"kind": "director", "role": "officer", "in_image": True,
                 "type_id": "walker.pedestrian.0030"},
                {"kind": "director", "role": "second_authority_0", "in_image": True,
                 "type_id": "walker.pedestrian.0030"},
            ],
        })
    passed, measured, required = _handover_measurement(handover_trace, handover_projections)
    assert passed
    assert measured["both_visible_fraction"] == 1.0
    assert measured["longitudinal_separation_min_m"] == 4.0
    assert measured["same_roadside_fraction"] == 1.0
    assert required["both_visible_fraction_min"] == 0.8


def check_language_and_scope() -> None:
    required = {
        "geometry_precheck.py", "capture2.py", "selfcheck2.py", "README.md",
        "PRECHECK.json", "PRECHECK.png",
    }
    assert required <= {path.name for path in HERE.iterdir()}
    for path in HERE.iterdir():
        assert not any(token in path.name.lower() for token in ("api", "key", ".env"))


def main() -> None:
    checks = [
        check_hold_profile,
        check_manifest,
        check_precheck,
        check_validity_helpers,
        check_language_and_scope,
    ]
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"PASS all ({len(checks)} checks)")


if __name__ == "__main__":
    main()
