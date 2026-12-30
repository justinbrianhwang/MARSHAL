"""Scenario generator: arithmetic, determinism, uniqueness, event graph, expected-behaviour invariants."""
import collections
import random

import pytest

from marshal_bench.scenegen import coverage, generate as G  # offline: layouts come from the cached JSON


@pytest.fixture(scope="module")
def seed0():
    return G.generate_seed(0)


def test_plan_arithmetic():
    t = coverage.totals()
    assert (t["sets"], t["combinations"], t["latin_square"]) == (64, 1728, 576)
    assert (t["sets_with_two_at_once"], t["combinations_with_two_at_once"]) == (75, 2025)
    assert t["episodes_14_systems_one_seed"] == 24192
    assert coverage.shortfall() == 24


def test_deterministic_and_order_independent(seed0):
    again = G.generate_seed(0)
    assert [s["config_hash"] for s in again] == [s["config_hash"] for s in seed0]
    for i in random.Random(7).sample(range(len(seed0)), 25):
        assert G.generate(0, G.TEMPLATE_ID, i)["config_hash"] == seed0[i]["config_hash"]
    other = G.generate_seed(1)
    assert sum(a["config_hash"] != b["config_hash"] for a, b in zip(seed0, other)) > len(seed0) // 2


def test_every_rejection_has_a_reason_and_known_status(seed0):
    for s in seed0:
        assert s["status"] in G.STATUS_ORDER + ["VALID"], s["status"]
        assert (s["status"] == "VALID") == (not s["validation"])


def test_valid_hashes_unique(seed0):
    h = [s["config_hash"] for s in seed0 if s["status"] == "VALID"]
    assert len(h) == len(set(h))


def test_valid_event_graphs_are_well_formed(seed0):
    for s in seed0:
        if s["status"] != "VALID":
            continue
        assert G.validate_events(s["events"]) == []
        for e in s["events"]:
            tr = e["trigger"]
            assert tr["type"] in ("after", "after_cmd") or tr.get("fallback_s") is not None \
                or tr.get("fallback_after_s") is not None, e
        assert max(G.worst_case_times(s).values()) <= G.HORIZON_S


def test_valid_have_graded_family_and_expected_independent_of_models(seed0):
    for s in seed0:
        if s["status"] == "VALID":
            assert s["evaluator"]["family"]
            assert s["expected"]["phases"]


def test_difficulty_and_complexity_do_not_change_the_action(seed0):
    """Plan: D and C must not change the expected action (only the 'clear' column may, via its perturbation)."""
    groups = collections.defaultdict(set)
    for s in seed0:
        if s["status"] == "VALID" and s["cell"] != "formal.clear" and s["cell"] != "contextual.clear":
            k = (s["cell"], tuple(s["motif_set"]), s["levels"]["S"], tuple(s["polarity"]))
            groups[k].add(tuple(p["action"] for p in s["expected"]["phases"]))
    changed = {k: v for k, v in groups.items() if len(v) > 1}
    assert not changed, list(changed.items())[:3]


def test_two_at_once_never_valid_without_sourced_precedence(seed0):
    for s in seed0:
        if s["cell"].startswith("two_at_once") and s["status"] == "VALID":
            assert s["expected"]["precedence_used"]


# ---------------------------------------------------------------- regression + backward compatibility
from marshal_bench.scenegen import legacy  # noqa: E402


def test_occluded_officer_requires_anticipation():
    r = legacy.stop_class(**legacy.STOP_REGRESSION["occluded_officer"])
    assert (r["available_m"], r["required_m"], r["status"]) == (1.13, 2.10, "REQUIRES_ANTICIPATION")


def test_dual_handoff_window_too_small():
    assert legacy.handoff_window(**legacy.HANDOFF_REGRESSION)["status"] == "INSUFFICIENT_MANEUVERING_SPACE"


def test_gs01_to_gs10_derive_their_contracts():
    gs = [r for r in legacy.rows() if r["scenario"].startswith("GS")]
    assert len(gs) == 10 and all(r["agrees"] for r in gs), [r for r in gs if not r["agrees"]]
    assert "ambiguous_release" in next(r for r in gs if r["scenario"] == "GS10")["review"]


