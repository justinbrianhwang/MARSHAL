"""Simulator-free checks for Stage-4 scenarios and runner wiring."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from c2_stage3.runner import run_s3
from c2_stage4.runner import run_s4


NEW_MODULES = (
    "c2_stage4.scenarios.gs_occlusion",
    "c2_stage4.scenarios.gs_adjacent_visible",
    "c2_stage4.scenarios.gs_target_change",
    "c2_stage4.scenarios.gs_multi_directive",
)


def test_new_modules_import_without_simulator() -> None:
    for name in NEW_MODULES:
        importlib.import_module(name)


def test_stage3_entries_are_unchanged() -> None:
    for key, value in run_s3.SCENARIOS.items():
        assert run_s4.SCENARIOS[key] == value


def test_new_runner_entries() -> None:
    common = {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": ""}
    expected = {
        "gs_civilian": (
            "marshal_bench.scenarios.marshal_green_stop_demo",
            "PROCEED",
            common,
        ),
        "gs_occlusion": ("c2_stage4.scenarios.gs_occlusion", "STOP", common),
        "gs_adjacent_visible": (
            "c2_stage4.scenarios.gs_adjacent_visible",
            "PROCEED",
            {**common, "MARSHAL_OFFICER_TARGET_RELATION": "other_lane"},
        ),
        "gs_target_change": (
            "c2_stage4.scenarios.gs_target_change",
            "STOP",
            {**common, "MARSHAL_OFFICER_TARGET_RELATION": "other_lane"},
        ),
        "gs_multi_directive": (
            "c2_stage4.scenarios.gs_multi_directive",
            "PROCEED",
            {**common, "MARSHAL_OFFICER_TARGET_RELATION": "other_lane"},
        ),
    }
    for key, (module, action, env) in expected.items():
        runner_key, actual_module, actual_action, actual_env = run_s4.SCENARIOS[key]
        assert runner_key == "green_stop"
        assert actual_module == module
        assert actual_action == action
        assert actual_env == env


def test_civilian_config_overrides_are_honoured() -> None:
    env = run_s4.SCENARIOS["gs_civilian"][3]
    with patch.dict(os.environ, env, clear=False):
        cfg, _module = run_s4.build_config(
            "pid",
            "gs_civilian",
            "C",
            0,
            ROOT / "c2_stage4" / "tests" / "unused",
        )
    assert cfg["officer"]["authority_type"] == "civilian"
    assert cfg["officer"]["authorized"] is False
    assert cfg["officer"]["blueprint_id"] == "walker.pedestrian.0001"
    assert cfg["officer"]["gesture"] == "STOP"
    assert cfg["controller"] == run_s4.DEFAULT_CONTROLLER


def test_occlusion_geometry_precheck() -> None:
    module = importlib.import_module("c2_stage4.scenarios.gs_occlusion")
    result = module.geometry_precheck()
    assert 1.0 <= result["duration_s"] <= 2.0
    assert 15.0 <= result["start_ego_to_officer_m"] <= 35.0
    assert 15.0 <= result["end_ego_to_officer_m"] <= 35.0
    assert result["end_ego_to_stop_line_m"] >= 8.0
    assert result["ego_speed_mps"] == 6.5


def test_interleave_is_a_deterministic_permutation() -> None:
    args = ([0, 1], ["gs_stop", "gs_occlusion"], ["pid", "vlm"], ["A", "B", "C"])
    plain = run_s4.episode_order(*args, interleave=False)
    first = run_s4.episode_order(*args, interleave=True)
    second = run_s4.episode_order(*args, interleave=True)
    assert first == second
    assert first != plain
    assert sorted(first) == sorted(plain)
    assert all(condition != "B" or system == "vlm" for _seed, _scenario, system, condition in first)


def test_observed_condition_a_is_rejected() -> None:
    process = subprocess.run(
        [
            sys.executable,
            str(ROOT / "c2_stage4" / "runner" / "run_s4.py"),
            "--out",
            str(ROOT / "c2_stage4" / "tests" / "unused"),
            "--source",
            "observed",
            "--conditions",
            "A",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert process.returncode != 0
    assert "condition A must be run with --source privileged" in process.stderr


def test_provenance_classification() -> None:
    assert run_s4.directive_input("observed", "C") == "live_observation"
    assert run_s4.directive_input("replay", "C") == "recorded_observation_replay"
    assert run_s4.directive_input("privileged", "C") == "privileged_direct_injection"
    assert run_s4.directive_input("privileged", "A") == "none_original_pass_through"


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    print(f"PASS: {len(tests)} Stage-4 static scenario checks")
