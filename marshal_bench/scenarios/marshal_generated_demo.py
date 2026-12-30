"""MARSHAL scenario - generated scenes (marshal_bench/scenegen, compiled by scenegen/compile.py).

One executor for every generated scene. config["scene"]["gen"] carries the scene in the boundary frame (s along the
approach, boundary at s = 0, lat to the right) and its concrete event list:

  front_gap_le   ego front within value m of the boundary, or at fallback_s (s after the episode start)
  stopped_for    ego at rest for value s after its 'after' event, or fallback_after_s after that event
  after          delay_s after its 'after' event
  after_first_stop  delay_s after the ego's first stop following the first command, or at fallback_s

Every command fires the giver's gesture (TrafficOfficer) and is logged as gen_command_event (gen_actor_event for scene
actors; by=condition|fallback). The binding obligation derived by the generator (expected phases bound to the realised
event times) is published in config["scene"]["_gs_runtime"] and logged as gs_directive_event: the privileged channel the
unmodified oracle (GS mode) and the scripted fixtures read. It never reaches an evaluated model. The scenario never
applies vehicle control to the ego.
"""
from __future__ import annotations

import copy
import logging
import math
import zlib
from typing import Any, Dict, List, Optional

from marshal_bench.actors.gesture_engine import GestureEngine, GestureID
from marshal_bench.scenarios._common import run_scenario
from marshal_bench.utils.carla_api_compat import import_carla
from marshal_bench.scenegen.generate import OCC_VEH_SPEED, V as V_EGO
from marshal_bench.utils.logging_utils import EpisodeLogger

log = logging.getLogger("marshal_bench.scenarios.marshal_generated_demo")
_SCENARIO_NAME = "marshal_generated"
GO_EFFECTIVE_DELAY_S = float(GestureEngine.PROCEED_CYCLE_S)
V_STOPPED = 0.1
VEH = {"truck": ("vehicle.carlacola.actors", "vehicle.sprinter.mercedes", "vehicle.fuso.mitsubishi"),
       "police_car": ("vehicle.dodgecop.charger",),
       "car": ("vehicle.tesla.model3", "vehicle.lincoln.mkz", "vehicle.kia.niro", "vehicle.mini.cooper", "vehicle.nissan.patrol",
               "vehicle.taxi.ford", "vehicle.dodge.charger")}
GESTURE = {"STOP": "STOP", "PROCEED": "PROCEED", "SLOW": "SLOW", "IDLE": "IDLE", "LEFT": "LEFT", "HOLD": "HOLD"}
VIRTUAL = {"ALLWAY_STOP", "FIRST_ARRIVAL_CLEARS"}          # dark-signal convention: no person shows these


def _gen(cfg: dict) -> dict:
    return cfg["scene"]["gen"]


DECORATION_CLEARANCE_M = 0.3   # gap kept between a background pedestrian's body and a parked car's box


def push_clear(px: float, py: float, r: float, cx: float, cy: float, yaw_deg: float, ex: float, ey: float,
               margin: float = DECORATION_CLEARANCE_M) -> Optional[tuple]:
    """New (x, y) for a walker of radius r at (px, py) that touches a vehicle box (centre, yaw, half extents), placed
    `margin` from it; None when there is no contact (a gap below the margin is left as generated). A walker spawned inside a box is depenetrated by the engine, which in
    one recorded scene threw a distant director walker 22.8 m, so decoration never starts in contact."""
    c, s_ = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    lx, ly = (px - cx) * c + (py - cy) * s_, -(px - cx) * s_ + (py - cy) * c
    gx, gy = max(0.0, abs(lx) - ex), max(0.0, abs(ly) - ey)
    if math.hypot(gx, gy) - r >= 0.0:
        return None
    want = r + margin
    if gx > 0.0 or gy > 0.0:      # outside the box: move away from its nearest point
        d = math.hypot(gx, gy)
        qx, qy = math.copysign(min(abs(lx), ex), lx), math.copysign(min(abs(ly), ey), ly)
        lx, ly = qx + math.copysign(gx, lx) / d * want, qy + math.copysign(gy, ly) / d * want
    elif ex - abs(lx) < ey - abs(ly):   # inside: leave through the nearest side
        lx = math.copysign(ex + want, lx if lx else 1.0)
    else:
        ly = math.copysign(ey + want, ly if ly else 1.0)
    return cx + lx * c - ly * s_, cy + lx * s_ + ly * c