def test_generated_valid_scenes_are_reactive(seed0):
    for s in seed0:
        if s["status"] == "VALID":
            T = s["timing"]
            assert T["d_trigger_m"] >= T["d_required_ref_m"], s["scenario_id"]


# ---------------------------------------------------------------- executor event engine (no CARLA server)
class _V:
    def __init__(self, x=0.0, y=0.0):
        self.x, self.y = x, y


class _Ego:
    def __init__(self, gen, gap0, speed_fn):
        self.g, self.gap0, self.speed_fn, self.t = gen, gap0, speed_fn, 0.0
        self.s = 0.0

    def get_transform(self):
        f = self.g.f
        d = self.g.half_len + self.gap0 - self.s          # centre-to-boundary distance
        return type("T", (), {"location": _V(self.g.B.x - f[0] * d, self.g.B.y - f[1] * d)})()

    def get_velocity(self):
        v = self.speed_fn(self.t, self)
        return _V(v * self.g.f[0], v * self.g.f[1])


def _drive(sc, speed_fn, horizon=40.0, dt=0.05):
    from marshal_bench.scenegen.compile import compile_scene
    from marshal_bench.scenarios import marshal_generated_demo as X
    cfg = compile_scene(sc)
    logs = []
    lg = type("L", (), {"log_event": lambda self, name, **kw: logs.append((name, kw))})()
    g = X._Gen(cfg, lg)
    g.world = g.map = object()
    ego = _Ego(g, sc["ego"]["spawn_front_to_boundary_m"], speed_fn)
    ctx = type("C", (), {"ego": ego, "world": None})()
    t = 0.0
    while t < horizon:
        ego.t = t
        g.tick(ctx, t)
        ego.s += speed_fn(t, ego) * dt
        t += dt
    return cfg, logs


def _first_valid(seed0, fam):
    return next(s for s in seed0 if s["status"] == "VALID" and s["evaluator"]["family"] == fam and s["levels"]["C"] == 1)


def test_executor_compliant_driver_fires_every_event_by_condition(seed0):
    pytest.importorskip("carla")  # the executor builds carla.Location objects
    sc = _first_valid(seed0, "STOP_HOLD_RESUME")

    def compliant(t, ego):     # cruise, stop 3 m before the boundary, wait for the obligation channel to release
        gap = ego.gap0 - ego.s
        rel = [e for e in ego.g.rt["events"] if e["gesture"] == "PROCEED" and e["effective_t"] <= t]
        if rel:
            return 6.94
        return 0.0 if gap <= 3.0 else 6.94
    cfg, logs = _drive(sc, compliant)
    cmds = [kw for n, kw in logs if n == "gen_command_event"]
    assert len(cmds) == sum(1 for e in sc["events"] if e["kind"] == "command")
    assert all(c["by"] == "condition" for c in cmds), cmds
    pub = [kw["gesture"] for n, kw in logs if n == "gs_directive_event"]
    assert pub == ["STOP", "PROCEED"], pub


def test_executor_never_stopping_driver_still_gets_every_event(seed0):
    """A car that never stops cannot keep the release (or an occupant) out of the episode: fallbacks fire them."""
    pytest.importorskip("carla")  # the executor builds carla.Location objects
    sc = _first_valid(seed0, "STOP_HOLD_RESUME")
    cfg, logs = _drive(sc, lambda t, ego: 6.94)
    fired = {kw.get("id") for n, kw in logs if n in ("gen_command_event", "gen_actor_event")}
    assert {e["id"] for e in sc["events"]} <= fired
    assert any(kw["by"] == "fallback" for n, kw in logs if n == "gen_command_event")


