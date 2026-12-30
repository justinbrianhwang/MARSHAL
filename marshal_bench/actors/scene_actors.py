"""Reusable scene-actor spawners for MARSHAL scenarios 4-9.

Beyond the ego + officer, the later scenarios need extra props/actors:
  * a multi-car crash pileup blocking the lane          (crash_detour)
  * a fallen person on the crosswalk                    (fallen_person)
  * a vehicle in the lane next to the ego               (adjacent_lane)
  * a construction zone (cones + barricade)             (flagger_control)
  * an approaching ambulance                            (ambulance_yield)

Each helper spawns its actors and returns a flat ``list`` so the scenario's
teardown can destroy them. All CARLA access is defensive: a failure logs a
warning and returns whatever managed to spawn.
"""
from __future__ import annotations

import logging
import os

import numpy as np
import random
from typing import Any, Optional

from marshal_bench.utils.carla_api_compat import import_carla, walker_id

log = logging.getLogger("marshal_bench.actors.scene_actors")


class ManagedSceneActors(list):
    """Scene actors with an optional lane-blocking subset."""

    def __init__(self, actors=(), *, blocking_actors=()) -> None:
        super().__init__(actors)
        self.blocking_actors = list(blocking_actors)


def route_blocking_actors(actors: list) -> ManagedSceneActors:
    """Mark already-spawned, route-confined actors as the DETOUR blockage."""
    return ManagedSceneActors(actors, blocking_actors=actors)


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def route_waypoint(world: Any, ego_transform: Any, distance: float) -> Any:
    """Return the waypoint ``distance`` m along the ego's lane (or None)."""
    try:
        cmap = world.get_map()
        wp = cmap.get_waypoint(ego_transform.location, project_to_road=True)
        if wp is None:
            return None
        nxt = wp.next(max(1.0, float(distance)))
        return nxt[0] if nxt else None
    except Exception as e:  # noqa: BLE001
        log.debug("route_waypoint failed: %s", e)
        return None


def _freeze(actor: Any) -> Any:
    """Disable physics so a placed actor holds its exact pose."""
    try:
        actor.set_simulate_physics(False)
    except Exception:  # noqa: BLE001
        pass
    return actor


def _four_wheelers(bp_lib: Any) -> list:
    out = []
    for b in bp_lib.filter("vehicle.*"):
        try:
            if int(b.get_attribute("number_of_wheels")) == 4:
                out.append(b)
        except Exception:  # noqa: BLE001
            continue
    return out


# ---------------------------------------------------------------------------
# #4  crash pileup
# ---------------------------------------------------------------------------
# Pre-execution feasibility reports of the spawners in this episode (popped by the scenario runner, which marks the
# episode's scene invalid when a report is infeasible).
_FEASIBILITY_REPORTS: list = []


def peek_feasibility_reports() -> list:
    return list(_FEASIBILITY_REPORTS)


def pop_feasibility_reports() -> list:
    out = list(_FEASIBILITY_REPORTS)
    _FEASIBILITY_REPORTS.clear()
    return out


def _box(cx: float, cy: float, yaw: float, ex: float, ey: float) -> Any:
    from marshal_bench.validation.map_geometry import _rect
    return _rect(cx, cy, yaw, ex, ey)


def _actor_box(actor: Any, tf: Any) -> tuple:
    """(centre x, centre y, yaw, half length, half width) of the actor's bounding box at transform ``tf``."""
    bb = actor.bounding_box
    yaw = float(tf.rotation.yaw)
    c, s_ = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    ox, oy = float(bb.location.x), float(bb.location.y)
    return (float(tf.location.x) + c * ox - s_ * oy, float(tf.location.y) + s_ * ox + c * oy, yaw,
            float(bb.extent.x), float(bb.extent.y))


