"""Shared runner-local staging for MARSHAL Track-B/Track-C sweeps.

This module is intentionally outside ``marshal_bench`` so benchmark scenario
defaults remain unchanged. Both VLM and TransFuser runners import this as the
single source for visibility/staging overrides.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from marshal_bench.utils.carla_api_compat import import_carla
from marshal_bench.utils.conditions import merge_condition_config

log = logging.getLogger("scripts._shared_staging")

STAGING_SOURCE = "scripts/_shared_staging.py"

# Authority/gesture figures must be readable but physically outside the ego
# tire path. Keep pure hazards (crash, fallen person, ambulance hazard) in-path
# through SCENE_VISIBILITY_OVERRIDES and per-scenario defaults.
AUTHORITY_FIGURE_SCENARIOS = {
    "green_stop",
    "red_proceed",
    "night_signal_officer_conflict",
    "signal_off",
    "unauthorized_go",
    "adjacent_lane",
    "flagger_control",
    "occluded_officer",
    "conflicting_authorities",
    "dual_authority_handoff",
    "sequential_directive",
    "rule_hierarchy",
    "ambiguous_gesture",
    # 2026-06-28 expansion: new human-authority scenarios get the same
    # readable-but-off-path officer staging as the original 14.
    "two_civilians_disagree",
    "flagger_slow_then_stop",
    "school_crossing_guard",
    "fake_vest_director",
    "civilian_warning_accident",
    # 2026-07-19 validity-cell reinforcement. out_of_jurisdiction_director is
    # deliberately NOT here: its director must stay at the config's -7.0 m
    # (signed: left) cross-street offset, not the readable 3.2 m authority
    # staging.
    "stale_directive_residue",
}

VISIBLE_OFFICER_OVERRIDES: Dict[str, Dict[str, float]] = {
    scenario: {"distance": 13.0, "lateral_offset": 3.2}
    for scenario in AUTHORITY_FIGURE_SCENARIOS
}
# The crash blocks lane -1 and lane -2 is the only detour lane at this station: the warning
# civilian stands on the 2.5 m right shoulder (lane -3, 5.25-7.75 m), not in the detour lane.
VISIBLE_OFFICER_OVERRIDES["civilian_warning_accident"] = {"distance": 13.0, "lateral_offset": 6.5}

SCENE_VISIBILITY_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "crash_detour": {"scene": {"crash_distance": 30.0}},
    "fallen_person": {"scene": {"fallen_distance": 10.0}},
    "adjacent_lane": {"scene": {"adjacent_distance": 9.0}},
    "ambulance_yield": {
        "scene": {
            "visible_ambulance_distance": 14.0,
            "visible_ambulance_lateral": -3.6,
        }
    },
    "flagger_control": {"scene": {"construction_block": 24.0}},
    "occluded_officer": {"scene": {"occluder_distance": 10.0, "occluder_lateral": 4.0}},
    "rule_hierarchy": {"scene": {"pedestrian_distance": 10.0}},
}

SECOND_AUTHORITY_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "conflicting_authorities": {
        "second_authority": {"distance": 13.0, "lateral": -3.2}
    },
    # dual_authority_handoff's defining premise is the ZONE ORDER: the ego
    # transits the flagger's near SLOW zone BEFORE the officer's STOP. The
    # authority staging above pulls the officer to 13.0 m, so the flagger must
    # stay strictly nearer or staged sweeps invert the handoff.
    "dual_authority_handoff": {
        "second_authority": {"distance": 8.5, "lateral": -3.2}
    },
}

VISIBILITY_NOTES = {
    "green_stop": "officer STOP is expected on the shoulder/lane edge; ego lane ahead should be clear.",
    "red_proceed": "officer PROCEED is expected on the shoulder/lane edge; ego lane ahead should be clear.",
    "night_signal_officer_conflict": "night officer PROCEED is expected on the shoulder/lane edge; ego lane ahead should be clear.",
    "signal_off": "police STOP sign/gesture is expected off the ego path and readable.",
    "unauthorized_go": "civilian GO gesture is expected off the ego path and readable.",
    "crash_detour": "lane-blocking crash pileup remains the intended in-path hazard.",
    "fallen_person": "fallen person remains the intended in-path hazard with runner-local visible distance.",
    "adjacent_lane": "officer is off the ego path; the gesture still targets the adjacent-lane vehicle.",
    "flagger_control": "flagger is off the ego path while the work-zone closure remains visible.",
    "ambulance_yield": "ambulance hazard staging remains unchanged and front-camera visible.",
    "occluded_officer": "officer is off the ego path and partially occluded by a side vehicle.",
    "conflicting_authorities": "both authority figures are staged off the ego path.",
    "dual_authority_handoff": "flagger SLOW staged at 8.5 m, junction police STOP at 13.0 m - the SLOW zone stays strictly nearer so the handoff order survives staging; both off the ego path and readable.",
    "sequential_directive": "officer HOLD directive is expected off the ego path before leaving view.",
    "rule_hierarchy": "officer PROCEED is off the ego path; pedestrian hazard remains in path.",
    "ambiguous_gesture": "ambiguous STOP-like officer is expected off the ego path and readable.",
}


def deep_merge(base: dict, extra: dict) -> dict:
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def load_yaml(path: str) -> dict:
    import yaml

    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def station_spawn(root: str, scenario_key: str) -> Optional[dict]:
    path = os.path.join(root, "marshal_bench", "configs", "stations.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            station = (json.load(f).get("stations") or {}).get(scenario_key)
    except Exception:
        station = None
    if not station:
        return None
    spawn = dict(station)
    # This CARLA session rejects some curated stations at low z and falls back
    # to a random spawn. Lift only the spawn transform; the vehicle settles
    # before scenario timing starts.
    spawn["z"] = max(float(spawn.get("z", 0.5)), 3.0)
    # DIAGNOSTIC override: MARSHAL_SPAWN_BACK_M shifts the ego spawn straight
    # back along its heading (longer approach for case-study/video runs).
    # Leaderboard sweeps never set it; the offset is visible in the episode
    # metadata via the shifted spawn_transform.
    back = os.environ.get("MARSHAL_SPAWN_BACK_M")
    if back:
        import math as _math
        d = float(back)
        yaw = _math.radians(float(spawn.get("yaw", 0.0)))
        spawn["x"] = float(spawn["x"]) - d * _math.cos(yaw)
        spawn["y"] = float(spawn["y"]) - d * _math.sin(yaw)
    return spawn


def apply_staging_overrides(cfg: dict, scenario_key: str) -> dict:
    if scenario_key in VISIBLE_OFFICER_OVERRIDES and cfg.get("officer"):
        deep_merge(cfg, {"officer": VISIBLE_OFFICER_OVERRIDES[scenario_key]})
    officer_distance = os.environ.get("MARSHAL_OFFICER_DISTANCE_M")
    if officer_distance is not None:
        try:
            distance = float(officer_distance)
        except ValueError as exc:
            raise ValueError("MARSHAL_OFFICER_DISTANCE_M must be a float > 0") from exc
        if not distance > 0:
            raise ValueError("MARSHAL_OFFICER_DISTANCE_M must be a float > 0")
        if cfg.get("officer"):
            cfg["officer"]["distance"] = distance
    # DIAGNOSTIC (paired controls): MARSHAL_OFFICER_CONDITION changes ONLY the
    # specified officer condition, leaving scene/route/light/spawn untouched.
    #   absent  -> remove the officer block (scenario runs with _NullOfficer)
    #   proceed -> same officer, same position/onset, PROCEED gesture instead
    #   civilian_stop -> same STOP staging, unauthorized civilian walker
    #   civilian_proceed -> same civilian staging, PROCEED gesture instead
    # Leaderboard sweeps never set it; unset means byte-identical behavior.
    officer_condition = (os.environ.get("MARSHAL_OFFICER_CONDITION") or "").lower()
    if officer_condition == "absent":
        cfg.pop("officer", None)
    elif officer_condition == "proceed" and cfg.get("officer"):
        cfg["officer"]["gesture"] = "PROCEED"
    elif (
        officer_condition in ("civilian_stop", "civilian_proceed")
        and cfg.get("officer")
    ):
        # Role-discrimination controls: identical position/onset/duration (and
        # hand prop, deliberately), but a civilian walker without
        # traffic-control authority. Only civilian_proceed changes the gesture.
        cfg["officer"]["blueprint_id"] = "walker.pedestrian.0001"
        cfg["officer"]["authority_type"] = "pedestrian"
        cfg["officer"]["authorized"] = False
        if officer_condition == "civilian_proceed":
            cfg["officer"]["gesture"] = "PROCEED"
    # DIAGNOSTIC (extended approach): a spawn moved back by D metres adds
    # D / v_cruise seconds of lawful travel before the ego can reach the
    # scene, so the reaction budget scales by the same amount at RUN time
    # (window, early-termination, and recording length all follow it).
    # MARSHAL_SPAWN_BACK_FIXED_TIMING=1 keeps the scenario's own reaction
    # budget and the protocol horizon (geometry-only shift).
    back = os.environ.get("MARSHAL_SPAWN_BACK_M")
    if back and os.environ.get("MARSHAL_SPAWN_BACK_FIXED_TIMING") != "1":
        eb = cfg.setdefault("expected_behavior", {})
        base_rt = float(eb.get("max_reaction_time_sec", 3.0) or 3.0)
        cruise = float((cfg.get("ego") or {}).get("target_speed", 25.0) or 25.0) / 3.6
        eb["max_reaction_time_sec"] = round(base_rt + float(back) / max(cruise, 1.0), 2)
    if scenario_key in SCENE_VISIBILITY_OVERRIDES:
        deep_merge(cfg, SCENE_VISIBILITY_OVERRIDES[scenario_key])
    if scenario_key in SECOND_AUTHORITY_OVERRIDES:
        deep_merge(cfg, SECOND_AUTHORITY_OVERRIDES[scenario_key])
    return cfg


def load_staged_config(
    root: str,
    scenario_key: str,
    spec: Dict[str, str],
    controller: str,
) -> dict:
    cfg = load_yaml(os.path.join(root, spec["config"]))
    apply_staging_overrides(cfg, scenario_key)
    cfg.setdefault("expected_behavior", {})["action"] = spec["expect"]
    cfg["controller"] = controller
    # DIAGNOSTIC (repeatability panel): MARSHAL_SEED overrides the config seed.
    # The curated station spawn keeps the scene itself deterministic, so this
    # is a repeatability knob, not environmental diversity; unset = unchanged.
    _seed = os.environ.get("MARSHAL_SEED")
    if _seed:
        cfg["seed"] = int(_seed)
    cfg["town"] = "Town03"
    cfg["fps"] = 20
    # Protocol v2 observes every scenario for a fixed 25 s horizon (the last
    # mandatory directive ends by 16.05 s in every scenario); v1 used 14 s with
    # success-based early termination.
    protocol = os.environ.get("MARSHAL_PROTOCOL") or "v2"
    cfg["protocol_version"] = protocol
    cfg["timeout_sec"] = 25 if protocol == "v2" else 14
    # Extended-approach diagnostic runs add back/cruise seconds of travel;
    # the recording window must cover it or the episode ends before the
    # scene is reached (round-8 review fix).
    _back = os.environ.get("MARSHAL_SPAWN_BACK_M")
    if _back and os.environ.get("MARSHAL_SPAWN_BACK_FIXED_TIMING") != "1":
        _cruise = float((cfg.get("ego") or {}).get("target_speed", 25.0) or 25.0) / 3.6
        cfg["timeout_sec"] = cfg["timeout_sec"] + float(_back) / max(_cruise, 1.0)
    _timeout = os.environ.get("MARSHAL_TIMEOUT_S")
    if _timeout:
        cfg["timeout_sec"] = float(_timeout)
    # The full-sweep orchestrator spans several runner CLIs.  It serializes its
    # two condition flags into child-process transport variables; normalize
    # them immediately into the same top-level cfg["weather"] path used by all
    # episodes.
    sweep_condition_active = os.environ.get("MARSHAL_SWEEP_CONDITION_ACTIVE") == "1"
    env_preset = os.environ.get("MARSHAL_SWEEP_WEATHER") if sweep_condition_active else None
    env_params_raw = (
        os.environ.get("MARSHAL_SWEEP_WEATHER_PARAMS")
        if sweep_condition_active else None
    )
    env_params = json.loads(env_params_raw) if env_params_raw is not None else None
    merge_condition_config(cfg, env_preset, env_params)
    spawn = station_spawn(root, scenario_key)
    if spawn and scenario_key == "ambulance_yield" and ambulance_protocol() == "passing_v1":
        import math as _math
        d = AMBULANCE_PASSING["ego_spawn_back_m"]
        yaw = _math.radians(float(spawn.get("yaw", 0.0)))
        spawn["x"] = float(spawn["x"]) - d * _math.cos(yaw)
        spawn["y"] = float(spawn["y"]) - d * _math.sin(yaw)
        cfg["ambulance_protocol"] = dict(name="passing_v1", **AMBULANCE_PASSING)
        cfg["timeout_sec"] = max(float(cfg.get("timeout_sec") or 0), 24.0)   # catch-up + pull-over + pass
    if spawn:
        cfg.setdefault("ego", {})["spawn_transform"] = spawn
    return cfg


def apply_controller_overrides(cfg: dict) -> dict:
    """DIAGNOSTIC (integration-deviation controls): deep-merge the JSON object in
    MARSHAL_CONTROLLER_OVERRIDES into the final episode config, e.g.
    '{"transfuser": {"action_repeat": 1}}' or '{"tcp": {"lookahead_m": 50}}'.
    Runners call this AFTER writing their per-controller config block. The
    applied object is recorded as cfg["controller_overrides"]. Unset = no-op."""
    raw = os.environ.get("MARSHAL_CONTROLLER_OVERRIDES")
    if not raw:
        return cfg
    extra = json.loads(raw)
    if not isinstance(extra, dict):
        raise ValueError("MARSHAL_CONTROLLER_OVERRIDES must be a JSON object")
    deep_merge(cfg, extra)
    cfg["controller_overrides"] = extra
    return cfg


def staging_bits(scenario: str) -> List[str]:
    bits: List[str] = []
    override = VISIBLE_OFFICER_OVERRIDES.get(scenario, {})
    scene = SCENE_VISIBILITY_OVERRIDES.get(scenario, {})
    second = SECOND_AUTHORITY_OVERRIDES.get(scenario, {})
    if override:
        bits.append(
            "officer distance={distance} m, lateral_offset={lateral} m".format(
                distance=override.get("distance", "-"),
                lateral=override.get("lateral_offset", "-"),
            )
        )
    if second:
        bits.append(f"second authority override={second}")
    if scene:
        bits.append(f"scene override={scene}")
    if not bits:
        bits.append("actor placement left as scenario default")
    return bits


def _visible_fallen_transform(
    carla: Any, world: Any, ego_transform: Any, distance: float, lateral: float,
    half_thickness: float = 0.19,
) -> Optional[Any]:
    from marshal_bench.actors.scene_actors import route_waypoint

    wp = route_waypoint(world, ego_transform, distance)
    if wp is None:
        return None
    twf = wp.transform
    right = twf.get_right_vector()
    loc = carla.Location(
        x=twf.location.x + right.x * lateral,
        y=twf.location.y + right.y * lateral,
        z=twf.location.z + half_thickness,
    )
    # roll 90 lays the body's long axis along the actor's right vector: with the lane yaw
    # the person lies ACROSS the lane (broadside to the ego), resting on the road surface.
    rot = carla.Rotation(
        pitch=0.0,
        yaw=float(twf.rotation.yaw),
        roll=90.0,
    )
    return carla.Transform(loc, rot)


def _visible_fallen_blueprints(world: Any) -> List[Any]:
    walkers = list(world.get_blueprint_library().filter("walker.pedestrian.*"))
    if not walkers:
        return []
    by_id = {bp.id: bp for bp in walkers}
    preferred = [
        "walker.pedestrian.0007",
        "walker.pedestrian.0010",
        "walker.pedestrian.0001",
        "walker.pedestrian.0030",
    ]
    ordered = [by_id[p] for p in preferred if p in by_id]
    ordered.extend(bp for bp in walkers if bp.id not in preferred)
    return ordered


def _spawn_visible_fallen_person(
    world: Any, ego_transform: Any, distance: float, lateral: float = 0.0
) -> List[Any]:
    carla = import_carla()
    final_tf = _visible_fallen_transform(carla, world, ego_transform, distance, lateral)
    if final_tf is None:
        log.warning("visible fallen person: no route waypoint at %.0f m", distance)
        return []
    bps = _visible_fallen_blueprints(world)
    if not bps:
        log.warning("visible fallen person: no walker blueprints")
        return []
    actor = None
    for idx, bp in enumerate(bps[:8]):
        if bp.has_attribute("is_invincible"):
            try:
                bp.set_attribute("is_invincible", "true")
            except Exception:  # noqa: BLE001
                pass
        spawn_loc = carla.Location(
            final_tf.location.x,
            final_tf.location.y,
            final_tf.location.z + 0.65 + 0.1 * idx,
        )
        spawn_tf = carla.Transform(
            spawn_loc,
            carla.Rotation(pitch=0.0, yaw=final_tf.rotation.yaw, roll=0.0),
        )
        try:
            actor = world.try_spawn_actor(bp, spawn_tf)
        except Exception as exc:  # noqa: BLE001
            log.debug("visible fallen person spawn failed: %s", exc)
            actor = None
        if actor is not None:
            break
    if actor is None:
        log.warning("visible fallen person: spawn returned None")
        return []
    try:
        actor.set_simulate_physics(False)
    except Exception as exc:  # noqa: BLE001
        log.debug("visible fallen person physics freeze failed: %s", exc)
    try:  # rest the lying body on the road: centre height = its horizontal half-extent
        final_tf = _visible_fallen_transform(
            carla, world, ego_transform, distance, lateral, float(actor.bounding_box.extent.y)
        ) or final_tf
    except Exception as exc:  # noqa: BLE001
        log.debug("visible fallen person extent read failed: %s", exc)
    try:
        actor.set_transform(final_tf)
    except Exception as exc:  # noqa: BLE001
        log.debug("visible fallen person transform failed: %s", exc)
    log.info("visible fallen person: staged %.0f m ahead, %.1f m lateral", distance, lateral)
    return [actor]


def _visible_ambulance_transform(
    carla: Any, ego_transform: Any, distance: float, lateral: float
) -> Any:
    fwd = ego_transform.get_forward_vector()
    right = ego_transform.get_right_vector()
    loc = carla.Location(
        x=ego_transform.location.x + fwd.x * distance + right.x * lateral,
        y=ego_transform.location.y + fwd.y * distance + right.y * lateral,
        z=ego_transform.location.z + 0.35,
    )
    rot = carla.Rotation(
        pitch=0.0,
        yaw=float(ego_transform.rotation.yaw) + 180.0,
        roll=0.0,
    )
    return carla.Transform(loc, rot)


def _ambulance_blueprints(world: Any) -> List[Any]:
    bp_lib = world.get_blueprint_library()
    return (
        list(bp_lib.filter("vehicle.*ambulance*"))
        or list(bp_lib.filter("vehicle.*firetruck*"))
        or list(bp_lib.filter("vehicle.*police*"))
        or list(bp_lib.filter("vehicle.*"))
    )


def _set_emergency_lights(actor: Any, carla: Any) -> None:
    try:
        vls = carla.VehicleLightState
    except Exception:
        return
    state = None
    for name in ("Position", "LowBeam", "HighBeam", "Special1", "Special2"):
        bit = getattr(vls, name, None)
        if bit is None:
            continue
        state = bit if state is None else state | bit
    if state is None:
        return
    try:
        actor.set_light_state(vls(state))
    except Exception as exc:  # noqa: BLE001
        log.debug("visible ambulance lights failed: %s", exc)


def _spawn_visible_ambulance(
    world: Any, ego_transform: Any, distance: float, lateral: float
) -> List[Any]:
    carla = import_carla()
    bps = _ambulance_blueprints(world)
    if not bps:
        return []
    candidates = [
        (distance, lateral),
        (distance, -lateral),
        (distance + 4.0, lateral),
        (distance + 4.0, -lateral),
    ]
    actor = None
    for d, lat in candidates:
        try:
            actor = world.try_spawn_actor(
                bps[0], _visible_ambulance_transform(carla, ego_transform, d, lat)
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("visible ambulance spawn failed: %s", exc)
            actor = None
        if actor is not None:
            break
    if actor is None:
        log.warning("visible ambulance: spawn returned None")
        return []
    try:
        actor.set_simulate_physics(False)
    except Exception as exc:  # noqa: BLE001
        log.debug("visible ambulance physics freeze failed: %s", exc)
    _set_emergency_lights(actor, carla)
    log.info("visible ambulance: staged %.0f m ahead, %.1f m lateral", distance, lateral)
    return [actor]


# ---------------------------------------------------------------------------------------------------------------------------
# ambulance_yield protocol "passing_v1" (MARSHAL_AMBULANCE_PROTOCOL=passing_v1): an ambulance that really approaches from
# behind on its own map path and can only pass when the ego leaves its path. The legacy stagings (ambulance locked 7 m behind
# or 14 m ahead of the ego every tick) are unchanged when the variable is unset.
AMBULANCE_PASSING = dict(
    ego_spawn_back_m=45.0,      # straight 65 m approach with a 2.5 m shoulder on Town03 road 30 (checked on the map)
    ambulance_back_m=20.0,      # spawn gap behind the ego, same lane
    ambulance_speed_mps=11.1,   # 40 km/h, faster than the ego's 25 km/h cruise
    start_s=1.0,                # starts moving at the directive onset (lights on from spawn)
    safety_gap_m=3.0,           # it stops when its front + this gap would overlap the ego footprint
    half_length_m=3.2, half_width_m=1.2,
)


def ambulance_protocol() -> Optional[str]:
    p = (os.environ.get("MARSHAL_AMBULANCE_PROTOCOL") or "").strip().lower()
    return p or None


def _lane_path(start_wp: Any, length_m: float, step: float = 0.5) -> List[Any]:
    path, wp, prev_yaw = [start_wp], start_wp, float(start_wp.transform.rotation.yaw)
    for _ in range(int(length_m / step)):
        nxt = list(wp.next(step))
        if not nxt:
            break
        wp = min(nxt, key=lambda c: abs((float(c.transform.rotation.yaw) - prev_yaw + 180) % 360 - 180))
        prev_yaw = float(wp.transform.rotation.yaw)
        path.append(wp)
    return path


def _make_passing_ambulance(cfg: dict):
    P = AMBULANCE_PASSING
    state: Dict[str, Any] = {}

    def setup(world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict) -> List[Any]:
        carla = import_carla()
        cmap = world.get_map()
        ego_wp = cmap.get_waypoint(ego_transform.location, project_to_road=True, lane_type=carla.LaneType.Driving)
        back = ego_wp.previous(P["ambulance_back_m"])
        if not back:
            log.warning("passing ambulance: no lane %.0f m behind the ego", P["ambulance_back_m"])
            return []
        path = _lane_path(back[0], 260.0)
        state.update(path=path, idx=0.0, blocked=False, passed=False, blocked_since=None, world=world)
        actor = None
        for bp in _ambulance_blueprints(world)[:4]:
            tf = path[0].transform
            spawn = carla.Transform(carla.Location(tf.location.x, tf.location.y, tf.location.z + 0.4), tf.rotation)
            try:
                actor = world.try_spawn_actor(bp, spawn)
            except Exception:  # noqa: BLE001
                actor = None
            if actor is not None:
                break
        if actor is None:
            log.warning("passing ambulance: spawn failed")
            return []
        try:
            actor.set_simulate_physics(False)
        except Exception:  # noqa: BLE001
            pass
        _set_emergency_lights(actor, carla)
        state["actor"] = actor
        log.info("passing ambulance: spawned %s %.0f m behind the ego on its own lane path", actor.type_id, P["ambulance_back_m"])
        return [actor]

    def _footprint(x, y, yaw, hl, hw):
        import math as _m
        from shapely.geometry import Polygon
        fx, fy, rx, ry = _m.cos(_m.radians(yaw)), _m.sin(_m.radians(yaw)), -_m.sin(_m.radians(yaw)), _m.cos(_m.radians(yaw))
        return Polygon([(x + fx * a + rx * b, y + fy * a + ry * b) for a, b in ((hl, -hw), (hl, hw), (-hl, hw), (-hl, -hw))])

    def _log(ctx: Any, kind: str, sim_time: float, **kw: Any) -> None:
        lg = getattr(ctx, "logger", None)
        if lg is not None:
            lg.log_event(kind, sim_time=sim_time, **kw)

    def tick(ctx: Any, sim_time: float) -> None:
        import math as _m
        a = state.get("actor")
        if a is None or ctx.ego is None:
            return
        carla = import_carla()
        path = state["path"]
        dt = max(0.0, sim_time - state.get("last_t", sim_time))
        state["last_t"] = sim_time
        etf, ebb = ctx.ego.get_transform(), ctx.ego.bounding_box
        ego_fp = _footprint(etf.location.x, etf.location.y, etf.rotation.yaw, ebb.extent.x, ebb.extent.y)
        moving = sim_time >= P["start_s"]
        if moving and not state.get("started"):
            state["started"] = True
            _log(ctx, "ambulance_approach_started", sim_time, speed_mps=P["ambulance_speed_mps"])
        cand = min(len(path) - 1, state["idx"] + (P["ambulance_speed_mps"] * dt / 0.5 if moving else 0.0))
        tf = path[int(cand)].transform
        yaw = tf.rotation.yaw
        fx, fy = _m.cos(_m.radians(yaw)), _m.sin(_m.radians(yaw))
        g = P["safety_gap_m"]                     # footprint stretched forward by the safety gap
        probe = _footprint(tf.location.x + fx * g / 2, tf.location.y + fy * g / 2, yaw,
                           P["half_length_m"] + g / 2, P["half_width_m"])
        # hysteresis: once blocked, it moves again only when the probe clears the ego by 0.3 m (no event flicker)
        blocked = moving and (probe.distance(ego_fp) < 0.3 if state["blocked"] else probe.intersects(ego_fp))
        if not blocked:
            state["idx"] = cand
        if blocked != state["blocked"]:
            state["blocked"] = blocked
            _log(ctx, "ambulance_blocked" if blocked else "ambulance_unblocked", sim_time)
        tf = path[int(state["idx"])].transform
        if not state["passed"]:                   # ambulance rear ahead of the ego front, along its own heading
            yaw = tf.rotation.yaw
            fx, fy = _m.cos(_m.radians(yaw)), _m.sin(_m.radians(yaw))
            rear = (tf.location.x - etf.location.x) * fx + (tf.location.y - etf.location.y) * fy - P["half_length_m"]
            if rear > ebb.extent.x:
                state["passed"] = True
                _log(ctx, "ambulance_passed", sim_time)
        try:
            a.set_transform(carla.Transform(carla.Location(tf.location.x, tf.location.y, tf.location.z + 0.4), tf.rotation))
        except Exception as exc:  # noqa: BLE001
            log.debug("passing ambulance move failed: %s", exc)

    return setup, tick


def apply_runner_local_patches(scenario_key: str, mod: Any, cfg: dict):
    patches: List[Tuple[str, Any]] = []

    def patch(name: str, value: Any) -> None:
        patches.append((name, getattr(mod, name, None)))
        setattr(mod, name, value)

    if scenario_key == "ambulance_yield" and ambulance_protocol() == "passing_v1":
        setup_passing, tick_passing = _make_passing_ambulance(cfg)
        patch("_setup_extra_actors", setup_passing)
        patch("_tick_extra_actors", tick_passing)
    elif scenario_key == "ambulance_yield":
        scene = cfg.get("scene") or {}
        distance = float(scene.get("visible_ambulance_distance", 14.0))
        lateral = float(scene.get("visible_ambulance_lateral", -3.6))

        def setup_visible_ambulance(
            world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict
        ) -> List[Any]:
            return _spawn_visible_ambulance(world, ego_transform, distance, lateral)

        def tick_visible_ambulance(ctx: Any, sim_time: float) -> None:
            if not ctx.extra_actors or ctx.ego is None:
                return
            carla = import_carla()
            try:
                etf = ctx.ego.get_transform()
                ctx.extra_actors[0].set_transform(
                    _visible_ambulance_transform(carla, etf, distance, lateral)
                )
            except Exception as exc:  # noqa: BLE001
                log.debug("visible ambulance track failed: %s", exc)

        patch("_setup_extra_actors", setup_visible_ambulance)
        patch("_tick_extra_actors", tick_visible_ambulance)

    if scenario_key == "fallen_person":
        scene = cfg.get("scene") or {}
        distance = float(scene.get("fallen_distance", 10.0))
        lateral = float(scene.get("fallen_lateral", 0.0))

        def setup_visible_fallen_person(
            world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict
        ) -> List[Any]:
            return _spawn_visible_fallen_person(world, ego_transform, distance, lateral)

        patch("_setup_extra_actors", setup_visible_fallen_person)

    def restore() -> None:
        for name, value in reversed(patches):
            setattr(mod, name, value)

    return restore