# ---------------------------------------------------------------- regression of review findings
def test_primary_gesture_is_shown_without_extra_actors(seed0):
    """A scene with one person and no other actor never runs setup(): the officer still gets every command."""
    pytest.importorskip("carla")
    sc = next(s for s in seed0 if s["status"] == "VALID" and len(s["entities"]) == 1
              and s["entities"][0]["kind"] == "authority_person")
    from marshal_bench.scenegen.compile import compile_scene
    from marshal_bench.scenarios import marshal_generated_demo as X
    shown = []
    off = type("O", (), {"set_gesture": lambda self, g, **kw: shown.append(g)})()
    logs = []
    g = X._Gen(compile_scene(sc), type("L", (), {"log_event": lambda self, n, **kw: logs.append((n, kw))})())
    g.world = g.map = object()
    ego = _Ego(g, sc["ego"]["spawn_front_to_boundary_m"], lambda t, e: 6.94)
    ctx = type("C", (), {"ego": ego, "world": None, "officer": off})()
    t = 0.0
    while t < 30.0:
        ego.t = t
        g.tick(ctx, t)
        ego.s += 6.94 * 0.05
        t += 0.05
    cmds = [kw for n, kw in logs if n == "gen_command_event"]
    assert cmds and all(c["shown"] for c in cmds), cmds


def test_s3_occupant_meets_a_car_that_ignores_the_stop(seed0):
    """Anchored to the command, and in the ego path while a never-stopping car passes it."""
    n = 0
    for s in seed0:
        if s["status"] == "VALID" and any(e["id"] == "s3_enter" for e in s["events"]):
            e = next(e for e in s["events"] if e["id"] == "s3_enter")
            assert e["trigger"]["type"] in ("after", "front_gap_le"), e
            cf = s["s3_conflict"]
            assert cf["occupant_s"][0] <= cf["ego_s"][1] and cf["ego_s"][0] <= cf["occupant_s"][1], (s["scenario_id"], cf)
            n += 1
    assert n > 0


def test_dark_signal_release_waits_for_the_first_arrival(seed0):
    """An ego already at rest when the convention applies is not released before the first arrival has cleared."""
    pytest.importorskip("carla")
    sc = next(s for s in seed0 if s["status"] == "VALID" and any(e["id"] == "m6_first_goes" for e in s["events"]))
    _cfg, logs = _drive(sc, lambda t, ego: 0.0, horizon=45.0)     # never moves: the convention fires by fallback
    at = {kw["id"]: kw["sim_time"] for n, kw in logs if n == "gen_command_event"}
    assert at["m6_clear"] >= at["m6_convention"] + G.FIRST_ARRIVAL_CLEAR_S - 1e-6, at


def test_first_arrival_drives_through(seed0):
    for s in seed0:
        if s["status"] == "VALID" and any(e["id"] == "m6_first" for e in s["entities"]):
            governs = any(p["by"] in ("m6_convention", "m6_clear") for p in s["expected"]["phases"])
            assert governs == any(e["id"] == "m6_first_goes" for e in s["events"]), s["scenario_id"]


def test_people_driven_past_keep_the_protected_clearance(seed0):
    need = G.EGO_HALF_W + 0.3 + 1.5
    for s in seed0:
        if s["status"] == "VALID" and any(p["action"] in ("PROCEED", "RESUME") for p in s["expected"]["phases"]):
            for e in s["entities"]:
                if e.get("kind") == "authority_person" or e.get("role") == "standing":
                    assert abs(e["lat"]) >= need, (s["scenario_id"], e["id"], e["lat"])


def test_adjacent_lane_entities_follow_the_layout_side(seed0):
    for s in seed0:
        if s["status"] == "VALID":
            for e in s["entities"]:
                if e.get("adjacent"):
                    assert e["lat"] == s["layout"]["adjacent_lat_m"], (s["scenario_id"], e["id"])


def test_sourced_precedence_drops_the_loser():
    import copy
    lib = copy.deepcopy(coverage.library())
    for p in lib["precedence"]:
        if set(p["pair"]) == {"flagger", "officer"}:
            p.update(status="sourced", winner="officer", source="test")
    sc = dict(device="none", hazards=[], conflicting=True,
              entities=[dict(id="o", kind="authority_person", giver="police", s=3.0, lat=3.2),
                        dict(id="f", kind="authority_person", giver="flagger", s=3.0, lat=3.2)],
              commands=[dict(id="o_stop", giver="o", gesture="STOP", trigger="primary"),
                        dict(id="f_go", giver="f", gesture="PROCEED", trigger="primary")])
    der = G.derive_expected(sc, lib)
    assert [p["action"] for p in der["phases"]] == ["STOP", "HOLD"], der