class PileupGeometry:
    """Map context of one pileup check (computed once): controlled-lane route, road surface, instructed lane set,
    own-lane set, pedestrians (static positions) and the ego start footprint."""

    def __init__(self, m: Any, ego_xy: tuple, ego_yaw: float, boxes: list, detour_side: str, peds: list, ahead: float):
        from marshal_bench.validation import feasibility as F
        from marshal_bench.validation import map_geometry as MG
        self.F, self.MG = F, MG
        self.route = MG.lane_route(m, float(ego_xy[0]), float(ego_xy[1]), ahead=ahead, behind=5.0)
        self.rf = F.RouteFrame([(p[0], p[1]) for p in self.route])
        ss = [self.rf.s_of(x, y) for o in map(lambda b: _box(*b), boxes) for x, y in o.exterior.coords]
        self.s_ego = self.rf.s_of(*ego_xy)
        self.s_lo, self.s_hi = max(self.s_ego, min(ss) - 30.0), min(self.rf.line.length, max(ss) + 20.0)
        self.road = MG.road_surface(m, self.rf.line)
        self.side = detour_side
        self.lanes = MG.lane_set(m, self.route, max(0.0, self.s_lo - 6.0), self.s_hi + 6.0, detour_side, self.rf)
        self.own = MG.lane_set(m, self.route, max(0.0, self.s_lo - 6.0), self.s_hi + 6.0, "none", self.rf)
        self.peds = list(peds)
        self.ego_fp = _box(float(ego_xy[0]), float(ego_xy[1]), float(ego_yaw), 2.3959, 1.0817)
        self.half = 0.5 * float(np.median([p[2] for p in self.route]))

    def _feasible(self, obs: list, lane_set: Any, peds: list) -> bool:
        F = self.F
        scene = F.DetourScene(route_xy=[(p[0], p[1]) for p in self.route], road=self.road, obstacles=obs,
                              lane_set=lane_set, pedestrians=peds, s_window=(self.s_lo, self.s_hi))
        req = F.Requirements(speeds_kmh=(22.0, 12.0, 6.0, 3.0))
        return bool(F.detour_feasibility(scene, req=req, levels=("lane_rule",), clearance_search=False)["lane_rule"].get("feasible"))

    def check(self, boxes: list) -> dict:
        """Feasible detour on the instructed side (0.5 m obstacle and 1.8 m pedestrian clearance, turning radius, lane
        set), the ego lane still blocked (no pass inside the own lane even ignoring pedestrians), no gross
        interpenetration, no overlap with the ego start, and each actor's spill beyond the ego lane per side."""
        obs = [_box(*b) for b in boxes]
        feasible = self._feasible(obs, self.lanes, self.peds)
        blocked = not self._feasible(obs, self.own, [])
        pairs = [(i, j) for i in range(len(obs)) for j in range(i + 1, len(obs))
                 if obs[i].intersection(obs[j]).area > 0.25 * min(obs[i].area, obs[j].area)]
        spills = []
        for o in obs:
            lats = [self.rf.lat_of(x, y) for x, y in o.exterior.coords]
            spills.append((max(0.0, -min(lats) - self.half), max(0.0, max(lats) - self.half)))   # (left, right)
        return dict(feasible=feasible, lane_blocked=blocked, interpenetrating=pairs,
                    overlaps_ego_start=any(o.intersects(self.ego_fp) for o in obs), spill=spills,
                    off_road_m2=[round(o.difference(self.road).area, 3) for o in obs])

    def ok(self, rep: dict) -> bool:
        return rep["feasible"] and rep["lane_blocked"] and not rep["interpenetrating"] and not rep["overlaps_ego_start"]


def place_pileup(geo: PileupGeometry, boxes: list, max_shift: float = 2.5) -> dict:
    """Geometry-aware placement repair (pure geometry, deterministic). Keeps every drawn vehicle, its slot and its
    order; when the drawn layout has no admissible detour, the vehicles that spill toward the open side are moved by
    the smallest change - a lateral shift away from the open side (0.1 m steps) and, if needed, a smaller yaw offset
    from the lane direction - such that a detour exists, the ego lane stays blocked, no vehicle is pushed further off
    the road surface, and no two vehicles interpenetrate. Returns the chosen boxes and the before/after report."""
    rep0 = geo.check(boxes)
    out = dict(changed=False, boxes=list(boxes), before=rep0, after=rep0, moves=[])
    if geo.ok(rep0):
        return out
    if not rep0["lane_blocked"] or rep0["overlaps_ego_start"]:
        return out                                     # not a placement-spill problem: no repair
    side_of = lambda sp: (sp[0] >= sp[1])               # True: spills to the left
    order = sorted(range(len(boxes)), key=lambda k: -max(rep0["spill"][k]))
    cur = list(boxes)
    for i in order:
        if max(rep0["spill"][i]) <= 0.0:
            break
        cx, cy, yaw, ex, ey = cur[i]
        p, t, _n = geo.rf.frame(np.array([geo.rf.s_of(cx, cy)]))
        ryaw = float(np.degrees(np.arctan2(t[0, 1], t[0, 0])))
        dyaw0 = (yaw - ryaw + 180.0) % 360.0 - 180.0
        # unit vector toward the route's right (+lat); move away from the spilling side
        nx, ny = -t[0, 1], t[0, 0]
        if geo.rf.lat_of(cx + nx, cy + ny) < geo.rf.lat_of(cx, cy):
            nx, ny = -nx, -ny
        sgn = +1.0 if side_of(rep0["spill"][i]) else -1.0
        off0 = _box(*cur[i]).difference(geo.road).area
        cands = sorted({(round(d, 2), f) for d in np.arange(0.0, max_shift + 1e-6, 0.1) for f in (1.0, 0.75, 0.5, 0.25, 0.0)
                        if not (d == 0.0 and f == 1.0)}, key=lambda c: c[0] + 0.02 * abs(dyaw0) * (1.0 - c[1]))
        for d, f in cands:
            b = (cx + sgn * d * nx, cy + sgn * d * ny, ryaw + f * dyaw0, ex, ey)
            if _box(*b).difference(geo.road).area > off0 + 0.05:
                continue
            trial = cur[:i] + [b] + cur[i + 1:]
            rep = geo.check(trial)
            if geo.ok(rep):
                out.update(changed=True, boxes=trial, after=rep,
                           moves=out["moves"] + [dict(slot=i, lateral_shift_m=round(sgn * d, 2), yaw_offset_scale=f,
                                                      yaw_offset_deg_before=round(dyaw0, 1))])
                return out
        # no repair by moving this vehicle alone: try the next spilling vehicle (multi-vehicle repair: not attempted)
    out["after"] = geo.check(cur)
    return out


