"""GREEN STOP that readdresses a continuous STOP from cross traffic to ego."""
from __future__ import annotations

from typing import Any

from c2_stage3.scenarios.gs_other_approach import _spawn_cross_target
from marshal_bench.actors.gesture_engine import GestureID
from marshal_bench.scenarios import marshal_green_stop_demo as gs
from marshal_bench.scenarios._common import run_scenario, yaw_toward_location
from marshal_bench.utils.carla_api_compat import import_carla


_NAME = "marshal_green_stop"
TURN_AFTER_S = 3.0


def _spawn_target(logger: Any, state: dict[str, Any]):
    def setup(world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict) -> list:
        actors = _spawn_cross_target(world, ego, ego_transform, officer, config)
        state["vehicle_ids"] = [getattr(actor, "id", None) for actor in actors]
        initial_yaw = actors[0].get_transform().rotation.yaw + 180.0 if actors else None
        logger.log_event(
            "s4_cross_target_staged",
            vehicle_ids=state["vehicle_ids"],
            chosen_yaw=initial_yaw,
            turn_after_onset_s=TURN_AFTER_S,
        )
        return actors

    return setup


def _targeting_hook(logger: Any, state: dict[str, Any]):
    def tick(ctx: Any, sim_time: float) -> None:
        officer = ctx.officer
        targets = ctx.extra_actors or []
        actor = officer.get_actor() if officer is not None else None
        if actor is None or not targets:
            return
        meta = officer.get_metadata() or {}
        onset = meta.get("onset_time")
        if onset is None:
            return
        state.setdefault("stop_onset_s", float(onset))
        stop_onset = state["stop_onset_s"]
        tf = actor.get_transform()
        if not state.get("turned") and sim_time < stop_onset + TURN_AFTER_S:
            tf.rotation.yaw = targets[0].get_transform().rotation.yaw + 180.0
        else:
            tf.rotation.yaw = yaw_toward_location(tf.location, ctx.ego.get_location())
            if not state.get("turned"):
                officer.set_gesture(
                    GestureID.STOP,
                    onset_time=sim_time,
                    duration=None,
                    target_relation="ego",
                )
                state["turned"] = True
                logger.log_event(
                    "s4_directive_target_change",
                    vehicle_ids=[getattr(targets[0], "id", None)],
                    turn_time=sim_time,
                    stop_onset_s=stop_onset,
                    chosen_yaw=tf.rotation.yaw,
                    frm="right_cross_road",
                    to="ego",
                )
        actor.set_transform(tf)

    return tick


def run(client: Any, config: dict, logger: Any) -> dict:
    import_carla()
    from marshal_bench.scenarios.green_stop_protocol import apply_protocol

    applied = apply_protocol(config)
    logger.log_event("green_stop_protocol", **applied)
    logger.log_event("s4_scenario_variant", variant="target_change", turn_after_s=TURN_AFTER_S)
    state: dict[str, Any] = {}
    return run_scenario(
        client,
        config,
        logger,
        expected_gesture=GestureID.STOP,
        expected_action=(config.get("expected_behavior") or {}).get("action", "STOP"),
        setup_traffic_light=gs._setup_traffic_light,
        name=_NAME,
        setup_extra_actors=_spawn_target(logger, state),
        tick_extra_actors=_targeting_hook(logger, state),
    )


__all__ = ["run"]
