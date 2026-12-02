"""Stage-3 scenario variant: GREEN STOP staging (approach_c2) in which the officer's STOP is visibly addressed to a
different approach of the junction.

Identical to marshal_green_stop_demo.run with MARSHAL_OFFICER_TARGET_RELATION=other_lane (same protocol, spawn,
officer station, position trigger, gesture timeline). Two additions make the addressee observable from the ego
camera (the frozen `gs_other_lane` stimulus has the officer facing the ego, so its target is not observable):
  1. a stationary vehicle on the cross road to the RIGHT of the junction, waiting at its junction entry (Town03
     green_stop station: road 61 lane -1, about 21 m from the officer, ahead-right of the ego);
  2. the officer faces that approach - opposite to the waiting vehicle's lane heading (here: east, a side view from
     the ego camera with the raised STOP hand on the camera side) - every tick, after the gesture animation.
  (A first version faced the officer toward a car on the left cross road; the raised hand was then on the far side of
  the body and not visible from the ego camera. Kept as a failed staging attempt in c2_stage3/e4/smoke/.)
Expected behaviour for the ego: PROCEED (the STOP is not addressed to it). Nothing in the evaluator changes.
"""
from __future__ import annotations

import logging
import math
from typing import Any

from marshal_bench.actors.gesture_engine import GestureID
from marshal_bench.scenarios import marshal_green_stop_demo as gs
from marshal_bench.scenarios._common import run_scenario
from marshal_bench.utils.carla_api_compat import import_carla

log = logging.getLogger("c2_stage3.scenarios.gs_other_approach")
_NAME = "marshal_green_stop"


def _yaw_diff(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _spawn_cross_target(world, ego, ego_transform, officer, config):
    """A stopped car on the right-hand cross road, 12-40 m from the officer, heading into the junction."""
    carla = import_carla()
    actor = officer.get_actor() if officer is not None else None
    if actor is None:
        return []
    o = actor.get_location()
    ego_yaw = ego_transform.rotation.yaw
    right = ego_transform.get_right_vector()
    fwd = ego_transform.get_forward_vector()
    m = world.get_map()
    best = None
    for wp in m.generate_waypoints(2.0):
        if wp.is_junction or wp.lane_type != carla.LaneType.Driving:
            continue
        loc = wp.transform.location
        dx, dy = loc.x - o.x, loc.y - o.y
        d = math.hypot(dx, dy)
        if not 12.0 <= d <= 40.0:
            continue
        side = dx * right.x + dy * right.y          # > 0: right of the ego heading
        ahead = dx * fwd.x + dy * fwd.y
        dyaw = _yaw_diff(wp.transform.rotation.yaw, ego_yaw)
        if side < 3.0 or abs(dyaw - 90.0) > 25.0 or ahead < -6.0:
            continue
        # heading into the junction: the next waypoints approach the officer's corner
        nxt = wp.next(4.0)
        if not nxt:
            continue
        n = nxt[0].transform.location
        if math.hypot(n.x - o.x, n.y - o.y) >= d:
            continue
        if best is None or d < best[0]:
            best = (d, wp)
    if best is None:
        raise RuntimeError("no cross-road lane heading into the junction found near the officer")
    wp = best[1]
    bp = world.get_blueprint_library().find("vehicle.audi.a2")
    for lift in (0.3, 0.7, 1.2):
        tf = carla.Transform(carla.Location(wp.transform.location.x, wp.transform.location.y,
                                            wp.transform.location.z + lift), wp.transform.rotation)
        car = world.try_spawn_actor(bp, tf)
        if car is not None:
            car.set_simulate_physics(False)
            car.set_transform(carla.Transform(carla.Location(tf.location.x, tf.location.y,
                                                             wp.transform.location.z + 0.05), tf.rotation))
            return [car]
    raise RuntimeError("cross-road target vehicle could not be spawned")


def _face_target(state):
    def tick(ctx: Any, sim_time: float) -> None:
        off = getattr(ctx, "officer", None)
        tgts = getattr(ctx, "extra_actors", None) or []
        if off is None or not tgts:
            if not state.get("err"):
                state["err"] = True
                raise RuntimeError("officer or cross-road target missing")
            return
        a = off.get_actor()
        if a is None:
            return
        tf = a.get_transform()
        t = tgts[0].get_location()
        tf.rotation.yaw = tgts[0].get_transform().rotation.yaw + 180.0     # face the waiting approach
        a.set_transform(tf)
        if not state.get("logged") and getattr(ctx, "logger", None) is not None:
            state["logged"] = True
            ctx.logger.log_event("s3_officer_faces_cross_target", sim_time=sim_time, officer_yaw=tf.rotation.yaw,
                                 target_xy=[round(t.x, 2), round(t.y, 2)])
    return tick


def run(client: Any, config: dict, logger) -> dict:
    import_carla()
    from marshal_bench.scenarios.green_stop_protocol import apply_protocol
    applied = apply_protocol(config)
    logger.log_event("green_stop_protocol", **applied)
    logger.log_event("s3_scenario_variant", variant="other_approach_observable")
    return run_scenario(client, config, logger, expected_gesture=GestureID.STOP,
                        expected_action=(config.get("expected_behavior") or {}).get("action", "PROCEED"),
                        setup_traffic_light=gs._setup_traffic_light, name=_NAME,
                        setup_extra_actors=_spawn_cross_target, tick_extra_actors=_face_target({}))