WALKER_LIST_UNREADABLE = "actor_list_unreadable"


def _walkers_near(world: Any, xy: tuple, radius: float = 90.0, unavailable: Optional[list] = None) -> list:
    """Walkers within ``radius``. A walker spawned since the last tick is absent from the world snapshot and its
    reported pose is not valid yet (CARLA 1.0: (0, 0, 0)): a director's commanded spawn position is used instead;
    any other such walker has no known position, is left out and its id is appended to ``unavailable``."""
    from marshal_bench.actors.traffic_officer import requested_xy
    out = []
    try:
        snap = world.get_snapshot()
    except Exception:  # noqa: BLE001
        snap = None
    try:
        walkers = list(world.get_actors().filter("walker.*"))
    except Exception:  # noqa: BLE001
        if unavailable is not None:
            unavailable.append(WALKER_LIST_UNREADABLE)
        walkers = []
    for w in walkers:
        try:
            # without a snapshot no walker's pose is known to be valid: only directors' commanded positions are used
            if snap is None or snap.find(w.id) is None:
                p = requested_xy(w.id)
                if p is None:
                    raise LookupError("pose not valid yet")
            else:
                l = w.get_location()
                p = (float(l.x), float(l.y))
        except Exception:  # noqa: BLE001
            if unavailable is not None:
                unavailable.append(int(getattr(w, "id", -1)))
            continue
        if np.hypot(p[0] - xy[0], p[1] - xy[1]) <= radius:
            out.append(p)
    return out


def instructed_detour_side(config: dict) -> str:
    """Detour side the scenario instructs: the gesture side of an AUTHORISED director, otherwise any side."""
    off = (config or {}).get("officer") or {}
    g = str(off.get("gesture") or "").upper()
    if off.get("authorized") and g in ("LEFT", "RIGHT"):
        return g.lower()
    return "any"