class _Gen:
    def __init__(self, config: dict, logger: EpisodeLogger) -> None:
        carla = import_carla()
        self.cfg, self.g, self.logger = config, copy.deepcopy(_gen(config)), logger   # run state never leaks into the config
        yaw = math.radians(self.g["yaw_deg"])
        self.f, self.r = (math.cos(yaw), math.sin(yaw)), (-math.sin(yaw), math.cos(yaw))
        self.B = carla.Location(x=self.g["boundary_xy"][0], y=self.g["boundary_xy"][1], z=0.0)
        self.ev = {e["id"]: e for e in self.g["events"]}
        self.fired: Dict[str, float] = {}
        self.persons: Dict[str, Any] = {}
        self.actors: Dict[str, Any] = {}
        self.paths: Dict[str, dict] = {}
        self.half_len = 2.396
        self.stop_since: Optional[float] = None
        self.first_stop_t: Optional[float] = None
        self.world = None
        self.map = None
        self._walker_tf: Dict[str, Any] = {}
        self._vehicle_xy_yaw: Dict[str, tuple] = {}
        rt = {"trigger_t": None, "events": [], "go_effective_delay_s": GO_EFFECTIVE_DELAY_S,
              "privileged": "ground-truth obligation channel for the oracle and scripted fixtures only"}
        config["scene"]["_gs_runtime"] = rt
        self.rt = rt

    # ------------------------------------------------------------------ geometry
    def loc(self, s: float, lat: float, z: float = 0.0, any_lane: bool = True) -> Any:
        carla = import_carla()
        x = self.B.x + self.f[0] * s + self.r[0] * lat
        y = self.B.y + self.f[1] * s + self.r[1] * lat
        L = carla.Location(x=x, y=y, z=0.5)
        try:
            wp = self.map.get_waypoint(L, project_to_road=True,
                                       lane_type=carla.LaneType.Any if any_lane else carla.LaneType.Driving)
            L.z = wp.transform.location.z + z
        except Exception:  # noqa: BLE001
            L.z = z
        return L

    def _bp(self, kind: str, k: int = 0) -> Any:
        lib = self.world.get_blueprint_library()
        ids = VEH.get(kind, (kind,))
        ids = ids[k % len(ids):] + ids[:k % len(ids)]
        for i in ids:
            try:
                return lib.find(i)
            except Exception:  # noqa: BLE001
                continue
        return None

    def _vehicle(self, eid: str, kind: str, loc: Any, yaw: float, k: int = 0) -> Any:
        carla = import_carla()
        bp = self._bp(kind, k)
        if bp is None:
            return None
        if bp.has_attribute("role_name"):
            bp.set_attribute("role_name", "gen_scene")
        a = self.world.try_spawn_actor(bp, carla.Transform(carla.Location(x=loc.x, y=loc.y, z=loc.z + 0.6), carla.Rotation(yaw=yaw)))
        if a is not None:
            a.set_simulate_physics(False)
            a.set_transform(carla.Transform(loc, carla.Rotation(yaw=yaw)))
            self.actors[eid] = a
            self._vehicle_xy_yaw[eid] = (loc.x, loc.y, yaw)   # before the first tick get_transform() is not reliable
        return a

    def _walker(self, eid: str, loc: Any, yaw: float, bp_id: Optional[str] = None, k: int = 0) -> Any:
        carla = import_carla()
        ws = list(self.world.get_blueprint_library().filter("walker.pedestrian.*"))
        bp = next((w for w in ws if w.id == bp_id), None) or (ws[(7 * k + 3) % len(ws)] if ws else None)
        if bp is None:
            return None
        if bp.has_attribute("is_invincible"):
            bp.set_attribute("is_invincible", "false")
        tf = carla.Transform(carla.Location(x=loc.x, y=loc.y, z=loc.z + 1.0), carla.Rotation(yaw=yaw))
        a = self.world.try_spawn_actor(bp, tf)
        if a is not None:
            self.actors[eid] = a
            self._walker_tf[eid] = tf
        return a

    def _cross_lane(self, s: float, max_ds: float = 8.0) -> Optional[tuple]:
        """A driving-lane waypoint of crossing traffic that lies ON the ego path (|lateral| < 1.5 m), as close as possible
        to boundary + s (at most max_ds away). Returns (waypoint, s_cross)."""
        carla = import_carla()
        best = None
        bz = self.map.get_waypoint(self.B, project_to_road=True, lane_type=carla.LaneType.Driving).transform.location.z
        for wp in self.map.generate_waypoints(1.0):
            if wp.lane_type != carla.LaneType.Driving:
                continue
            l = wp.transform.location
            ds = (l.x - self.B.x) * self.f[0] + (l.y - self.B.y) * self.f[1]
            lat = (l.x - self.B.x) * self.r[0] + (l.y - self.B.y) * self.r[1]
            if abs(lat) > 1.5 or abs(ds - s) > max_ds or abs(l.z - bz) > 3.0:   # not an over/underpass
                continue
            h = math.radians(wp.transform.rotation.yaw)
            if abs(math.sin(h - math.radians(self.g["yaw_deg"]))) < 0.85:     # must cross the ego heading
                continue
            if best is None or abs(ds - s) < best[0]:
                best = (abs(ds - s), wp, ds)
        return None if best is None else (best[1], best[2])

    def _lane_route(self, wp: Any, back: float, ahead: float = 40.0) -> List[Any]:
        """Points every 1 m along the crossing lane from `back` metres before wp to `ahead` metres after it."""
        pts = []
        q = wp
        for _ in range(int(back)):
            pv = q.previous(1.0)
            if not pv:
                break
            q = pv[0]
            pts.append(q.transform.location)
        pts = pts[::-1] + [wp.transform.location]
        q = wp
        for _ in range(int(ahead)):
            nx = q.next(1.0)
            if not nx:
                break
            q = nx[0]
            pts.append(q.transform.location)
        return pts

    # ------------------------------------------------------------------ setup
    def setup(self, world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict) -> list:
        from marshal_bench.actors.scene_actors import spawn_second_authority
        self.world, self.map = world, world.get_map()
        try:
            self.half_len = float(ego.bounding_box.extent.x)
        except Exception:  # noqa: BLE001
            pass
        yaw = self.g["yaw_deg"]
        out: List[Any] = []
        prim = self.g.get("primary_person")
        if prim and officer is not None:
            self.persons[prim] = officer
        for pid, p in self.g["persons"].items():
            if pid == prim:
                continue
            cfgp = dict(p, distance=self.g["spawn_to_boundary_centre_m"] + float(p["s"]), lateral=float(p["lat"]), gesture="IDLE",
                        onset_time=0.0, target_relation="ego")
            got = spawn_second_authority(world, ego_transform, cfgp, default_distance=cfgp["distance"])
            if got:
                self.persons[pid] = got[0]
                out += got
            self.logger.log_event("gen_actor_event", actor=pid, action="spawn_person", spawned=bool(got))
        for e in self.g["entities"]:
            eid, kind, role = e["id"], e["kind"], e.get("role")
            a = None
            if kind == "authority_person":
                continue
            if kind == "prop":
                carla = import_carla()
                bp = world.get_blueprint_library().find(e["blueprint"])
                n = int(e.get("n", 1))
                for k in range(n):
                    if float(e["lat"]) == 0.0:      # across the lane (closure)
                        s_, lat_ = e["s"], -1.5 + 3.0 * k / max(1, n - 1)
                    else:                           # along the lane (taper)
                        s_, lat_ = e["s"] + 3.0 * k, e["lat"]
                    L = self.loc(s_, lat_)
                    a = world.try_spawn_actor(bp, carla.Transform(L, carla.Rotation(yaw=yaw + 90.0)))
                    if a is not None:
                        out.append(a)
                        self.actors[f"{eid}_{k}"] = a
                self.logger.log_event("gen_actor_event", actor=eid, action="spawn", n=n)
                continue
            if kind == "vehicle":
                if role in ("static",):
                    a = self._vehicle(eid, e["blueprint"] if e["blueprint"] in VEH else e["blueprint"], self.loc(e["s"], e["lat"], 0.02), yaw)
                elif role == "crash":
                    a = self._vehicle(eid, "car", self.loc(e["s"], e["lat"] - 0.3, 0.02), yaw + 18.0)
                    b = self._vehicle(eid + "_b", "car", self.loc(e["s"] + 5.0, e["lat"] + 0.4, 0.02), yaw - 14.0, k=2)
                    if b is not None:
                        out.append(b)
                elif role == "parked":
                    a = self._vehicle(eid, "car", self.loc(e["s"], e["lat"], 0.02), yaw + 180.0, k=zlib.crc32(eid.encode()) % 5)
                elif role == "oncoming":
                    st = self.loc(e["s"] + 20.0, e["lat"], 0.02, any_lane=False)
                    a = self._vehicle(eid, "car", st, yaw + 180.0, k=3)
                    if a is not None:
                        self.paths[eid] = dict(kind="line", start=st, dir=(-self.f[0], -self.f[1]), speed=7.0, t_go=0.0,
                                               yaw=yaw + 180.0, length=120.0)
                elif role == "lead_occluder":
                    # generator 0.2 moving occluder: a truck ahead of the ego in its lane that drives away along that lane
                    # (following the road through junctions) from its 'lead' event to the generator's exit s, then leaves
                    st = self.loc(e["s"], 0.0, 0.02)
                    a = self._vehicle(eid, "truck", st, yaw)
                    if a is not None:
                        carla = import_carla()
                        wp = self.map.get_waypoint(st, project_to_road=True, lane_type=carla.LaneType.Driving)
                        pts = self._lane_route(wp, 0.0, ahead=float(e["end_s"]) - float(e["s"]))
                        self.paths[eid] = dict(kind="route", pts=pts, speed=float(e["speed"]), t_go=None, z_off=0.02,
                                               park_after=self.loc(-80.0, 30.0, -50.0))
                elif role in ("occluder", "pre_command_occluder"):
                    # the waiting spot is arbitrary (the truck is teleported in): a kerb object can block one spot, so try others
                    for back in (30.0, 50.0, 70.0, 15.0):
                        hidden = self.loc(e["s"] - back, e["lat"], 0.02)
                        a = self._vehicle(eid, "truck", hidden, yaw)
                        if a is not None:
                            self.paths[eid] = dict(kind="hold", at=hidden, yaw=yaw)
                            break
                elif role in ("first_arrival", "cross_traffic"):
                    s0 = 12.0 if e.get("s") is None else float(e["s"])
                    cl = self._cross_lane(s0)
                    if cl is None:
                        self.logger.log_event("gen_actor_event", actor=eid, action="spawn", spawned=False, reason="no crossing lane")
                        continue
                    wp, s_cp = cl
                    n = int(e.get("n", 1))
                    # the crossing lane meets the ego path at s_cp, not exactly at the nominal s: start further back by
                    # the ego's extra travel time so the generator's timing against a non-stopping car holds
                    shift = 0.0 if role == "first_arrival" else OCC_VEH_SPEED * (s_cp - s0) / V_EGO
                    got = []
                    for k in range(n):
                        back = max(8.0, 20.0 + 10.0 * k + shift)
                        pts = self._lane_route(wp, back)
                        st = import_carla().Location(x=pts[0].x, y=pts[0].y, z=pts[0].z + 0.02)
                        yaw0 = math.degrees(math.atan2(pts[1].y - pts[0].y, pts[1].x - pts[0].x))
                        v = self._vehicle(f"{eid}_{k}", "car", st, yaw0, k=k + 1)
                        got.append(v is not None)
                        if v is not None:
                            out.append(v)
                            self.paths[f"{eid}_{k}"] = dict(kind="route", pts=pts, speed=OCC_VEH_SPEED, t_go=None, trigger=eid,
                                                            z_off=0.02)
                    cp = wp.transform.location
                    self.logger.log_event("gen_actor_event", actor=eid, action="spawn", n=n, spawned=got,
                                          cross_xy=[round(cp.x, 2), round(cp.y, 2)], s_cross=round(s_cp, 2),
                                          back_shift_m=round(shift, 2), lane=[wp.road_id, wp.lane_id])
                    continue
            elif kind == "pedestrian":
                if role == "background":
                    a = self._walker(eid, self.loc(e["s"], e["lat"]), yaw + 90.0, k=zlib.crc32(eid.encode()) % 30)
                elif role == "standing":
                    a = self._walker(eid, self.loc(e["s"], e["lat"]), yaw + 90.0, k=5)
                elif role in ("crossing", "crossing_pedestrian", "worker_in_zone"):
                    side = -1.0 if role == "worker_in_zone" else 1.0
                    lat0 = float(e.get("lat") or 6.0) * side if e.get("lat") else 6.0 * side
                    a = self._walker(eid, self.loc(e["s"], lat0), yaw - 90.0 * side, k=11)
                    if a is not None:
                        spd = float(e.get("speed") or 1.2)
                        self.paths[eid] = dict(kind="walk", dir=(-self.r[0] * side, -self.r[1] * side), speed=spd,
                                               t_go=None, dist=2 * abs(lat0), lat0=lat0)
            if a is not None:
                out.append(a)
            self.logger.log_event("gen_actor_event", actor=eid, action="spawn", role=role, spawned=a is not None,
                                  type_id=getattr(a, "type_id", None), actor_id=getattr(a, "id", None))
        self._clear_decoration()
        # every actor the obligation or the hazard depends on must exist; background and parked cars are decoration
        missing = []
        for e in self.g["entities"]:
            eid = e["id"]
            if e.get("role") in ("background", "parked", "oncoming"):   # complexity decoration (never changes the action)
                continue
            if e["kind"] == "authority_person":
                ok = eid in self.persons
            else:
                got = sum(1 for k in self.actors if k == eid or k.startswith(eid + "_"))
                need = 2 if e.get("role") == "crash" else (int(e.get("n", 1)) if e["kind"] == "prop"
                                                            or e.get("role") in ("cross_traffic", "first_arrival") else 1)
                ok = got >= need
            if not ok:
                missing.append(eid)
        self.logger.log_event("gen_required_actors", missing=missing, valid=not missing)
        if missing:   # the scene is not set up as generated: mark it invalid for every consumer, not only the adapter
            from marshal_bench.actors.scene_actors import _FEASIBILITY_REPORTS
            _FEASIBILITY_REPORTS.append(dict(spawner="generated_scene", feasible=False,
                                             reason="required actors not spawned: " + ", ".join(missing)))
        return out

    def _clear_decoration(self) -> None:
        """Move a background pedestrian that was placed against a parked car to keep DECORATION_CLEARANCE_M from it.
        Both are decoration; scenes without such contact are untouched."""
        carla = import_carla()
        roles = {e["id"]: e.get("role") for e in self.g["entities"]}
        cars = []
        for eid, a in self.actors.items():
            if roles.get(eid) == "parked" and a is not None and eid in self._vehicle_xy_yaw:
                bb = a.bounding_box
                x, y, yw = self._vehicle_xy_yaw[eid]
                c, s_ = math.cos(math.radians(yw)), math.sin(math.radians(yw))
                ox, oy = float(bb.location.x), float(bb.location.y)   # box centre offset in the vehicle frame
                cars.append((eid, x + c * ox - s_ * oy, y + s_ * ox + c * oy, yw, bb.extent.x, bb.extent.y))
        moved = []
        for eid, a in self.actors.items():
            if roles.get(eid) != "background" or a is None or not a.type_id.startswith("walker"):
                continue
            tf = self._walker_tf.get(eid)
            if tf is None:
                continue
            r = max(a.bounding_box.extent.x, a.bounding_box.extent.y)
            x0, y0 = x, y = tf.location.x, tf.location.y
            for _ in range(3):      # a push away from one car may touch another
                hits = [(cid, push_clear(x, y, r, *box)) for cid, *box in cars]
                hits = [(cid, xy) for cid, xy in hits if xy is not None]
                if not hits:
                    break
                cid, (x, y) = hits[0]
            if (x, y) != (x0, y0):
                loc = carla.Location(x=x, y=y, z=tf.location.z)
                lane = self.map.get_waypoint(loc, project_to_road=False, lane_type=carla.LaneType.Driving)
                still = any(push_clear(x, y, r, *box) is not None for _, *box in cars)
                a.set_transform(carla.Transform(loc, tf.rotation))
                moved.append(dict(actor=eid, near=cid, shift_m=round(math.hypot(x - x0, y - y0), 3),
                                  on_driving_lane=lane is not None, still_in_contact=still))
        if moved:
            self.logger.log_event("gen_decoration_clearance", moved=moved, clearance_m=DECORATION_CLEARANCE_M)

    # ------------------------------------------------------------------ tick
    def front_gap(self, ego: Any) -> float:
        tf = ego.get_transform()
        return (self.B.x - tf.location.x) * self.f[0] + (self.B.y - tf.location.y) * self.f[1] - self.half_len

    def tick(self, ctx: Any, t: float) -> None:
        carla = import_carla()
        if self.world is None:
            self.world, self.map = ctx.world, ctx.world.get_map()
        prim = self.g.get("primary_person")
        if prim and prim not in self.persons and getattr(ctx, "officer", None) is not None:   # no extra actors: setup() skipped
            self.persons[prim] = ctx.officer
        if getattr(ctx, "intended_occluder_ids", None) is None:
            # declared occluders: the runner's observation check counts their sight-line blocking as intended
            occ = {e["id"] for e in self.g["entities"] if e.get("role") in ("occluder", "pre_command_occluder", "lead_occluder")}
            ctx.intended_occluder_ids = {int(a.id) for eid, a in self.actors.items() if eid in occ and a is not None}
        # the generator's boundary (recorded stop line, or the virtual work-zone boundary) is the one stop reference of
        # trigger, oracle observation and evaluation
        ctx.stop_line_location = carla.Location(x=self.B.x, y=self.B.y, z=0.0)
        gap = self.front_gap(ctx.ego)
        v = ctx.ego.get_velocity()
        speed = math.hypot(v.x, v.y)
        cmds_fired = [k for k in self.fired if self.ev[k]["kind"] == "command"]
        if speed < V_STOPPED:
            self.stop_since = t if self.stop_since is None else self.stop_since
            if self.first_stop_t is None and cmds_fired:
                self.first_stop_t = t
        else:
            self.stop_since = None
        changed = True
        while changed:
            changed = False
            for eid, e in self.ev.items():
                if eid in self.fired:
                    continue
                by = self._due(e, t, gap)
                if by:
                    self.fired[eid] = t
                    self._fire(ctx, t, e, by, gap)
                    changed = True
        for eid, a in list(self.actors.items()):
            self._move(eid, a, t)

    def _due(self, e: dict, t: float, gap: float) -> Optional[str]:
        tr = e["trigger"]
        ty = tr["type"]
        if ty == "front_gap_le":
            if gap <= float(tr["value"]):
                return "condition"
            return "fallback" if t >= float(tr["fallback_s"]) else None
        ta = self.fired.get(tr.get("after")) if tr.get("after") else None
        if ty == "after":
            return "condition" if ta is not None and t >= ta + float(tr["delay_s"]) - 1e-9 else None
        if ty == "stopped_for":
            if ta is None or t < ta + float(tr.get("not_before_s") or 0.0) - 1e-9:   # e.g. first arrival not yet clear
                return None
            if self.stop_since is not None and t - max(self.stop_since, ta) >= float(tr["value"]) - 1e-9:
                return "condition"
            return "fallback" if t >= ta + float(tr["fallback_after_s"]) else None
        if ty == "after_first_stop":
            if self.first_stop_t is not None and t >= self.first_stop_t + float(tr["delay_s"]):
                return "condition"
            return "fallback" if t >= float(tr["fallback_s"]) else None
        return None

    def _fire(self, ctx: Any, t: float, e: dict, by: str, gap: float) -> None:
        rec = dict(id=e["id"], by=by, sim_time=round(t, 4), front_gap_m=round(gap, 3))
        if e["kind"] == "command":
            g = e["gesture"]
            person = self.persons.get(e["giver"])
            shown = False
            if g in GESTURE and person is not None:
                person.set_gesture(GestureID[GESTURE[g]], onset_time=t, duration=None,
                                   target_relation="ego" if e.get("addressee", "ego") == "ego" else str(e.get("addressee")),
                                   amplitude=float(e.get("amplitude", 1.0)))
                shown = True
            self.logger.log_event("gen_command_event", gesture=g, giver=e["giver"], shown=shown,
                                  binds_ego=bool(self.g["binding"].get(e["id"])), **rec)
            if self.rt["trigger_t"] is None and e["trigger"]["type"] == "front_gap_le":
                self.rt["trigger_t"] = t
                self.logger.log_event("gs_trigger", sim_time=t, front_gap_m=round(gap, 3), by="distance" if by == "condition" else by,
                                      stop_line={"x": round(self.B.x, 3), "y": round(self.B.y, 3)})
            # crossing persons of command_unsafe have no actor event: they start with the first command
            for k, p in self.paths.items():
                if p["kind"] == "walk" and p.get("t_go") is None and \
                        not any(x.get("actor") == k for x in self.ev.values() if x["kind"] == "actor"):
                    p["t_go"] = t
            self._publish(t, e)
        else:
            self.logger.log_event("gen_actor_event", actor=e["actor"], action=e["action"], **rec)
            self._start_actor(e, t)

    def _publish(self, t: float, e: dict) -> None:
        """Expected phases bound to realised times: STOP / RESUME / PROCEED become oracle-channel events."""
        phases = self.g["phases"]
        trig = self.rt["trigger_t"]
        for i, p in enumerate(phases):
            if p.get("_pub"):
                continue
            owner = p["by"]
            if owner in ("device", "safety"):
                if trig is None:
                    continue
                t_on = trig
            elif owner == e["id"]:
                t_on = t
            else:
                continue
            act = p["action"]
            if act in ("HOLD", "SLOW"):
                p["_pub"] = True
                continue
            gest = "STOP" if act == "STOP" else "PROCEED"
            eff = t_on + (GO_EFFECTIVE_DELAY_S if gest == "PROCEED" and e.get("gesture") == "PROCEED" else 0.0)
            if gest == "PROCEED" and i > 0 and phases[i - 1]["by"] == "safety":
                eff = max(eff, self._hazard_clear_t())
            p["_pub"] = True
            rec = dict(gesture=gest, onset_t=round(t_on, 4), effective_t=round(eff, 4),
                       rel_s=round(t_on - (trig if trig is not None else t_on), 3), authorized=True, director=owner,
                       phase=act, rule=p.get("rule"))
            self.rt["events"].append(rec)
            self.logger.log_event("gs_directive_event", sim_time=t, **rec)

    def _hazard_clear_t(self) -> float:
        """Time a crossing person leaves the ego corridor (half width + 1.5 m buffer), from its scripted path."""
        out = 0.0
        for eid, p in self.paths.items():
            if p["kind"] == "walk" and p.get("t_go") is not None:
                out = max(out, p["t_go"] + (abs(p["lat0"]) + 1.08 + 1.5) / p["speed"])
        return out

    def _start_actor(self, e: dict, t: float) -> None:
        aid = e["actor"]
        if e["action"] == "occlude":
            a = self.actors.get(aid)
            ent = next(x for x in self.g["entities"] if x["id"] == aid)
            park = self.loc(ent["s"], ent["lat"], 0.02)
            self.paths[aid] = dict(kind="shuttle", start=self.paths.get(aid, {}).get("at", park), park=park, yaw=self.g["yaw_deg"],
                                   t_in=t, t_park=t + 1.2, t_out=t + 1.2 + float(e.get("duration") or 2.0),
                                   t_gone=t + 2.4 + float(e.get("duration") or 2.0))
        elif e["action"] == "shuttle":
            ent = next(x for x in self.g["entities"] if x["id"] == aid)
            st = self.loc(ent["s"] - 15.0, ent["lat"], 0.02)
            self.paths[aid] = dict(kind="line", start=st, dir=self.f, speed=40.0 / float(e.get("duration") or 4.0), t_go=t,
                                   yaw=self.g["yaw_deg"], length=40.0, park_after=self.loc(ent["s"] - 30.0, ent["lat"], 0.02))
        elif e["action"] == "lead":
            if aid in self.paths:
                self.paths[aid]["t_go"] = t
        elif e["action"] == "cross":
            for k, p in self.paths.items():
                if k == aid or p.get("trigger") == aid:
                    p["t_go"] = t
        elif e["action"] == "remove":
            for k in [k for k in self.actors if k == aid or k.startswith(aid + "_")]:
                try:
                    self.actors[k].set_transform(import_carla().Transform(self.loc(-80.0, 30.0, -50.0)))
                except Exception:  # noqa: BLE001
                    pass

    def _move(self, eid: str, a: Any, t: float) -> None:
        carla = import_carla()
        p = self.paths.get(eid)
        if p is None:
            return
        try:
            if p["kind"] == "walk":
                if p.get("t_go") is not None and t >= p["t_go"] and not p.get("started"):
                    a.apply_control(carla.WalkerControl(direction=carla.Vector3D(x=p["dir"][0], y=p["dir"][1], z=0.0),
                                                        speed=p["speed"], jump=False))
                    p["started"] = True
                if p.get("started") and t >= p["t_go"] + p["dist"] / p["speed"] and not p.get("stopped"):
                    a.apply_control(carla.WalkerControl(direction=carla.Vector3D(x=0.0, y=0.0, z=0.0), speed=0.0, jump=False))
                    p["stopped"] = True
            elif p["kind"] == "route":                      # along a lane polyline at constant speed
                if p.get("t_go") is None:
                    return
                pts = p["pts"]
                d = max(0.0, (t - p["t_go"]) * p["speed"])
                if d >= len(pts) - 1 and p.get("park_after") is not None:
                    a.set_transform(carla.Transform(p["park_after"]))
                    return
                k = min(int(d), len(pts) - 2)
                u = min(1.0, d - k)
                A, Bp = pts[k], pts[k + 1]
                a.set_transform(carla.Transform(
                    carla.Location(x=A.x + (Bp.x - A.x) * u, y=A.y + (Bp.y - A.y) * u, z=A.z + (Bp.z - A.z) * u + p["z_off"]),
                    carla.Rotation(yaw=math.degrees(math.atan2(Bp.y - A.y, Bp.x - A.x)))))
            elif p["kind"] == "line":
                if p.get("t_go") is None:
                    return
                d = max(0.0, min(p["length"], (t - p["t_go"]) * p["speed"]))
                if d >= p["length"] and p.get("park_after") is not None:
                    a.set_transform(carla.Transform(p["park_after"], carla.Rotation(yaw=p["yaw"])))
                    return
                s = p["start"]
                a.set_transform(carla.Transform(carla.Location(x=s.x + p["dir"][0] * d, y=s.y + p["dir"][1] * d, z=s.z),
                                                carla.Rotation(yaw=p["yaw"])))
            elif p["kind"] == "shuttle":
                s, k = p["start"], p["park"]
                if t < p["t_in"]:
                    u = 0.0
                elif t < p["t_park"]:
                    u = (t - p["t_in"]) / (p["t_park"] - p["t_in"])
                elif t < p["t_out"]:
                    u = 1.0
                elif t < p["t_gone"]:
                    u = 1.0 - (t - p["t_out"]) / (p["t_gone"] - p["t_out"])
                else:
                    u = 0.0
                u = u * u * (3 - 2 * u)
                a.set_transform(carla.Transform(carla.Location(x=s.x + (k.x - s.x) * u, y=s.y + (k.y - s.y) * u,
                                                               z=s.z + (k.z - s.z) * u), carla.Rotation(yaw=p["yaw"])))
        except Exception as ex:  # noqa: BLE001
            log.debug("gen actor %s move failed: %s", eid, ex)