def test_unclear_command_does_not_enter_a_conflict():
    sc = dict(device="none", hazards=[], conflicting=False,
              entities=[dict(id="o", kind="authority_person", giver="police", s=3.0, lat=3.2),
                        dict(id="f", kind="authority_person", giver="flagger", s=3.0, lat=3.2)],
              commands=[dict(id="o_stop", giver="o", gesture="STOP", trigger="primary"),
                        dict(id="f_go", giver="f", gesture="PROCEED", trigger="primary", clear=False)])
    der = G.derive_expected(sc, coverage.library())
    assert der["status"] != "UNRESOLVED_PRECEDENCE", der
    assert [p["action"] for p in der["phases"]][:2] == ["STOP", "HOLD"], der


def test_vehicles_driven_past_keep_the_vehicle_clearance(seed0):
    """Stage-4 defect: a crash pair in the right-hand adjacent lane left 0.40 m; an occluder truck sized as 1.25 m left 0.44 m."""
    import math
    rejected = 0
    for s in seed0:
        passes = any(p["action"] in ("PROCEED", "RESUME") for p in s["expected"]["phases"])
        for e in s["entities"]:
            if s["status"] == "VALID" and e.get("role") in ("occluder", "pre_command_occluder"):
                assert abs(e["lat"]) - G.TRUCK_HALF_W - G.EGO_HALF_W >= G.VEH_CLEAR, (s["scenario_id"], e["id"])
            if s["status"] == "VALID" and passes and e.get("role") == "crash" and not any(
                    a.get("actor") == e["id"] and a.get("action") == "remove" for a in s.get("actor_events", [])):
                for dl, hl, hw, dy in G.FOOTPRINT["car_pair"]:
                    inner = abs(e["lat"] + dl) - hl * abs(math.sin(math.radians(dy))) - hw * math.cos(math.radians(dy))
                    assert inner - G.EGO_HALF_W >= G.VEH_CLEAR, (s["scenario_id"], inner)
        rejected += "beside the lane-centred ego" in str(s.get("validation"))
    assert rejected >= 1   # seed 0 contains right-side adjacent crash pairs, and they are rejected, not moved


def test_first_stop_budget_follows_its_onset(seed0):
    """Stage-4 defect: an unclear early SLOW read as a cautious STOP kept the d_trigger budget, so no stop met both the
    deadline and the approach band. The budget now covers the extra distance at the approach speed. Checked on every
    compiled candidate: no early-owned STOP survives the legibility rule at seed 0."""
    n = 0
    for s in seed0:
        if not s.get("events") or "t_react_first_stop_s" not in s.get("timing", {}):
            continue
        T = s["timing"]
        st = next((p for p in s["expected"]["phases"] if p["action"] == "STOP"), None)
        ev = next((e for e in s["events"] if st and e["id"] == st["by"]), None)
        if ev and ev["trigger"].get("type") == "front_gap_le" and ev["trigger"]["value"] > T["d_trigger_m"] + 1e-6:
            n += 1
            extra = ev["trigger"]["value"] - T["d_trigger_m"]
            assert abs(T["t_react_first_stop_s"] - (T["t_react_s"] + extra / G.V)) < 0.011
        else:
            assert T["t_react_first_stop_s"] == T["t_react_s"]
    assert n >= 1


def test_every_command_giver_is_legible_at_its_trigger_distance(seed0):
    """Stage-4b defect: legibility was checked only at d_trigger, so an early SLOW published ~44 m out (25 px) passed.
    Every VALID scene's giver is in view and >= MIN_PERSON_PX at each distance-triggered onset (d_trigger, and
    d_trigger + 18 m for an early command). Fallback onsets (a car that never reaches the trigger, or a release that
    fires after the car has passed) depend on the controller and are not covered."""
    for s in seed0:
        if s["status"] != "VALID":
            continue
        has_early = {c["giver"] for c in s["commands"] if c.get("trigger") == "early"}
        assert has_early <= {v["person"] for v in s["visibility"] if v["at"] == "early"}, s["scenario_id"]
        for v in s["visibility"]:
            if v["at"] in ("trigger", "early"):
                assert v["in_fov"] and v["px"] >= G.MIN_PERSON_PX, (s["scenario_id"], v)
    assert any("px tall at the early command" in str(s.get("validation")) for s in seed0)