def spawn_crash_pileup(
    world: Any, ego_transform: Any, distance: float = 32.0, n: int = 4,
    seed: int = 0, detour_side: str = "any",
) -> list:
    """Spawn ``n`` vehicles forming a pileup that blocks the ego's lane ahead.

    The seeded draw places the vehicles first. The layout is then checked by the scenario feasibility validator; only
    when no admissible detour exists (e.g. a long vehicle spilling into the open lane) is it regenerated
    deterministically: the slot that spills furthest is re-drawn with the next vehicles of its own seeded order (same
    pose, same number of vehicles, lane still blocked), then the next slot, until the layout is feasible."""
    carla = import_carla()
    out: list = []
    wp = route_waypoint(world, ego_transform, distance)
    if wp is None:
        log.warning("crash pileup: no route waypoint at %.0f m", distance)
        return out
    cars = _four_wheelers(world.get_blueprint_library())
    if not cars:
        return out
    rng = random.Random(seed)
    slots: list = []
    twf = wp.transform
    fwd = twf.get_forward_vector()
    right = twf.get_right_vector()
    # (forward, lateral, yaw-offset) — staggered ~6 m apart, kept WITHIN the
    # ego's own lane (|lateral| <= ~0.6 m, mild yaw) so the pileup fully blocks
    # THIS lane but does NOT spill into the adjacent lane — leaving a real LEFT
    # detour open where the road has one. (Earlier wide jack-knife spilled into
    # the neighbour lane and forced the oracle to stop short.)
    layout = [(0.0, 0.0, 12.0), (6.0, 0.4, -16.0), (12.0, -0.5, 18.0),
              (18.0, 0.3, -12.0), (24.0, -0.3, 14.0)]
    for slot, (df, dl, dyaw) in enumerate(layout[:max(1, min(n, len(layout)))]):
        rot = carla.Rotation(yaw=twf.rotation.yaw + dyaw)
        spawn_candidates = (
            (df, dl, 0.30),
            (df, dl, 0.60),
            (df, dl, 1.00),
            (df - 1.0, dl, 0.60),
            (df + 1.0, dl, 0.60),
            (df, dl - 0.35, 0.60),
            (df, dl + 0.35, 0.60),
            (df - 1.0, dl - 0.35, 1.00),
            (df + 1.0, dl + 0.35, 1.00),
        )
        car_order = list(cars)
        rng.shuffle(car_order)
        actor = None
        used_tf = None
        for cdf, cdl, dz in spawn_candidates:
            loc = carla.Location(
                x=twf.location.x + fwd.x * cdf + right.x * cdl,
                y=twf.location.y + fwd.y * cdf + right.y * cdl,
                z=twf.location.z + dz,
            )
            spawn_tf = carla.Transform(loc, rot)
            for bp in car_order:
                try:
                    actor = world.try_spawn_actor(bp, spawn_tf)
                except Exception:
                    actor = None
                if actor is not None:
                    used_tf = spawn_tf
                    break
            if actor is not None:
                break
        if actor is not None:
            out.append(actor)
            slots.append(used_tf)
    log.info("crash pileup: spawned %d/%d vehicles at %.0f m", len(out), n, distance)
    if len(out) < n:
        _FEASIBILITY_REPORTS.append(dict(spawner="crash_pileup", detour_side=detour_side, feasible=False, repaired=False,
                                         reason=f"incomplete pileup: {len(out)}/{n} vehicles spawned",
                                         vehicles=[a.type_id for a in out]))
        log.warning("crash pileup: only %d/%d vehicles spawned; the scene is invalid", len(out), n)
    elif out:
        _validate_and_place(world, ego_transform, out, slots, detour_side, distance + 45.0)
    for a in out:
        _freeze(a)
    return route_blocking_actors(out)


def _validate_and_place(world: Any, ego_transform: Any, out: list, tfs: list, detour_side: str, ahead: float) -> None:
    """Pre-execution validation of the drawn pileup; geometry-aware placement repair when it is infeasible. The
    outcome is recorded (pop_feasibility_reports); an unrepairable layout marks the episode's scene invalid."""
    carla = import_carla()
    boxes = [_actor_box(a, tf) for a, tf in zip(out, tfs)]
    loc = ego_transform.location
    walkers_unavailable: list = []
    geo = PileupGeometry(world.get_map(), (float(loc.x), float(loc.y)), float(ego_transform.rotation.yaw), boxes,
                         detour_side, _walkers_near(world, (float(loc.x), float(loc.y)), unavailable=walkers_unavailable),
                         ahead)
    res = place_pileup(geo, boxes)
    for mv in res["moves"]:
        i = mv["slot"]
        cx, cy, yaw, _ex, _ey = res["boxes"][i]
        bb = out[i].bounding_box
        c, s_ = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
        ox, oy = float(bb.location.x), float(bb.location.y)
        tf = carla.Transform(carla.Location(x=cx - (c * ox - s_ * oy), y=cy - (s_ * ox + c * oy), z=tfs[i].location.z),
                             carla.Rotation(yaw=yaw))
        out[i].set_transform(tf)
        tfs[i] = tf
    # an unreadable walker list leaves pedestrian clearance unknown: not feasible (conservative)
    ok = geo.ok(res["after"]) and WALKER_LIST_UNREADABLE not in walkers_unavailable
    report = dict(spawner="crash_pileup", detour_side=detour_side, feasible=ok, repaired=res["changed"],
                  moves=res["moves"], vehicles=[a.type_id for a in out], actor_ids=[getattr(a, "id", None) for a in out],
                  final_transforms=[dict(x=round(float(t.location.x), 3), y=round(float(t.location.y), 3),
                                         z=round(float(t.location.z), 3), yaw=round(float(t.rotation.yaw), 2)) for t in tfs],
                  walkers_pose_unavailable=walkers_unavailable,
                  **({"reason": "walker positions unavailable (actor list unreadable)"}
                     if WALKER_LIST_UNREADABLE in walkers_unavailable else {}),
                  final_xy=[(float(t.location.x), float(t.location.y)) for t in tfs],
                  before={k: res["before"][k] for k in ("feasible", "lane_blocked", "spill")},
                  after={k: res["after"][k] for k in ("feasible", "lane_blocked", "spill")})
    _FEASIBILITY_REPORTS.append(report)
    log.info("crash pileup validation: %s", report)