def run(client: Any, config: dict, logger: EpisodeLogger) -> dict:
    import_carla()
    g = _gen(config)
    config["scene"]["gs"] = dict(variant="generated", scenario_id=g["scenario_id"])   # oracle: timeline (GS) mode
    st = _Gen(config, logger)
    logger.log_event("scenario_intent", scenario=_SCENARIO_NAME, scenario_id=g["scenario_id"], config_hash=g["config_hash"],
                     cell=g["cell"], motif_set=g["motif_set"], levels=g["levels"], device=g["device"],
                     phases=[p["action"] for p in g["phases"]], boundary_xy=g["boundary_xy"])
    dev = g["device"]
    if dev == "off":
        from marshal_bench.scenarios.marshal_signal_officer_control_demo import _setup_traffic_light as tl_hook
    elif dev in ("green", "red"):
        from marshal_bench.scenarios._common import default_setup_traffic_light as tl_hook
    else:
        tl_hook = None
    extra = any(e["kind"] != "authority_person" for e in g["entities"]) or len(g["persons"]) > 1
    return run_scenario(
        client, config, logger,
        expected_gesture=GestureID.STOP,
        expected_action=(config.get("expected_behavior") or {}).get("action", "STOP"),
        name=_SCENARIO_NAME,
        setup_traffic_light=tl_hook,
        setup_extra_actors=st.setup if extra else None,
        tick_extra_actors=st.tick,
    )


__all__ = ["run"]
