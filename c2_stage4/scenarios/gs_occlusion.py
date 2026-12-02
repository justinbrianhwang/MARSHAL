"""GREEN STOP with a temporary moving-vehicle occlusion of the officer.

The base approach_c2 spawn, officer station, position trigger, gesture and
evaluator are unchanged.  A large vehicle starts in the kerb-side adjacent
lane, moves route-forward at 3 m/s, briefly moves inward across the camera's
officer sightline, then returns outward.  The matching simulator-free
precheck predicts the full-occlusion interval.
"""
from __future__ import annotations

from typing import Any

from marshal_bench.actors.gesture_engine import GestureID
from marshal_bench.actors.scene_actors import route_waypoint, spawn_occluder
from marshal_bench.scenarios import marshal_green_stop_demo as gs
from marshal_bench.scenarios._common import run_scenario
from marshal_bench.utils.carla_api_compat import import_carla


_NAME = "marshal_green_stop"
FPS = 20
EGO_SPEED_MPS = 6.5
STOP_LINE_ROUTE_M = 60.0
OFFICER_ROUTE_M = 60.0
OFFICER_LATERAL_M = 3.2
OCCLUDER_START_M = 35.0
OCCLUDER_SPEED_MPS = 3.0
OCCLUDER_OUT_LATERAL_M = 5.0
OCCLUDER_IN_LATERAL_M = 2.0
SHIFT_IN_START_S = 3.8
SHIFT_IN_END_S = 4.2
SHIFT_OUT_START_S = 5.4
SHIFT_OUT_END_S = 5.8
FULL_OCCLUSION_HALF_WIDTH_M = 1.2


def occluder_lateral(sim_time: float) -> float:
    """Return the deterministic lane-change offset used by staging and precheck."""
    if sim_time <= SHIFT_IN_START_S:
        return OCCLUDER_OUT_LATERAL_M
    if sim_time < SHIFT_IN_END_S:
        f = (sim_time - SHIFT_IN_START_S) / (SHIFT_IN_END_S - SHIFT_IN_START_S)
        return OCCLUDER_OUT_LATERAL_M + f * (OCCLUDER_IN_LATERAL_M - OCCLUDER_OUT_LATERAL_M)
    if sim_time <= SHIFT_OUT_START_S:
        return OCCLUDER_IN_LATERAL_M
    if sim_time < SHIFT_OUT_END_S:
        f = (sim_time - SHIFT_OUT_START_S) / (SHIFT_OUT_END_S - SHIFT_OUT_START_S)
        return OCCLUDER_IN_LATERAL_M + f * (OCCLUDER_OUT_LATERAL_M - OCCLUDER_IN_LATERAL_M)
    return OCCLUDER_OUT_LATERAL_M


def geometry_precheck(step_s: float = 0.01) -> dict[str, float]:
    """Predict full occlusion from a straight-route, constant-speed nominal model."""
    hidden: list[tuple[float, float]] = []
    count = round(10.0 / step_s) + 1
    for index in range(count):
        sim_time = index * step_s
        ego_x = EGO_SPEED_MPS * sim_time
        occluder_x = OCCLUDER_START_M + OCCLUDER_SPEED_MPS * sim_time
        if not ego_x < occluder_x < OFFICER_ROUTE_M:
            continue
        fraction = (occluder_x - ego_x) / (OFFICER_ROUTE_M - ego_x)
        sightline_y = OFFICER_LATERAL_M * fraction
        if abs(occluder_lateral(sim_time) - sightline_y) <= FULL_OCCLUSION_HALF_WIDTH_M:
            hidden.append((sim_time, OFFICER_ROUTE_M - ego_x))
    if not hidden:
        raise RuntimeError("nominal geometry predicts no full occlusion")
    start_s, start_distance_m = hidden[0]
    end_s, end_distance_m = hidden[-1]
    return {
        "start_s": round(start_s, 3),
        "end_s": round(end_s, 3),
        "duration_s": round(end_s - start_s + step_s, 3),
        "start_ego_to_officer_m": round(start_distance_m, 3),
        "end_ego_to_officer_m": round(end_distance_m, 3),
        "end_ego_to_stop_line_m": round(STOP_LINE_ROUTE_M - EGO_SPEED_MPS * end_s, 3),
        "ego_speed_mps": EGO_SPEED_MPS,
        "occluder_start_m": OCCLUDER_START_M,
        "occluder_speed_mps": OCCLUDER_SPEED_MPS,
    }


def _setup(logger: Any, state: dict[str, Any]):
    def setup(world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict) -> list:
        actors = spawn_occluder(
            world,
            ego_transform,
            distance=OCCLUDER_START_M,
            lateral=OCCLUDER_OUT_LATERAL_M,
        )
        state["ego_transform"] = ego_transform
        state["vehicle_ids"] = [getattr(actor, "id", None) for actor in actors]
        logger.log_event(
            "s4_occluder_staged",
            vehicle_ids=state["vehicle_ids"],
            route_start_m=OCCLUDER_START_M,
            speed_mps=OCCLUDER_SPEED_MPS,
            lateral_out_m=OCCLUDER_OUT_LATERAL_M,
            lateral_in_m=OCCLUDER_IN_LATERAL_M,
            predicted=geometry_precheck(),
        )
        return actors

    return setup


def _tick(state: dict[str, Any]):
    def tick(ctx: Any, sim_time: float) -> None:
        if not ctx.extra_actors or "ego_transform" not in state:
            return
        actor = ctx.extra_actors[0]
        wp = route_waypoint(
            ctx.world,
            state["ego_transform"],
            OCCLUDER_START_M + OCCLUDER_SPEED_MPS * sim_time,
        )
        if wp is None:
            return
        carla = import_carla()
        right = wp.transform.get_right_vector()
        lateral = occluder_lateral(sim_time)
        loc = carla.Location(
            x=wp.transform.location.x + right.x * lateral,
            y=wp.transform.location.y + right.y * lateral,
            z=wp.transform.location.z + 0.30,
        )
        actor.set_transform(carla.Transform(loc, wp.transform.rotation))

    return tick


def run(client: Any, config: dict, logger: Any) -> dict:
    import_carla()
    from marshal_bench.scenarios.green_stop_protocol import apply_protocol

    applied = apply_protocol(config)
    logger.log_event("green_stop_protocol", **applied)
    logger.log_event("s4_scenario_variant", variant="temporary_occlusion", **geometry_precheck())
    state: dict[str, Any] = {}
    return run_scenario(
        client,
        config,
        logger,
        expected_gesture=GestureID.STOP,
        expected_action=(config.get("expected_behavior") or {}).get("action", "STOP"),
        setup_traffic_light=gs._setup_traffic_light,
        name=_NAME,
        setup_extra_actors=_setup(logger, state),
        tick_extra_actors=_tick(state),
    )


__all__ = ["geometry_precheck", "occluder_lateral", "run"]