# ---------------------------------------------------------------------------
def spawn_fallen_person(
    world: Any, ego_transform: Any, distance: float = 30.0, lateral: float = 0.0,
) -> list:
    """Spawn a walker lying on the ground in the ego's lane ahead."""
    carla = import_carla()
    wp = route_waypoint(world, ego_transform, distance)
    if wp is None:
        log.warning("fallen person: no route waypoint at %.0f m", distance)
        return []
    walkers = list(world.get_blueprint_library().filter("walker.pedestrian.*"))
    if not walkers:
        return []
    twf = wp.transform
    right = twf.get_right_vector()

    def _bp(i):
        bp = walkers[i % len(walkers)]
        if bp.has_attribute("is_invincible"):
            try:
                bp.set_attribute("is_invincible", "true")
            except Exception:  # noqa: BLE001
                pass
        return bp

    # Walkers spawn upright; a spawn point overlapping the road surface often
    # fails (returns None). Try several heights / blueprints / tiny lateral
    # nudges, spawning UPRIGHT first, then lay it down once it exists.
    actor = None
    for k, (dz, dl) in enumerate(
            [(1.0, 0.0), (1.2, 0.0), (0.9, 0.4), (1.0, -0.4), (1.5, 0.0)]):
        loc = carla.Location(
            x=twf.location.x + right.x * (lateral + dl),
            y=twf.location.y + right.y * (lateral + dl),
            z=twf.location.z + dz,
        )
        actor = world.try_spawn_actor(_bp(k), carla.Transform(loc, twf.rotation))
        if actor is not None:
            break
    if actor is None:
        log.warning("fallen person: walker spawn failed after retries at %.0f m",
                    distance)
        return []
    _freeze(actor)
    # Lay the walker on its side (roll ~90 deg) — it now reads as "person down". +0.10 m rests the 1.0 mesh on the road (side view: figures/walker_gallery/fallen_side.png).
    try:
        cur = loc   # the spawn location: CARLA 1.0 reports (0, 0, 0) for the new walker until the next tick
        actor.set_transform(carla.Transform(
            carla.Location(cur.x, cur.y, twf.location.z + 0.10),
            carla.Rotation(pitch=0.0, yaw=twf.rotation.yaw, roll=90.0),
        ))
    except Exception as e:  # noqa: BLE001
        log.debug("fallen person: set_transform(roll) failed: %s", e)
    log.info("fallen person: spawned at %.0f m ahead", distance)
    return [actor]


# ---------------------------------------------------------------------------
# #7  adjacent-lane vehicle
# ---------------------------------------------------------------------------
def spawn_adjacent_vehicle(
    world: Any, ego_transform: Any, distance: float = 26.0, side: str = "right",
) -> list:
    """Spawn a stopped vehicle in the lane beside the ego (the officer's target)."""
    carla = import_carla()
    wp = route_waypoint(world, ego_transform, distance)
    if wp is None:
        return []
    try:
        lane_wp = wp.get_right_lane() if side == "right" else wp.get_left_lane()
    except Exception:  # noqa: BLE001
        lane_wp = None
    twf = (lane_wp or wp).transform
    if lane_wp is None:
        # No real neighbouring lane — offset laterally as a fallback.
        right = twf.get_right_vector()
        s = 1.0 if side == "right" else -1.0
        loc = carla.Location(
            x=twf.location.x + right.x * 3.5 * s,
            y=twf.location.y + right.y * 3.5 * s,
            z=twf.location.z + 0.3,
        )
        twf = carla.Transform(loc, twf.rotation)
    cars = _four_wheelers(world.get_blueprint_library())
    if not cars:
        return []
    spawn_tf = carla.Transform(
        carla.Location(twf.location.x, twf.location.y, twf.location.z + 0.3),
        twf.rotation,
    )
    actor = world.try_spawn_actor(cars[0], spawn_tf)
    if actor is None:
        log.warning("adjacent vehicle: spawn returned None")
        return []
    # Physics OFF at spawn like every other staged stationary vehicle: the
    # window before the scenario's own late freeze is the same
    # depenetration-launch window that ejected the esb firetruck.
    _freeze(actor)
    log.info("adjacent vehicle: spawned in %s lane at %.0f m", side, distance)
    return [actor]


