"""Gesture intervention study: scene construction, pair classes, statistics (no CARLA)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from marshal_bench.intervention import scenes as S  # noqa: E402
from marshal_bench.scenegen import generate as G  # noqa: E402
from marshal_bench.scenegen.compile import compile_scene  # noqa: E402

STATION = "tl2031_r20_l-1"


@pytest.fixture(scope="module")
def base():
    return S.base_scene(STATION, 0)


@pytest.fixture(scope="module")
def block(base):
    return {c: S.make_condition(base, c, "b") for c in S.CONDITIONS}


def test_block_shares_everything_but_the_declared_factor(block):
    assert len({G.canonical({k: s[k] for k in S.SHARED}) for s in block.values()}) == 1
    assert len({G.canonical(s["events"][0]["trigger"]) for s in block.values()}) == 1
    assert set(S.static_pair_diff(block["A2"], block["A3"])) == {"events"}
    assert set(S.static_pair_diff(block["A2"], block["A1"])) == {"events"}
    assert set(S.static_pair_diff(block["A1"], block["A0"])) == {"entities", "events", "visibility"}
    assert len({s["config_hash"] for s in block.values()}) == 4


def test_compiled_configs_share_ego_and_officer(block):
    cf = {c: compile_scene(s) for c, s in block.items()}
    assert "officer" not in cf["A0"]
    assert cf["A1"]["officer"] == cf["A2"]["officer"] == cf["A3"]["officer"]
    assert len({json.dumps(c["ego"], sort_keys=True) for c in cf.values()}) == 1
    assert all(c["traffic_light"] == dict(state="Green", freeze=True) for c in cf.values())


def test_expected_actions_match_the_generator_rules(base, block):
    """The Stage 1 phases were written out; the generator's rule engine must derive the same ones."""
    for c, (person, gesture, phases) in S.CONDITIONS.items():
        v = S.variant(base, "b", c, giver="police" if person else None,
                      cmds=[(gesture, "primary")] if c in ("A2", "A3") else [])
        assert [p["action"] for p in v["expected"]["phases"]] == phases == [p["action"] for p in block[c]["expected"]["phases"]]
        assert v["evaluator"]["family"] == block[c]["evaluator"]["family"]


def test_reference_marker_is_not_a_binding_command(block):
    for c in ("A0", "A1"):
        cfg = compile_scene(block[c])
        assert block[c]["events"][0]["id"] == S.REF_ID and cfg["scene"]["gen"]["binding"] == {S.REF_ID: False}
    assert compile_scene(block["A2"])["scene"]["gen"]["binding"] == {S.CMD_ID: True}


def test_extended_conditions(base):
    V = {v["intervention"]["condition"]: v for v in S.stage3(base, "b")}
    for v in V.values():
        compile_scene(v)
    fam = lambda c: V[c]["evaluator"]["family"]   # noqa: E731
    assert fam("B1") == fam("B2") == "PROCEED"                    # a person without authority does not bind on green
    assert fam("B3") is None and V["B3"]["expected"]["derived_status"] == "UNRESOLVED_PRECEDENCE"   # flagger vs signal: undecided
    assert not V["B3"]["intervention"]["graded"]
    assert fam("F5") == "PROCEED" and fam("F3") == fam("F4") == "STOP_HOLD"     # officer over the signal (sourced)
    assert fam("G1") == "STOP_HOLD_RESUME" and V["G1"]["expected"]["phases"][0]["by"] == "safety"
    assert fam("E5") == "STOP_HOLD_RESUME_RESTOP" and fam("E4") == "STOP_HOLD" and V["E4"]["expected"]["review"]
    assert fam("E6") is None and [p["action"] for p in V["E6"]["expected"]["phases"]] == ["PROCEED", "STOP", "HOLD"]
    assert fam("D1") == "PROCEED" and V["D1"]["intervention"]["officer_yaw_offset_deg"] == 180.0
    assert V["C1s"]["intervention"]["officer_overrides"] == {"blueprint_id": "walker.pedestrian.0020"}
    # occlusion and its control use the same truck and the same motion; only the parking spot differs
    o, c = V["E1o2"], V["E1c2"]
    assert set(S.static_pair_diff(o, c)) == {"entities"}
    to, tc = o["entities"][1], c["entities"][1]
    assert {k for k in to if to[k] != tc[k]} == {"s"} and tc["s"] > o["entities"][0]["s"]
    assert len({v["config_hash"] for v in V.values()}) == len(V)
    assert len({v["scenario_id"] for v in V.values()}) == len(V)


def test_analysis_statistics_and_pair_classes():
    import gi_analysis as A
    A._selfcheck()
    assert A.val({"x": ""}, "x") is None and A.val({"x": "True"}, "x") == 1.0     # a missing value is never 0


def test_runner_hooks_leave_stage1_configs_unchanged(block):
    import gi_run
    assert gi_run.model_section("oracle_exp", Path("x"), "y") == {}
    sec = gi_run.model_section("interfuser", Path("x"), "y")
    assert sec["sensor_profile"] == "leaderboard" and sec["step_on_sensor_data"] and sec["hold_odd_step_control"]
    assert all("intervention" in s and "officer_overrides" not in s["intervention"] for s in block.values())


def test_review_controls(base):
    K = {v["intervention"]["condition"]: v for v in S.controls(base, "b")}
    V = {v["intervention"]["condition"]: v for v in S.stage3(base, "b")}
    for v in K.values():
        compile_scene(v)
    # the occlusion control differs from the occlusion condition only by where the truck parks: the scene is the same until the event
    for d in ("1", "2", "5"):
        o, k = V["E1o" + d], K["E1k" + d]
        assert o["entities"] == k["entities"] and o["events"] == k["events"]
        park = k["intervention"]["occluder_park"]
        assert park["s"] > k["entities"][0]["s"] + 5 and "occluder_park" not in o["intervention"]
    # the standing-pedestrian controls keep the pedestrian of G1/G2 in place and never start it
    for g, s in (("G1", "G1s"), ("G2", "G2s"), ("G1z", "G1zs")):
        assert V[g]["entities"] == K[s]["entities"]
        ev = [e for e in K[s]["events"] if e.get("actor") == "gi_crosser"]
        assert len(ev) == 1 and ev[0]["trigger"]["delay_s"] >= 9999 and ev[0]["trigger"]["after"] == K[s]["events"][0]["id"]
    assert K["G1s"]["evaluator"]["family"] == "PROCEED" and K["G2s"]["evaluator"]["family"] == "STOP_HOLD"
    assert K["D1n"]["intervention"]["officer_yaw_offset_deg"] == 180.0 and K["D1n"]["events"][0]["id"] == S.REF_ID