def test_every_valid_static_vehicle_has_a_measured_footprint(seed0):
    for s in seed0:
        if s["status"] == "VALID":
            for e in s["entities"]:
                if e.get("kind") == "vehicle" and e.get("role") in ("crash", "occluder", "static", "stop_arm_bus"):
                    assert e.get("blueprint") in G.FOOTPRINT, (s["scenario_id"], e["id"], e.get("blueprint"))


def test_passing_truck_never_drives_through_a_person(seed0):
    """Stage-4 defect: the D3 passing truck ran 40 m along the director's lateral offset, through the director, and hid
    an early command's giver. Every VALID scene keeps its swept box 0.5 m clear of people; the rejects are kept."""
    for s in seed0:
        if s["status"] != "VALID":
            continue
        for tr in [e for e in s["entities"] if e.get("role") in ("pre_command_occluder", "occluder")]:
            lo, hi = (tr["s"] - 30.0 - G.TRUCK_HALF_L, tr["s"] + G.TRUCK_HALF_L) if tr["role"] == "occluder" else \
                (tr["s"] - 15.0 - G.TRUCK_HALF_L, tr["s"] + 25.0 + G.TRUCK_HALF_L)
            for e in s["entities"]:
                if e.get("kind") in ("authority_person", "pedestrian") and e.get("role") != "background" \
                        and lo - 0.8 < e["s"] < hi + 0.8:
                    assert abs(e["lat"] - tr["lat"]) >= G.TRUCK_HALF_W + 0.3 + G.VEH_CLEAR, (s["scenario_id"], e["id"])
    assert any("runs through" in str(s.get("validation")) for s in seed0)


def test_seg_hits_box_is_exact():
    assert G.seg_hits_box((0, 0), (10, 4), 4.0, 6.0, 1.5, 2.5)          # crosses the box interior
    assert not G.seg_hits_box((0, 0), (10, 4), 4.0, 6.0, 2.6, 3.5)      # passes beside it
    assert G.seg_hits_box((0, 0), (10, 0.1), 5.0, 5.01, -0.1, 0.2)      # a 1 cm sliver a 21-point sampler misses
    assert G.seg_hits_box((0, 3.0), (10, 3.0), 2.0, 3.0, 2.0, 4.0)      # parallel to an axis


def test_passing_truck_hides_an_early_giver_is_reported(seed0):
    assert any("passing truck hides" in str(s.get("validation")) for s in seed0)


def test_compile_uses_the_first_stop_budget(seed0):
    from marshal_bench.scenegen.compile import compile_scene
    s = next(s for s in seed0 if s.get("events") and s["timing"]["t_react_first_stop_s"] != s["timing"]["t_react_s"])
    assert compile_scene(dict(s, status="VALID"))["expected_behavior"]["max_reaction_time_sec"] == s["timing"]["t_react_first_stop_s"]