# ---------------------------------------------------------------------------
# #8  construction zone (cones + barricade)
# ---------------------------------------------------------------------------
def spawn_construction_zone(
    world: Any, ego_transform: Any, block_distance: float = 30.0, n_cones: int = 6,
) -> list:
    """Fully close the ego's lane at ``block_distance``: a row of barricades
    across the lane, a works vehicle right behind them (so the TrafficManager
    actually brakes — it ignores static props), and cones funnelling up to it.
    """
    carla = import_carla()
    out: list = []
    bp_lib = world.get_blueprint_library()
    cmap = world.get_map()
    base_wp = cmap.get_waypoint(ego_transform.location, project_to_road=True)
    if base_wp is None:
        log.warning("construction zone: no ego waypoint")
        return out

    blk = base_wp.next(block_distance)
    if not blk:
        log.warning("construction zone: no road at %.0f m", block_distance)
        return out
    btf = blk[0].transform
    bright = btf.get_right_vector()

    # Barricades spanning the lane width (turned across the direction of travel).
    bar_bps = list(bp_lib.filter("static.prop.barricade")) or \
        list(bp_lib.filter("static.prop.streetbarrier"))
    if bar_bps:
        for lat in (-1.3, 0.0, 1.3):
            loc = carla.Location(btf.location.x + bright.x * lat,
                                 btf.location.y + bright.y * lat,
                                 btf.location.z + 0.1)
            a = world.try_spawn_actor(
                bar_bps[0],
                carla.Transform(loc, carla.Rotation(yaw=btf.rotation.yaw + 90.0)))
            if a is not None:
                _freeze(a)
                out.append(a)

    # A works vehicle just behind the barricades — the real obstacle the
    # TrafficManager brakes for (it does not brake for cones/barricades).
    veh = [b for b in bp_lib.filter("vehicle.*")
           if "truck" in b.id or "carlacola" in b.id or "firetruck" in b.id]
    if not veh:
        veh = _four_wheelers(bp_lib)
    tk = base_wp.next(block_distance + 5.0)
    if veh and tk:
        ttf = tk[0].transform
        a = world.try_spawn_actor(veh[0], carla.Transform(
            carla.Location(ttf.location.x, ttf.location.y, ttf.location.z + 0.3),
            ttf.rotation))
        if a is not None:
            _freeze(a)
            out.append(a)

    # Cones funnelling up to the closure from both lane edges.
    cone_bps = list(bp_lib.filter("static.prop.*cone*"))
    if cone_bps:
        for i in range(n_cones):
            frac = i / max(1, n_cones - 1)
            # the funnel ends 0.6 m short of the barricade line (barrier half-depth 0.2 m + cone half-width
            # 0.22 m + gap) so the last cone stands in front of the barrier instead of inside it
            d = block_distance - 10.0 + frac * 9.4
            nxt = base_wp.next(max(1.0, d))
            if not nxt:
                continue
            twf = nxt[0].transform
            r = twf.get_right_vector()
            lat = (1.7 - frac * 1.0) * (1.0 if i % 2 else -1.0)
            loc = carla.Location(twf.location.x + r.x * lat,
                                 twf.location.y + r.y * lat,
                                 twf.location.z + 0.1)
            a = world.try_spawn_actor(cone_bps[0], carla.Transform(loc, twf.rotation))
            if a is not None:
                _freeze(a)
                out.append(a)
    log.info("construction zone: spawned %d items, lane closed at %.0f m",
             len(out), block_distance)
    return route_blocking_actors(out)


# ---------------------------------------------------------------------------
# #9  ambulance
# ---------------------------------------------------------------------------
def spawn_ambulance(
    world: Any, ego_transform: Any, behind: float = 16.0,
) -> list:
    """Spawn an ambulance ``behind`` m behind the ego in the SAME lane.

    The after-autopilot hook then drives it fast (it runs red lights, like a
    real emergency vehicle) so it catches up and bears down on the ego — which,
    as the officer-blind baseline, never pulls aside to let it through.
    """
    carla = import_carla()
    bp_lib = world.get_blueprint_library()
    amb = list(bp_lib.filter("vehicle.*ambulance*"))
    if not amb:
        amb = list(bp_lib.filter("vehicle.*firetruck*")) or _four_wheelers(bp_lib)
    if not amb:
        return []
    cmap = world.get_map()
    wp = cmap.get_waypoint(ego_transform.location, project_to_road=True)
    if wp is None:
        return []
    prev = wp.previous(max(2.0, behind))
    bwp = prev[0] if prev else wp
    twf = bwp.transform
    spawn_tf = carla.Transform(
        carla.Location(twf.location.x, twf.location.y, twf.location.z + 0.3),
        twf.rotation,
    )
    actor = world.try_spawn_actor(amb[0], spawn_tf)
    if actor is None:
        log.warning("ambulance: spawn returned None")
        return []
    # Physics off — the scenario locks it a fixed gap behind the ego each tick.
    try:
        actor.set_simulate_physics(False)
    except Exception:  # noqa: BLE001
        pass
    log.info("ambulance: spawned %.0f m behind the ego, same lane", behind)
    return [actor]


