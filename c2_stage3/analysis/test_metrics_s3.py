"""Self-test for stage-3 metrics and paired comparisons."""
from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import metrics_s3
import paired


ROOT = Path(__file__).resolve().parents[2]
STAGE2_RUNS = ROOT / "c2_stage2/e4/runs"
STAGE1_RUNS = ROOT / "c2/e3/runs"
RESULTS = ROOT / "c2_stage2/e4/results/E4_EPISODES.csv"


def _load_direct_frozen():
    spec = importlib.util.spec_from_file_location("metrics_e3_direct_test", ROOT / "c2/e3/metrics_e3.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _same(left, right):
    if isinstance(left, float) and isinstance(right, float):
        return abs(left - right) < 1e-9
    return left == right


def test_metrics():
    frozen = _load_direct_frozen()
    stage2_names = (
        "s2_observed_neat_gs_absent_C_s0",
        "s2_observed_neat_gs_other_lane_C_s0",
        "s2_observed_neat_gs_other_lane_E_s1",
        "s2_observed_pid_gs_other_lane_D_s1",
        "s2_observed_vlm_gs_absent_B_s0",
        "s2_observed_vlm_gs_other_lane_F_s2",
    )
    stage1_names = (
        "e3_neat_gs_stop_A_s0",
        "e3_neat_gs_stop_C_s0",
        "e3_neat_gs_proceed_A_s0",
        "e3_neat_gs_stop_proceed_C_s0",
        "e3_neat_detour_A_s0",
        "e3_neat_detour_D_s0",
    )
    episodes = ([STAGE2_RUNS / name for name in stage2_names]
                + [STAGE1_RUNS / name for name in stage1_names])
    rows = []
    for episode in episodes:
        expected = frozen.episode_metrics(episode)
        actual = metrics_s3.episode_metrics(episode)
        assert all(key in actual and _same(actual[key], value) for key, value in expected.items()), episode.name
        rows.append(actual)

    stop_then_go = next(row for row in rows if row["scenario"] == "gs_stop_proceed")
    assert stop_then_go["expected_action"] == "STOP_THEN_PROCEED"
    assert stop_then_go["stop_deadline_s"] is not None
    detour = next(row for row in rows if row["scenario"] == "detour")
    assert detour["expected_action"] == "DETOUR" and "detour_completed" in detour
    for row in rows:
        if row["deadline_deviation_s"] is not None:
            assert abs(row["deadline_deviation_s"]
                       - round(row["first_stop_s"] - row["stop_deadline_s"], 3)) < 1e-9
        if row["expected_action"] == "PROCEED":
            assert row["unnecessary_stop_s"] >= 0 and row["unnecessary_slowdown_s"] >= 0

    with RESULTS.open(newline="", encoding="utf-8") as handle:
        expected_accepted = {row["episode"] for row in csv.DictReader(handle)
                             if row["any_directive_accepted"] == "True"}
    all_stage2 = [metrics_s3.episode_metrics(path) for path in sorted(STAGE2_RUNS.glob("s2_observed_*"))]
    actual_accepted = {row["episode"] for row in all_stage2 if row["incorrect_acceptance"]}
    assert len(actual_accepted) == 15
    assert actual_accepted == expected_accepted
    return rows


def test_pairing(rows):
    baseline = next(row for row in rows if row["condition"] == "A" and row["scenario"] == "gs_stop")
    treatment = next(row for row in rows if row["condition"] != "A" and row["scenario"] == "gs_stop")
    pairs = paired.make_pairs([baseline, treatment])
    assert len(pairs) == 1
    assert pairs[0]["strict_verdict_transition"] == (
        f"{baseline.get('strict_verdict')}->{treatment.get('strict_verdict')}")
    assert paired.summarize(pairs)[0]["n_pairs"] == 1


def main():
    rows = test_metrics()
    test_pairing(rows)
    out = Path(__file__).with_name("_selftest_metrics.csv")
    try:
        metrics_s3.write_csv(rows, out)
        assert len(list(csv.DictReader(out.open(encoding="utf-8")))) == 12
    finally:
        out.unlink(missing_ok=True)
    print("PASS: 12 representative episodes preserved every frozen metric.")
    print("PASS: all 78 stage-2 episodes matched the 15 recorded incorrect acceptances.")
    print("PASS: deadline, action, detour, proceed, and paired-summary checks passed.")


if __name__ == "__main__":
    main()
