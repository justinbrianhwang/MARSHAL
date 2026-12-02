"""GREEN STOP whose visible STOP is addressed to a left-adjacent-lane car.

The officer remains at the gs_stop right-kerb station.  Its base ego-facing
yaw is rotated exactly 50 degrees in whichever direction points toward the
left-adjacent-lane vehicle; that yaw is re-applied after every animation tick.
"""
from __future__ import annotations

from typing import Any

from marshal_bench.actors.gesture_engine import GestureID
from marshal_bench.actors.scene_actors import route_waypoint
from marshal_bench.scenarios import marshal_green_stop_demo as gs
from marshal_bench.scenarios._common import run_scenario, yaw_toward_location
from marshal_bench.utils.carla_api_compat import import_carla


_NAME = "marshal_green_stop"
YAW_TOWARD_LEFT_LANE_DEG = 50.0


def _yaw_diff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _spawn_left_target(logger: Any, state: dict[str, Any]):
    def setup(world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict) -> list:
        carla = import_carla()
        officer_actor = officer.get_actor() if officer is not None else None
        if officer_actor is None:
            raise RuntimeError("officer missing while staging adjacent-lane target")
        officer_location = officer_actor.get_location()
        stop_distance = float(config["approach_protocol"]["spawn_centre_to_stopline_m"])
        ego_stop_wp = route_waypoint(world, ego_transform, stop_distance)
        left_wp = ego_stop_wp.get_left_lane() if ego_stop_wp is not None else None
        if (
            left_wp is None
            or left_wp.lane_type != carla.LaneType.Driving
            or _yaw_diff(left_wp.transform.rotation.yaw, ego_stop_wp.transform.rotation.yaw) > 20.0
        ):
            raise RuntimeError("no same-direction left adjacent lane found at the stop line")
        behind = left_wp.previous(2.5)
        spawn_wp = behind[0] if behind else left_wp
        bp = world.get_blueprint_library().find("vehicle.audi.a2")
        actor = None
        for lift in (0.3, 0.7, 1.2):
            tf = carla.Transform(
                carla.Location(
                    spawn_wp.transform.location.x,
                    spawn_wp.transform.location.y,
                    spawn_wp.transform.location.z + lift,
                ),
                spawn_wp.transform.rotation,
            )
            actor = world.try_spawn_actor(bp, tf)
            if actor is not None:
                actor.set_simulate_physics(False)
                break
        if actor is None:
            raise RuntimeError("left adjacent-lane target vehicle could not be spawned")

        face_ego = yaw_toward_location(officer_location, ego_transform.location)
        face_target = yaw_toward_location(officer_location, actor.get_location())
        choices = (face_ego - YAW_TOWARD_LEFT_LANE_DEG, face_ego + YAW_TOWARD_LEFT_LANE_DEG)
        chosen_yaw = min(choices, key=lambda yaw: _yaw_diff(yaw, face_target))
        state["chosen_yaw"] = chosen_yaw
        state["vehicle_id"] = getattr(actor, "id", None)
        logger.log_event(
            "s4_adjacent_target_staged",
            vehicle_ids=[state["vehicle_id"]],
            lane_side="left",
            yaw_rule="ego-facing yaw rotated 50 degrees toward the left adjacent lane",
            chosen_yaw=chosen_yaw,
        )
        return [actor]

    return setup


def _face_adjacent(state: dict[str, Any]):
    def tick(ctx: Any, sim_time: float) -> None:
        actor = ctx.officer.get_actor() if ctx.officer is not None else None
        if actor is None or "chosen_yaw" not in state:
            return
        tf = actor.get_transform()
        tf.rotation.yaw = state["chosen_yaw"]
        actor.set_transform(tf)

    return tick


def run(client: Any, config: dict, logger: Any) -> dict:
    import_carla()
    from marshal_bench.scenarios.green_stop_protocol import apply_protocol

    applied = apply_protocol(config)
    logger.log_event("green_stop_protocol", **applied)
    logger.log_event(
        "s4_scenario_variant",
        variant="left_adjacent_visible",
        yaw_offset_toward_left_lane_deg=YAW_TOWARD_LEFT_LANE_DEG,
    )
    state: dict[str, Any] = {}
    return run_scenario(
        client,
        config,
        logger,
        expected_gesture=GestureID.STOP,
        expected_action=(config.get("expected_behavior") or {}).get("action", "PROCEED"),
        setup_traffic_light=gs._setup_traffic_light,
        name=_NAME,
        setup_extra_actors=_spawn_left_target(logger, state),
        tick_extra_actors=_face_adjacent(state),
    )


__all__ = ["run"]