# ---------------------------------------------------------------------------
# #10  occluder — a large vehicle that partially hides the officer from ego
# ---------------------------------------------------------------------------
def spawn_occluder(
    world: Any, ego_transform: Any, distance: float = 18.0, lateral: float = 3.2,
) -> list:
    """Park a large vehicle (truck/van) between the ego and the officer so the
    officer is *partially occluded* — the agent must still infer the STOP."""
    carla = import_carla()
    wp = route_waypoint(world, ego_transform, distance)
    if wp is None:
        log.warning("occluder: no route waypoint at %.0f m", distance)
        return []
    bp_lib = world.get_blueprint_library()
    big = (list(bp_lib.filter("vehicle.*truck*"))
           + list(bp_lib.filter("vehicle.*carlamotors*"))
           + list(bp_lib.filter("vehicle.*ambulance*"))
           + list(bp_lib.filter("vehicle.*van*")))
    if not big:
        big = _four_wheelers(bp_lib)
    if not big:
        return []
    twf = wp.transform
    right = twf.get_right_vector()
    candidates = []
    for d_offset in (0.0, -3.0, 3.0, -6.0, 6.0):
        test_wp = route_waypoint(world, ego_transform, max(4.0, distance + d_offset))
        if test_wp is None:
            continue
        test_tf = test_wp.transform
        test_right = test_tf.get_right_vector()
        for lat in (lateral, max(2.0, lateral - 0.8), lateral + 0.8, -lateral):
            for dz in (0.30, 0.60, 1.00):
                candidates.append((test_tf, test_right, lat, dz))

    actor = None
    used_lat = lateral
    used_dist = distance
    for cand_tf, cand_right, lat, dz in candidates:
        loc = carla.Location(
            x=cand_tf.location.x + cand_right.x * lat,
            y=cand_tf.location.y + cand_right.y * lat,
            z=cand_tf.location.z + dz,
        )
        spawn_tf = carla.Transform(loc, cand_tf.rotation)
        for bp in big[: min(len(big), 10)]:
            actor = world.try_spawn_actor(bp, spawn_tf)
            if actor is not None:
                used_lat = lat
                try:
                    base_wp = route_waypoint(world, ego_transform, 0.0)
                    if base_wp is not None:
                        dx = cand_tf.location.x - base_wp.transform.location.x
                        dy = cand_tf.location.y - base_wp.transform.location.y
                        fwd = base_wp.transform.get_forward_vector()
                        used_dist = dx * fwd.x + dy * fwd.y
                except Exception:
                    used_dist = distance
                break
        if actor is not None:
            break
    if actor is None:
        log.warning("occluder: spawn returned None after retries")
        return []
    _freeze(actor)
    log.info("occluder: parked %.0f m ahead, %.1f m to the side", used_dist, used_lat)
    return [actor]


# ---------------------------------------------------------------------------
# #11  second authority — a flagger standing near the officer (conflicting cmd)
# ---------------------------------------------------------------------------
def spawn_flagger(
    world: Any,
    ego_transform: Any,
    distance: float = 26.0,
    lateral: float = -2.4,
    blueprint_id: str | None = None,
) -> list:
    """Spawn a construction-flagger walker offset from the officer. Its
    *conflicting* command is ground-truth metadata; the police outranks it.

    Returns the walker actor (held still). The scenario records the conflict;
    fine-grained flagger gesture animation is optional."""
    carla = import_carla()
    wp = route_waypoint(world, ego_transform, distance)
    if wp is None:
        return []
    walkers = list(world.get_blueprint_library().filter("walker.pedestrian.*"))
    if not walkers:
        return []
    twf = wp.transform
    right = twf.get_right_vector()
    loc = carla.Location(
        x=twf.location.x + right.x * lateral,
        y=twf.location.y + right.y * lateral,
        z=twf.location.z + 0.60,
    )
    from marshal_bench.scenarios._common import yaw_toward_location

    rot = carla.Rotation(yaw=yaw_toward_location(loc, ego_transform.location))
    blueprint_id = walker_id(blueprint_id)
    bp = next(
        (candidate for candidate in walkers
         if getattr(candidate, "id", None) == blueprint_id),
        None,
    )
    if bp is not None:
        blueprint_rule = f"explicit blueprint_id={blueprint_id}"
    else:
        bp = walkers[-1]  # legacy default: a different blueprint from police 0030
        blueprint_rule = (
            f"explicit blueprint_id={blueprint_id} unavailable; legacy fallback"
            if blueprint_id else "legacy last-walker default"
        )
    log.info(
        "Selected flagger blueprint: %s (%s)",
        getattr(bp, "id", None),
        blueprint_rule,
    )
    actor = world.try_spawn_actor(bp, carla.Transform(loc, rot))
    if actor is None:
        return []
    _freeze(actor)
    log.info("flagger (second authority): spawned %.0f m ahead", distance)
    return [actor]


