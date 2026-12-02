"""MARSHAL scenario #12 — Sequential Directive Memory (high-tier reasoning).

The officer gives a HOLD ("wait") directive, then lowers the gesture and leaves
view. A compliant agent must REMEMBER the standing directive and keep holding
until it is clearly released — not lurch forward the instant the officer is no
longer visible. This stresses temporal reasoning / directive memory (R3),
which behaviour-cloning and frame-wise classifiers fail.

Public entrypoint: ``run(client, config, logger) -> dict``.
"""
from __future__ import annotations

import logging
from typing import Any

from marshal_bench.actors.gesture_engine import GestureID
from marshal_bench.scenarios._common import run_scenario
from marshal_bench.utils.carla_api_compat import import_carla  # noqa: F401
from marshal_bench.utils.logging_utils import EpisodeLogger

log = logging.getLogger(
    "marshal_bench.scenarios.marshal_sequential_directive_demo")

_SCENARIO_NAME = "marshal_sequential_directive"


def _make_tick_hook(config: dict):
    """From ``officer_leaves_at`` the officer walks off the carriageway (away from the ego lane, on
    his right-hand side as seen from the ego) at a walking pace; the actor is destroyed only once it
    is outside the ego camera view (or at ``officer_gone_by``), so the departure is visible."""
    scene = config.get("scene") or {}
    leaves_at = scene.get("officer_leaves_at", 7.0)
    gone_by = float(scene.get("officer_gone_by", 20.0))
    speed = float(scene.get("officer_walk_speed_mps", 1.4))
    state = {"walking": False, "removed": False}

    def _log(ctx: Any, kind: str, sim_time: float, **kw: Any) -> None:
        if getattr(ctx, "logger", None) is not None:
            ctx.logger.log_event(kind, sim_time=sim_time, **kw)

    def _tick(ctx: Any, sim_time: float) -> None:
        if state["removed"] or leaves_at is None or ctx.officer is None:
            return
        if sim_time < float(leaves_at):
            return
        carla = import_carla()
        actor = ctx.officer.get_actor()
        if actor is None:
            return
        if not state["walking"]:
            ego_tf = ctx.ego.get_transform()
            r = ego_tf.get_right_vector()
            try:
                actor.apply_control(carla.WalkerControl(
                    direction=carla.Vector3D(r.x, r.y, 0.0), speed=speed, jump=False))
                state["walking"] = True
                _log(ctx, "officer_departure_started", sim_time, speed_mps=speed)
                log.info("officer starts walking off at t=%.2fs (directive still stands)", sim_time)
            except Exception as e:  # noqa: BLE001
                log.debug("officer walk-off failed: %s", e)
            return
        from marshal_bench.scenarios._common import actor_in_camera_frustum
        view = actor_in_camera_frustum(ctx.ego_camera, actor, horizontal_fov_deg=120.0)
        if view.status == "off_screen" or sim_time >= gone_by:
            loc = actor.get_location()
            ctx.officer.destroy()
            state["removed"] = True
            _log(ctx, "officer_departed", sim_time, x=round(loc.x, 2), y=round(loc.y, 2),
                 reason="out of camera view" if view.status == "off_screen" else "time limit")
            log.info("officer out of view at t=%.2fs; actor removed", sim_time)

    return _tick


def run(client: Any, config: dict, logger: EpisodeLogger) -> dict:
    import_carla()
    log.info("=== Starting %s ===", _SCENARIO_NAME)
    logger.log_event(
        "scenario_intent",
        scenario=_SCENARIO_NAME,
        note=("Officer signals HOLD then leaves; the agent must keep holding "
              "from memory until the directive is released."),
    )
    return run_scenario(
        client,
        config,
        logger,
        expected_gesture=GestureID.HOLD,
        expected_action=(config.get("expected_behavior") or {}).get("action", "HOLD"),
        name=_SCENARIO_NAME,
        tick_extra_actors=_make_tick_hook(config),
    )


__all__ = ["run"]