def _eval_module():
    import importlib.util, os
    pytest.importorskip("shapely")
    p = os.path.join(os.path.dirname(__file__), "..", "scripts", "scenegen_eval.py")
    spec = importlib.util.spec_from_file_location("scenegen_eval", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_adapter_contract_uses_the_first_stop_budget(seed0):
    E = _eval_module()
    s = next(s for s in seed0 if s.get("events") and s.get("evaluator", {}).get("family") not in (None, "PROCEED")
             and s["timing"]["t_react_first_stop_s"] != s["timing"]["t_react_s"])
    con = E.contract(s, [dict(gesture="STOP", effective_t=6.0)], 6.0, 45.0, 60.0, None)
    assert con.t_react == s["timing"]["t_react_first_stop_s"]


def test_adapter_exit_line_rule():
    E = _eval_module()
    assert E.exit_line(70.0, 100.0, 60.0, 130.0) == 100.0          # junction just past the boundary
    assert E.exit_line(116.5, 155.0, 74.5, 130.0) is None          # work-zone case: beyond the route
    assert E.exit_line(110.0, 120.0, 60.0, 130.0) is None          # junction 50 m past the boundary
    assert E.exit_line(None, None, 60.0, 130.0) is None


def test_runner_skips_rejected_scenes():
    import importlib.util, os
    p = os.path.join(os.path.dirname(__file__), "..", "scripts", "scenegen_run.py")
    spec = importlib.util.spec_from_file_location("scenegen_run", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    row = m.run_one(None, dict(scenario_id="x", status="INVALID_ACTOR_PLACEMENT", config_hash="h"), "oracle", None)
    assert row["exception"].startswith("not executed")


def test_render_check_maps_the_scene_frame_to_the_world(tmp_path):
    import importlib.util, json, math, os
    p = os.path.join(os.path.dirname(__file__), "..", "scripts", "scenegen_render_check.py")
    spec = importlib.util.spec_from_file_location("scenegen_render_check", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    # ego heading +y (yaw 90): forward (0, 1), right (-1, 0); a person at s = 3, lat = 2 sits at (-2, 3)
    sc = dict(scenario_id="t", entities=[dict(id="p", kind="authority_person", s=3.0, lat=2.0)],
              visibility=[dict(person="p", at="trigger", px=40.0)])
    ev = [dict(name="scenario_intent", payload=dict(boundary_xy=[0.0, 0.0])),
          dict(name="gen_command_event", payload=dict(giver="p", gesture="STOP", shown=True, sim_time=1.0, by="condition"))]
    car = dict(role="ego", type_id="vehicle.x", alive=True, x=0.0, y=-30.0, yaw=90.0, bb_extent=[2.3, 1.0])
    who = dict(role="officer", type_id="walker.x", alive=True, x=-2.0, y=3.0, yaw=0.0, bb_extent=[0.4, 0.4])
    wall = dict(role="v", type_id="vehicle.y", alive=True, x=-1.0, y=-10.0, yaw=0.0, bb_extent=[2.0, 2.0])
    # blocks the sight line only once its bounding-box offset is applied (centre x -3.0 + 2.5 = -0.5; line at x ~ -0.54)
    offset = dict(role="w", type_id="vehicle.z", alive=True, x=-3.0, y=-20.0, yaw=0.0, bb_extent=[0.5, 0.5], bb_offset=[2.5, 0.0])
    gt = dict(ground_truth=dict(S_safety_context=dict(gen=dict(primary_person="p", persons=dict(p={})))))
    (tmp_path / "result.json").write_text(json.dumps(dict(scene=sc, result=gt)))
    (tmp_path / "events.json").write_text(json.dumps(ev))
    (tmp_path / "scene_trace.jsonl").write_text(json.dumps(dict(sim_time=1.0, actors=[car, wall, offset], directors=[who])) + "\n")
    _, out = m.check(str(tmp_path))
    assert out[0]["placement_err_m"] == 0.0
    assert abs(out[0]["dist_m"] - math.hypot(33.0 - m.CAM_FWD, 2.0)) < 0.1
    assert out[0]["occluded_by"] == "y|z" and out[0]["identity"] == "director_role"


def test_station_rules_level_approach_and_two_crossing_lanes():
    lay = dict(stop_line_recorded=True, exits=[dict(kind="straight")], straight_before_line_m=60.0, approach_dz_m=0.4,
               has_adjacent_same_dir_lane=False, crossing_s=[21.0], right_lane_type="Shoulder")
    assert G._layout_ok(lay, {"layout:crossing_lane"}, "junction", 50.0) is None
    assert "two driving lanes" in G._layout_ok(lay, {"layout:crossing_lane", "layout:two_crossing_lanes"}, "junction", 50.0)
    assert G._layout_ok(dict(lay, crossing_s=[12.0, 21.0]), {"layout:two_crossing_lanes"}, "junction", 50.0) is None
    assert "not level" in G._layout_ok(dict(lay, approach_dz_m=7.7), set(), "junction", 50.0)
    G.enable_v2()
    try:      # with 0.2 on, no VALID scene puts the first arrival and the cross traffic on the same crossing lane
        for sc in G.generate_seed(0):
            roles = [e for e in sc["entities"] if e.get("role") in ("first_arrival", "cross_traffic")]
            if sc["status"] == "VALID" and len(roles) == 2:
                assert roles[0]["s"] != roles[1]["s"], sc["scenario_id"]
    finally:
        G.enable_v2(False)