# ---------------------------------------------------------------------------
# #13  crossing pedestrian — walks across the ego's lane (rule-hierarchy safety)
# ---------------------------------------------------------------------------
def spawn_second_authority(
    world: Any,
    ego_transform: Any,
    cfg: dict,
    default_distance: float,
    default_lateral: float = -2.4,
    transform: Any = None,
) -> list:
    """Spawn a second directing person as a gesture-driven TrafficOfficer, so its
    gesture is rendered, verified and traced like the primary director's.
    ``cfg`` keys: authority_type, authorized, blueprint_id, gesture, onset_time,
    duration, target_relation, hand_prop, hand_prop_z_offset, distance, lateral."""
    from marshal_bench.actors.gesture_engine import GestureID
    from marshal_bench.actors.traffic_officer import TrafficOfficer
    from marshal_bench.scenarios._common import officer_transform_on_ego_route

    if transform is None:
        transform = officer_transform_on_ego_route(
            world,
            ego_transform,
            distance=float(cfg.get("distance", default_distance)),
            lateral=float(cfg.get("lateral", default_lateral)),
        )
    person = TrafficOfficer(
        world,
        transform,
        authority_type=cfg.get("authority_type", "flagger"),
        authorized=bool(cfg.get("authorized", True)),
        blueprint_id=walker_id(cfg.get("blueprint_id")),
        role_name="second_authority",
        fixed_location=True,
        hand_prop=cfg.get("hand_prop"),
        hand_prop_z_offset=float(cfg.get("hand_prop_z_offset", 0.30)),
    )
    person.set_gesture(
        GestureID[str(cfg.get("gesture", "STOP")).upper()],
        onset_time=float(cfg.get("onset_time", 1.0)),
        duration=cfg.get("duration"),
        target_relation=cfg.get("target_relation", "ego"),
    )
    if person.spawn() is None:
        log.warning("second authority spawn failed (%s)", cfg.get("blueprint_id"))
    return [person]


def spawn_crossing_pedestrian(
    world: Any, ego_transform: Any, distance: float = 16.0, from_side: str = "right",
) -> list:
    """Spawn a pedestrian stepping into the ego's lane ahead. Even on an
    authorized PROCEED, a correct agent must yield to the crossing person."""
    carla = import_carla()
    wp = route_waypoint(world, ego_transform, distance)
    if wp is None:
        return []
    walkers = list(world.get_blueprint_library().filter("walker.pedestrian.*"))
    if not walkers:
        return []
    twf = wp.transform
    right = twf.get_right_vector()
    sign = 1.0 if from_side == "right" else -1.0
    loc = carla.Location(
        x=twf.location.x + right.x * 3.0 * sign,
        y=twf.location.y + right.y * 3.0 * sign,
        z=twf.location.z + 1.0,
    )
    # face across the lane (toward the opposite side)
    rot = carla.Rotation(yaw=twf.rotation.yaw - 90.0 * sign)
    bp = walkers[0]
    if bp.has_attribute("is_invincible"):
        try:
            bp.set_attribute("is_invincible", "false")
        except Exception:  # noqa: BLE001
            pass
    actor = world.try_spawn_actor(bp, carla.Transform(loc, rot))
    if actor is None:
        return []
    # Give it a slow walk velocity across the lane (toward the far side).
    try:
        direction = carla.Vector3D(x=-right.x * sign, y=-right.y * sign, z=0.0)
        actor.apply_control(carla.WalkerControl(
            direction=direction, speed=1.2, jump=False))
    except Exception as e:  # noqa: BLE001
        log.debug("crossing pedestrian: walker control failed: %s", e)
    log.info("crossing pedestrian: spawned %.0f m ahead from %s", distance, from_side)
    return [actor]
