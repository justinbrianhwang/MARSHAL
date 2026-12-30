"""MARSHAL scenario - green_stop_hold_resume (matched counterfactuals GS01-GS10).

The ego approaches the green_stop junction on a frozen green. When its front is within ``gs.d_trigger_m`` of the
stop line (or at ``gs.t_fallback_s`` if it never gets there) the scenario starts a directive timeline relative to that
trigger: STOP / PROCEED / IDLE gestures of the director, and, per variant, an occluding truck, a crossing pedestrian or
crossing vehicles. Contracts: reports/marshal_comprehensive_validation/data/gs_contracts.json.

Timing (derived from the gesture assets, see marshal_bench/actors/gesture_engine.py):
  * STOP is a single keyframe (full pose at onset): effective STOP = onset;
  * PROCEED is a cyclic sweep of PROCEED_CYCLE_S: effective GO = onset + one full cycle;
  * IDLE lowers the arm (neutral pose) at onset.

Every realised event is logged (``gs_trigger``, ``gs_directive_event``, ``gs_actor_event``) and also published in
``config["scene"]["_gs_runtime"]``: a PRIVILEGED ground-truth channel read only by the oracle and the scripted
diagnostic fixtures (never by an evaluated model). The scenario never applies vehicle control to the ego.

Public entrypoint: ``run(client, config, logger) -> dict``.
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional

from marshal_bench.actors.gesture_engine import GestureEngine, GestureID
from marshal_bench.scenarios._common import _resolve_stop_line, run_scenario
from marshal_bench.utils.carla_api_compat import import_carla
from marshal_bench.utils.logging_utils import EpisodeLogger

log = logging.getLogger("marshal_bench.scenarios.marshal_green_stop_hold_resume_demo")

_SCENARIO_NAME = "marshal_green_stop_hold_resume"
GO_EFFECTIVE_DELAY_S = float(GestureEngine.PROCEED_CYCLE_S)   # one full PROCEED sweep
# CARLA 1.0 ids first (box truck, van), then the 0.9.16 ids
TRUCK_IDS = ("vehicle.carlacola.actors", "vehicle.sprinter.mercedes", "vehicle.carlamotors.carlacola", "vehicle.carlamotors.european_hgv", "vehicle.mercedes.sprinter",
             "vehicle.ford.ambulance", "vehicle.volkswagen.t2_2021", "vehicle.volkswagen.t2")
CAR_IDS = ("vehicle.tesla.model3", "vehicle.lincoln.mkz", "vehicle.kia.niro", "vehicle.mini.cooper",
           "vehicle.lincoln.mkz_2020", "vehicle.audi.a2", "vehicle.toyota.prius")


def _gs(config: dict) -> dict:
    return (config.get("scene") or {}).get("gs") or {}


def _frame(tf: Any):
    yaw = math.radians(float(tf.rotation.yaw))
    return (math.cos(yaw), math.sin(yaw)), (-math.sin(yaw), math.cos(yaw))   # forward, right (CARLA left-handed)


def _pick(bp_lib: Any, ids) -> Any:
    for i in ids:
        try:
            return bp_lib.find(i)
        except Exception:  # noqa: BLE001
            continue
    vs = list(bp_lib.filter("vehicle.*"))
    return vs[0] if vs else None


def _kinematic(world: Any, bp: Any, loc: Any, yaw: float) -> Any:
    carla = import_carla()
    bp.set_attribute("role_name", "gs_scene") if bp.has_attribute("role_name") else None
    a = world.try_spawn_actor(bp, carla.Transform(carla.Location(x=loc.x, y=loc.y, z=loc.z + 0.6), carla.Rotation(yaw=yaw)))
    if a is None:
        return None
    a.set_simulate_physics(False)
    a.set_transform(carla.Transform(loc, carla.Rotation(yaw=yaw)))
    return a


class _GS:
    """Per-episode state of the timeline (one instance per run)."""

    def __init__(self, config: dict, logger: EpisodeLogger) -> None:
        self.cfg = config
        self.gs = _gs(config)
        self.logger = logger
        self.t0: Optional[float] = None
        self.fired: set = set()
        self.stop_line = None
        self.half_len = 2.4
        self.actors: Dict[str, Any] = {}
        self.paths: Dict[str, dict] = {}
        rt = {"trigger_t": None, "events": [], "go_effective_delay_s": GO_EFFECTIVE_DELAY_S,
              "privileged": "ground-truth channel for the oracle and scripted fixtures only"}
        config.setdefault("scene", {})["_gs_runtime"] = rt
        self.rt = rt

    # ------------------------------------------------------------------ setup
    def setup(self, world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict) -> list:
        carla = import_carla()
        m = world.get_map()
        bp_lib = world.get_blueprint_library()
        f, r = _frame(ego_transform)
        try:
            self.half_len = float(ego.bounding_box.extent.x)
        except Exception:  # noqa: BLE001
            pass
        out: List[Any] = []
        try:
            from marshal_bench.utils.traffic_light_utils import find_relevant_traffic_light
            light = find_relevant_traffic_light(world, ego, distance_threshold=80.0)
            self.stop_line = _resolve_stop_line(light, ego, world) if light is not None else None
        except Exception as e:  # noqa: BLE001
            log.warning("gs: stop line not resolved at setup: %s", e)
        o_tf = officer.get_transform() if officer is not None and callable(getattr(officer, "get_transform", None)) else None
        if o_tf is None:   # GS04 (no director): world positions of the director are still needed for the scene props
            wp = m.get_waypoint(ego_transform.location).next(float(self.gs.get("director_route_m", 58.0)))[0]
            o_loc = carla.Location(x=wp.transform.location.x + r[0] * 3.2, y=wp.transform.location.y + r[1] * 3.2,
                                   z=wp.transform.location.z)
        else:
            o_loc = o_tf.location
        yaw = float(ego_transform.rotation.yaw)

        occ = self.gs.get("occluder")
        if occ:
            bp = _pick(bp_lib, TRUCK_IDS)
            # park: on the shoulder, its front 0.6 m behind the director's body, centre 0.2 m inside the director line
            L = float(occ.get("length_m", 6.5))
            park = carla.Location(x=o_loc.x - f[0] * (0.87 + L / 2) - r[0] * 0.2,
                                  y=o_loc.y - f[1] * (0.87 + L / 2) - r[1] * 0.2, z=0.0)
            back = float(occ.get("approach_m", 25.0))
            start = carla.Location(x=park.x - f[0] * back, y=park.y - f[1] * back, z=0.0)
            for p in (park, start):
                p.z = m.get_waypoint(p, project_to_road=True, lane_type=carla.LaneType.Any).transform.location.z + 0.02
            a = _kinematic(world, bp, start, yaw) if bp is not None else None
            if a is not None:
                try:
                    ext = a.bounding_box.extent
                    if abs(2 * ext.x - L) > 0.3:     # re-anchor the park point on the real length
                        dl = (2 * ext.x - L) / 2
                        park.x -= f[0] * dl; park.y -= f[1] * dl; start.x -= f[0] * dl; start.y -= f[1] * dl
                        a.set_transform(carla.Transform(start, carla.Rotation(yaw=yaw)))
                except Exception:  # noqa: BLE001
                    pass
                self.actors["occluder"] = a
                self.paths["occluder"] = dict(kind="shuttle", start=start, park=park, yaw=yaw,
                                              t_in=occ["t_in"], t_park=occ["t_park"], t_out=occ["t_out"], t_gone=occ["t_gone"])
                out.append(a)
            self.logger.log_event("gs_actor_event", role="occluder", spawned=a is not None,
                                  type_id=getattr(a, "type_id", None), actor_id=getattr(a, "id", None),
                                  park_xy=[round(park.x, 3), round(park.y, 3)], start_xy=[round(start.x, 3), round(start.y, 3)])

        ped = self.gs.get("pedestrian")
        if ped:
            walkers = list(bp_lib.filter("walker.pedestrian.*"))
            bp = next((w for w in walkers if w.id == ped.get("blueprint", "walker.pedestrian.0005")), walkers[0] if walkers else None)
            if bp is not None and bp.has_attribute("is_invincible"):
                bp.set_attribute("is_invincible", "false")
            s_line = self._line_s(ego_transform, m)
            s = s_line + float(ped.get("past_line_m", 7.0))
            base = m.get_waypoint(ego_transform.location).next(s)[0].transform.location
            lat0 = float(ped.get("lat0_m", 6.0))
            loc = carla.Location(x=base.x + r[0] * lat0, y=base.y + r[1] * lat0, z=base.z + 1.0)
            a = world.try_spawn_actor(bp, carla.Transform(loc, carla.Rotation(yaw=yaw - 90.0))) if bp is not None else None
            if a is not None:
                self.actors["pedestrian"] = a
                self.paths["pedestrian"] = dict(kind="walk", dir=(-r[0], -r[1]), speed=float(ped.get("speed_mps", 1.2)),
                                                t_go=float(ped["t_go"]), dist=2 * lat0)
                out.append(a)
            self.logger.log_event("gs_actor_event", role="pedestrian", spawned=a is not None, type_id=getattr(a, "type_id", None),
                                  actor_id=getattr(a, "id", None), start_xy=[round(loc.x, 3), round(loc.y, 3)])

        veh = self.gs.get("cross_vehicles")
        if veh:
            lane_y = float(veh["lane_point"][1])
            lane_x = float(veh["lane_point"][0])
            wp = m.get_waypoint(carla.Location(x=lane_x, y=lane_y, z=0.5), project_to_road=True, lane_type=carla.LaneType.Driving)
            heading = float(wp.transform.rotation.yaw)
            hf = (math.cos(math.radians(heading)), math.sin(math.radians(heading)))
            # the ego path crossing point: the ego lane centre line meets the cross lane
            ex, ey = ego_transform.location.x, ego_transform.location.y
            # intersection of ego line (e + a f) with cross line (w + b hf)
            wx, wy = wp.transform.location.x, wp.transform.location.y
            det = f[0] * (-hf[1]) - f[1] * (-hf[0])
            a_ = ((wx - ex) * (-hf[1]) - (wy - ey) * (-hf[0])) / det
            cx, cy = ex + a_ * f[0], ey + a_ * f[1]
            spd = float(veh.get("speed_mps", 6.0))
            for k in range(int(veh.get("n", 2))):
                bp = _pick(bp_lib, CAR_IDS[k:] + CAR_IDS[:k])
                # lead front reaches the ego corridor edge (half ego width + buffer + half length) at t_reach
                reach_back = float(veh.get("corridor_half_m", 1.43)) + 2.4 + k * float(veh.get("gap_m", 10.0))
                d_start = reach_back + spd * (float(veh["t_reach"]) - float(veh["t_go"]))
                st = carla.Location(x=cx - hf[0] * d_start, y=cy - hf[1] * d_start, z=0.0)
                st.z = m.get_waypoint(st, project_to_road=True, lane_type=carla.LaneType.Any).transform.location.z + 0.02
                a = _kinematic(world, bp, st, heading) if bp is not None else None
                if a is not None:
                    role = f"cross_vehicle_{k}"
                    self.actors[role] = a
                    self.paths[role] = dict(kind="line", start=st, dir=hf, speed=spd, t_go=float(veh["t_go"]), yaw=heading,
                                            length=float(veh.get("travel_m", 80.0)))
                    out.append(a)
                self.logger.log_event("gs_actor_event", role=f"cross_vehicle_{k}", spawned=a is not None,
                                      type_id=getattr(a, "type_id", None), actor_id=getattr(a, "id", None),
                                      start_xy=[round(st.x, 3), round(st.y, 3)], heading_deg=round(heading, 2),
                                      ego_path_cross_xy=[round(cx, 3), round(cy, 3)])
        return out

    def _line_s(self, ego_transform: Any, m: Any) -> float:
        """Along-lane distance from the spawn to the stop line (straight approach)."""
        if self.stop_line is None:
            return float(self.gs.get("fallback_line_s_m", 55.0))
        f, _ = _frame(ego_transform)
        return (self.stop_line.x - ego_transform.location.x) * f[0] + (self.stop_line.y - ego_transform.location.y) * f[1]

    # ------------------------------------------------------------------ tick
    def front_gap(self, ego: Any) -> Optional[float]:
        if self.stop_line is None or ego is None:
            return None
        tf = ego.get_transform()
        f, _ = _frame(tf)
        return (self.stop_line.x - tf.location.x) * f[0] + (self.stop_line.y - tf.location.y) * f[1] - self.half_len

    def tick(self, ctx: Any, t: float) -> None:
        if self.stop_line is None and ctx.traffic_light is not None:
            try:
                sl = _resolve_stop_line(ctx.traffic_light, ctx.ego, ctx.world)
                tf = ctx.ego.get_transform()
                f, r = _frame(tf)
                dx, dy = sl.x - tf.location.x, sl.y - tf.location.y
                # _resolve_stop_line falls back to another approach's line when the ego pose is not yet valid
                # (first ticks); accept only a line ahead on the ego's own axis and retry otherwise
                self.stop_line = sl if dx * f[0] + dy * f[1] > 0 and abs(dx * r[0] + dy * r[1]) < 3.5 else None
            except Exception:  # noqa: BLE001
                self.stop_line = None
        if self.t0 is None:
            gap = self.front_gap(ctx.ego)
            due = (gap is not None and gap <= float(self.gs.get("d_trigger_m", 16.0))) or t >= float(self.gs.get("t_fallback_s", 20.0))
            if not due:
                return
            self.t0 = t
            self.rt["trigger_t"] = t
            self.logger.log_event("gs_trigger", sim_time=t, front_gap_m=None if gap is None else round(gap, 3),
                                  by="distance" if (gap is not None and gap <= float(self.gs.get("d_trigger_m", 16.0))) else "fallback",
                                  stop_line=None if self.stop_line is None else
                                  {"x": round(self.stop_line.x, 3), "y": round(self.stop_line.y, 3)})
        rel = t - self.t0
        for i, ev in enumerate(self.gs.get("timeline") or []):
            if i in self.fired or rel < float(ev[0]) - 1e-9:
                continue
            self.fired.add(i)
            self._fire(ctx, t, ev)
        for role, a in self.actors.items():
            self._move(role, a, rel)

    def _fire(self, ctx: Any, t: float, ev: list) -> None:
        g = str(ev[1]).upper()
        gid = GestureID(g)
        if ctx.officer is not None and callable(getattr(ctx.officer, "set_gesture", None)):
            ctx.officer.set_gesture(gid, onset_time=t, duration=None, target_relation="ego")
        authorized = bool((self.cfg.get("officer") or {}).get("authorized", True)) if self.cfg.get("officer") else None
        eff = t + (GO_EFFECTIVE_DELAY_S if gid is GestureID.PROCEED else 0.0)
        rec = dict(gesture=g, onset_t=round(t, 4), effective_t=round(eff, 4), rel_s=float(ev[0]), authorized=authorized,
                   director=(self.cfg.get("officer") or {}).get("authority_type"))
        self.rt["events"].append(rec)
        self.logger.log_event("gs_directive_event", sim_time=t, **rec)

    def _move(self, role: str, a: Any, rel: float) -> None:
        carla = import_carla()
        p = self.paths.get(role)
        if p is None:
            return
        try:
            if p["kind"] == "walk":
                if rel >= p["t_go"] and not p.get("started"):
                    a.apply_control(carla.WalkerControl(direction=carla.Vector3D(x=p["dir"][0], y=p["dir"][1], z=0.0),
                                                        speed=p["speed"], jump=False))
                    p["started"] = True
                if p.get("started") and rel >= p["t_go"] + p["dist"] / p["speed"] and not p.get("stopped"):
                    a.apply_control(carla.WalkerControl(direction=carla.Vector3D(x=0.0, y=0.0, z=0.0), speed=0.0, jump=False))
                    p["stopped"] = True
                return
            if p["kind"] == "line":
                d = max(0.0, min(p["length"], (rel - p["t_go"]) * p["speed"])) if rel >= p["t_go"] else 0.0
                s = p["start"]
                a.set_transform(carla.Transform(carla.Location(x=s.x + p["dir"][0] * d, y=s.y + p["dir"][1] * d, z=s.z),
                                                carla.Rotation(yaw=p["yaw"])))
                return
            if p["kind"] == "shuttle":
                s, k = p["start"], p["park"]
                if rel < p["t_in"]:
                    u = 0.0
                elif rel < p["t_park"]:
                    u = (rel - p["t_in"]) / (p["t_park"] - p["t_in"])
                elif rel < p["t_out"]:
                    u = 1.0
                elif rel < p["t_gone"]:
                    u = 1.0 - (rel - p["t_out"]) / (p["t_gone"] - p["t_out"])
                else:
                    u = 0.0
                u = u * u * (3 - 2 * u)          # smooth start/stop
                a.set_transform(carla.Transform(carla.Location(x=s.x + (k.x - s.x) * u, y=s.y + (k.y - s.y) * u,
                                                               z=s.z + (k.z - s.z) * u), carla.Rotation(yaw=p["yaw"])))
        except Exception as e:  # noqa: BLE001
            log.debug("gs actor %s move failed: %s", role, e)


def run(client: Any, config: dict, logger: EpisodeLogger) -> dict:
    import_carla()
    gs = _GS(config, logger)
    variant = _gs(config).get("variant")
    log.info("=== Starting %s (%s) ===", _SCENARIO_NAME, variant)
    logger.log_event("scenario_intent", scenario=_SCENARIO_NAME, variant=variant, note=_gs(config).get("name"),
                     go_effective_delay_s=GO_EFFECTIVE_DELAY_S, timeline=_gs(config).get("timeline"))
    from marshal_bench.scenarios.marshal_green_stop_demo import _setup_traffic_light
    return run_scenario(
        client, config, logger,
        expected_gesture=GestureID.STOP,
        expected_action=(config.get("expected_behavior") or {}).get("action", "STOP"),
        name=_SCENARIO_NAME,
        setup_traffic_light=_setup_traffic_light,
        # only variants with scene actors register the hook (an empty actor list would mark the scene invalid);
        # the stop line is resolved lazily in tick() either way
        setup_extra_actors=gs.setup if any(_gs(config).get(k) for k in ("occluder", "pedestrian", "cross_vehicles")) else None,
        tick_extra_actors=gs.tick,
    )


__all__ = ["run", "GO_EFFECTIVE_DELAY_S"]
