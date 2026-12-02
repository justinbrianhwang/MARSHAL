"""Small deterministic checks for every recorded-stream perturbation."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "persistence" / "stream_eval.py"
SPEC = importlib.util.spec_from_file_location("stream_eval", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
stream_eval = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = stream_eval
SPEC.loader.exec_module(stream_eval)


def obs(q, source, cls, t):
    return {"q": q, "source": source, "cls": cls, "tau": t, "rho": t, "_order": q}


def episode(scenario="gs_stop", observations=None, end=14.0):
    telemetry = []
    count = int(end / 0.05)
    for index in range(1, count + 1):
        t = round(index * 0.05, 4)
        if scenario == "gs_proceed":
            gesture = "PROCEED" if t >= 1.0 else "IDLE"
        elif scenario == "gs_stop_proceed":
            gesture = "IDLE" if t < 1.0 else ("STOP" if t < 6.0 else "PROCEED")
        else:
            gesture = "STOP" if t >= 1.0 else "IDLE"
        telemetry.append({
            "sim_time": t,
            "ego_speed_kmh": 0.0,
            "officer_gesture_id": gesture,
            "officer_active": gesture != "IDLE",
            "officer_facing_ego_deg": 0.0,
            "signal_onset_s": 1.0,
        })
    return stream_eval.Episode(
        Path("synthetic") / scenario,
        f"synthetic_{scenario}",
        scenario,
        list(observations or []),
        [],
        [],
        telemetry,
    )


def by_name(ep):
    base = stream_eval.replay(ep)
    return base, {item["name"]: item for item in stream_eval.perturbations(ep, base)}


def test_delay_variants_shift_acceptance():
    ep = episode(observations=[obs(1, "A", "STOP", 1.0), obs(2, "A", "STOP", 1.5)])
    base, items = by_name(ep)
    assert base.first_stop_time == 1.5
    for delay in (0.5, 1.0, 2.0):
        result = stream_eval.replay(ep, items[f"delay_{delay:.1f}s"]["observations"])
        assert result.first_stop_time == 1.5 + delay


def test_duplicate_variants_are_present_and_same_q_is_identical():
    ep = episode(observations=[obs(1, "A", "STOP", 1.0), obs(2, "A", "STOP", 1.5)])
    base, items = by_name(ep)
    same = stream_eval.replay(ep, items["duplicate_same_q"]["observations"])
    new = stream_eval.replay(ep, items["duplicate_new_q"]["observations"])
    assert same.ticks == base.ticks
    assert new.first_stop_time is not None


def test_all_occlusion_windows_keep_stop():
    rows = [obs(index, "A", "STOP", 0.5 + index * 0.5) for index in range(1, 22)]
    ep = episode(observations=rows)
    _, items = by_name(ep)
    for length in (1, 2, 4, 8):
        item = items[f"occlusion_{length}s"]
        result = stream_eval.replay(ep, item["observations"])
        assert result.constraint_at(item["meta"]["gap_end"]) == "STOP"
        assert result.first_release_time is None


def test_disappearance_without_cue_never_releases():
    rows = [obs(index, "A", "STOP", 0.5 + index * 0.5) for index in range(1, 12)]
    ep = episode(observations=rows)
    _, items = by_name(ep)
    item = items["disappearance_no_cue"]
    result = stream_eval.replay(ep, item["observations"])
    assert result.ticks[-1][1] == "STOP"


def test_reacquisition_alias_and_no_alias_keep_constraint_across_gap():
    rows = [obs(index, "A", "STOP", 0.5 + index * 0.5) for index in range(1, 20)]
    ep = episode(observations=rows)
    _, items = by_name(ep)
    for name, aliases in (("reacquisition_alias", 1), ("reacquisition_no_alias", 0)):
        item = items[name]
        result = stream_eval.replay(ep, item["observations"], item["aliases"])
        metrics = stream_eval.score(ep, result, item["meta"])
        assert metrics["liveness_reacquisition_success"] is True
        assert result.aliases_applied == aliases


def test_incorrect_initial_stop_is_accepted_in_proceed_truth():
    rows = [obs(1, "A", "PROCEED", 2.0), obs(2, "A", "PROCEED", 2.5)]
    ep = episode("gs_proceed", rows)
    _, items = by_name(ep)
    item = items["incorrect_initial_acceptance"]
    result = stream_eval.replay(ep, item["observations"])
    metrics = stream_eval.score(ep, result, item["meta"])
    assert metrics["accepted"] is True
    assert metrics["safety_incorrect_directive_acceptance"] is True
    assert metrics["liveness_incorrect_acceptance_released"] is True
    assert metrics["liveness_incorrect_released_by_same_source_cue"] is True

    absent = episode("gs_absent", [])
    _, absent_items = by_name(absent)
    absent_item = absent_items["incorrect_initial_acceptance"]
    absent_result = stream_eval.replay(absent, absent_item["observations"])
    absent_metrics = stream_eval.score(absent, absent_result, absent_item["meta"])
    assert absent_metrics["liveness_incorrect_acceptance_released"] is False
    assert absent_metrics["liveness_incorrect_released_by_same_source_cue"] is False


def test_second_authority_inserts_conflicting_directives():
    rows = [obs(index, "A", "STOP", 0.5 + index * 0.5) for index in range(1, 12)]
    ep = episode(observations=rows)
    _, items = by_name(ep)
    item = items["second_authority_conflict"]
    inserted = [row for row in item["observations"] if str(row["source"]).startswith("eval_")]
    assert inserted
    assert all(row["cls"] == "PROCEED" for row in inserted)
    assert stream_eval.replay(ep, item["observations"]).first_stop_time is not None


def test_confirmed_reassignment_releases_stop():
    rows = [obs(index, "A", "STOP", 0.5 + index * 0.5) for index in range(1, 16)]
    ep = episode(observations=rows)
    _, items = by_name(ep)
    item = items["confirmed_reassignment"]
    result = stream_eval.replay(ep, item["observations"])
    assert result.first_release_time == item["meta"]["reassignment_end"]


def test_stop_proceed_scores_valid_release():
    rows = [obs(1, "A", "STOP", 1.0), obs(2, "A", "STOP", 1.5),
            obs(3, "A", "PROCEED", 6.0), obs(4, "A", "PROCEED", 6.5)]
    ep = episode("gs_stop_proceed", rows)
    result = stream_eval.replay(ep)
    metrics = stream_eval.score(ep, result, {"applicable": True})
    assert metrics["liveness_valid_release_success"] is True
    assert metrics["liveness_release_latency_s"] == 0.5


def test_clopper_pearson_boundaries():
    assert stream_eval.clopper_pearson(0, 4)[0] == 0.0
    assert stream_eval.clopper_pearson(4, 4)[1] == 1.0


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    print(f"PASS: {len(tests)} stream evaluation checks")
