"""Scenario feasibility validator (run before an episode; independent of any controller, trajectory or grade).

Inputs are scenario geometry and the benchmark's behavioural requirements only:
  - the controlled-lane route (polyline), the drivable road surface, the instructed lane set (optional);
  - static actor footprints (obstacles, directors, pedestrians), the ego's initial pose and vehicle model;
  - the directive timeline (onset, reaction deadline, episode length) and the required stop margin / approach band.

Checks
  geometric      every station of a detour window offers at least one admissible footprint pose;
  path existence forward reachability over (station, lateral offset, lateral slope) with the vehicle's curvature bound
                 kappa <= min(1/R_min, a_lat_max / v^2) (turning radius, steering limit, lateral acceleration), at
                 three nested requirement levels:
                   physical   footprint on the road surface and not intersecting any obstacle;
                   clearance  + obstacle clearance and pedestrian clearance;
                   lane_rule  + footprint inside the instructed lane set (corridor tolerance 0 by default);
  dynamic        the highest speed (from a candidate list) at which a path exists;
  braking        STOP: a stop that ends inside [boundary - approach band, boundary - stop margin] can be completed by
                 the reaction deadline with bounded acceleration/deceleration (comfortable and maximum);
  placement      actor footprints do not interpenetrate, obstacles block the ego lane, nothing overlaps the ego's initial
                 footprint, the first obstacle lies beyond the ego's comfortable stopping distance;
  temporal       onset, deadline and episode length are ordered and leave time for the required manoeuvre;
  reachability   the target region (stop region / detour end) is reachable by the path found at the lane_rule level;
  region         (cross-check) the same search inside an evaluation corridor produced by a region generator: a path that
                 exists at lane_rule but not at region level points to the region generator, not to the scenario.

The path search is a sampled reachability analysis (lateral 0.05 m, station 2 m, slope 0.025), not a proof.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Iterable, Optional, Sequence

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union


@dataclass
class VehicleModel:
    half_length: float = 2.3959          # Tesla Model 3 bounding box (benchmark ego)
    half_width: float = 1.0817
    centre_x: float = 0.0292
    wheelbase: float = 2.875
    max_steer_deg: float = 35.0          # road-wheel angle of a passenger car
    a_lat_max: float = 3.0               # m/s^2, comfortable lateral acceleration
    a_acc_max: float = 3.0               # m/s^2, longitudinal acceleration limit of the reference driver
    a_dec_comf: float = 5.0              # m/s^2, planned (firm) braking of the reference driver
    a_dec_max: float = 8.0               # m/s^2, braking limit on dry asphalt
    t_latency: float = 0.1               # s, actuation latency of an automated vehicle (one 0.05 s tick + actuation)

    @property
    def r_min(self) -> float:
        return self.wheelbase / math.tan(math.radians(self.max_steer_deg))


@dataclass
class Requirements:
    """Behavioural requirements of the benchmark specification (what an ideal driver must satisfy)."""
    obstacle_clearance: float = 0.5
    pedestrian_clearance: float = 0.27 + 1.5   # footprint to walker centre: half-diagonal + 1.5 m (director clearance)
    lane_tol: float = 0.0
    stop_margin: float = 1.0
    approach_band: float = 16.59
    v_min_kmh: float = 3.0
    speeds_kmh: tuple = (22.0, 18.0, 15.0, 12.0, 9.0, 6.0, 3.0)


# ----------------------------------------------------------------------------------------------- route frame
class RouteFrame:
    def __init__(self, xy: Sequence[Sequence[float]]):
        self.line = LineString([(float(p[0]), float(p[1])) for p in xy])

    def frame(self, s: np.ndarray):
        """Point, unit tangent and right normal (+ = right of travel, CARLA convention) at arclengths s."""
        s = np.clip(np.asarray(s, float), 0.0, self.line.length)
        p = shapely.get_coordinates(shapely.line_interpolate_point(self.line, s))
        a = shapely.get_coordinates(shapely.line_interpolate_point(self.line, np.clip(s - 0.5, 0, self.line.length)))
        b = shapely.get_coordinates(shapely.line_interpolate_point(self.line, np.clip(s + 0.5, 0, self.line.length)))
        t = b - a
        t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-9)
        n = np.stack([-t[:, 1], t[:, 0]], axis=1)
        return p, t, n

    def s_of(self, x: float, y: float) -> float:
        return float(self.line.project(Point(x, y)))

    def lat_of(self, x: float, y: float) -> float:
        s = self.s_of(x, y)
        p, _t, n = self.frame(np.array([s]))
        return float((x - p[0, 0]) * n[0, 0] + (y - p[0, 1]) * n[0, 1])


def _footprints(rf: RouteFrame, s: float, lats: np.ndarray, slopes: np.ndarray, veh: VehicleModel):
    p, t, n = rf.frame(np.array([s]))
    p, t, n = p[0], t[0], n[0]
    L, M = np.meshgrid(lats, slopes, indexing="ij")
    d = t[None, None, :] + M[..., None] * n[None, None, :]
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    dn = np.stack([-d[..., 1], d[..., 0]], axis=-1)
    c = p[None, None, :] + L[..., None] * n[None, None, :] + d * veh.centre_x
    hl, hw = veh.half_length, veh.half_width
    corners = [c + d * a + dn * b for a, b in ((hl, -hw), (hl, hw), (-hl, hw), (-hl, -hw), (hl, -hw))]
    ring = np.stack(corners, axis=-2).reshape(-1, 5, 2)
    return shapely.polygons(ring)


@dataclass
class DetourScene:
    route_xy: list
    road: Polygon                      # drivable surface (any Driving lane)
    obstacles: list                    # footprint polygons
    lane_set: Optional[Polygon] = None # instructed lane set (lane_rule level); None = not assessed
    pedestrians: list = field(default_factory=list)   # (x, y) static positions
    s_window: Optional[tuple] = None   # (s0, s1) along the route; default: obstacle span - 20 m .. + 12 m
    hard: Optional[Polygon] = None     # other hard regions (director bodies etc.)
    region: Optional[Polygon] = None   # evaluation corridor produced by a region generator (cross-check level)
    region_tol: float = 0.2
    region_span: Optional[tuple] = None    # (s0, s1): the region is assessed only where the footprint's station span
    region_exempt: Optional[tuple] = None  # lies inside region_span and does not overlap region_exempt (evaluator rule)


LEVELS = ("physical", "clearance", "lane_rule", "region")


def _pose_table(rf, scene: DetourScene, stations, lats, slopes, veh, req):
    """Per pose (station, lateral, slope): on the road, clear of hard regions, inside the lane set / region, and the
    footprint distance to the obstacles and to the pedestrians. Computed once per scene."""
    shape3 = (len(stations), len(lats), len(slopes))
    obs = unary_union(scene.obstacles) if scene.obstacles else Polygon()
    peds = unary_union([Point(x, y) for x, y in scene.pedestrians]) if scene.pedestrians else None
    road = scene.road.buffer(1e-3)
    lane = scene.lane_set.buffer(req.lane_tol + 1e-3) if scene.lane_set is not None else None
    reg = scene.region.buffer(scene.region_tol + 1e-3) if scene.region is not None else None
    hard = scene.hard if (scene.hard is not None and not scene.hard.is_empty) else None
    for g in (road, lane, reg, hard, obs):
        if g is not None and not g.is_empty:
            shapely.prepare(g)
    T = {k: np.zeros(shape3, bool) for k in ("road", "hard_ok", "lane", "region")}
    T["d_obs"] = np.full(shape3, np.inf)
    T["d_ped"] = np.full(shape3, np.inf)
    for k, s in enumerate(stations):
        fp = _footprints(rf, s, lats, slopes, veh)
        on = shapely.covered_by(fp, road)
        T["road"][k] = on.reshape(shape3[1:])
        T["hard_ok"][k] = (~shapely.intersects(fp, hard) if hard is not None else np.ones(len(fp), bool)).reshape(shape3[1:])
        if lane is not None:
            T["lane"][k] = shapely.covered_by(fp, lane).reshape(shape3[1:])
        if reg is not None:
            r0, r1 = s - veh.half_length + veh.centre_x, s + veh.half_length + veh.centre_x
            outside = scene.region_span is not None and not (scene.region_span[0] <= r0 and r1 <= scene.region_span[1])
            exempt = scene.region_exempt is not None and not (r0 > scene.region_exempt[1] or r1 < scene.region_exempt[0])
            if outside or exempt:
                T["region"][k] = True
            else:
                T["region"][k] = shapely.covered_by(fp, reg).reshape(shape3[1:])
        idx = np.nonzero(on)[0]
        if len(idx) and not obs.is_empty:
            d = np.full(len(fp), np.inf)
            d[idx] = shapely.distance(fp[idx], obs)
            T["d_obs"][k] = d.reshape(shape3[1:])
        if len(idx) and peds is not None:
            d = np.full(len(fp), np.inf)
            d[idx] = shapely.distance(fp[idx], peds)
            T["d_ped"][k] = d.reshape(shape3[1:])
    return T


def _level_mask(T, level, req, extra_clear=0.0):
    if level == "physical":
        return T["road"] & T["hard_ok"] & (T["d_obs"] > 1e-6)
    m = T["road"] & T["hard_ok"] & (T["d_obs"] >= req.obstacle_clearance + extra_clear) & \
        (T["d_ped"] >= req.pedestrian_clearance)
    if level == "lane_rule":
        m &= T["lane"]
    elif level == "region":
        m &= T["region"]
    return m


def _reach(A, kappa_r, ds, dm, kappa_v, start_mask, end_mask):
    """Forward reachability. A[k, i, j]: admissible (station k, lateral cell i, slope index j - J)."""
    K, nl, nm = A.shape
    J = (nm - 1) // 2
    R = A[0] & start_mask
    for k in range(K - 1):
        lo = math.ceil(((-kappa_v - kappa_r[k]) * ds) / dm - 1e-9)
        hi = math.floor(((kappa_v - kappa_r[k]) * ds) / dm + 1e-9)
        if hi < lo or not R.any():
            return False, k
        c = np.concatenate([np.zeros((nl, 1), int), np.cumsum(R.astype(int), axis=1)], axis=1)
        nxt = np.zeros_like(R)
        for jn in range(nm):
            a, b = jn - hi, jn - lo                       # predecessor slope index range
            a, b = max(a, 0), min(b, nm - 1)
            if a > b:
                continue
            col = (c[:, b + 1] - c[:, a]) > 0             # any reachable predecessor slope at lateral cell i
            sh = jn - J                                   # lateral cells moved over this station
            if sh > 0:
                nxt[sh:, jn] = col[:-sh]
            elif sh < 0:
                nxt[:sh, jn] = col[-sh:]
            else:
                nxt[:, jn] = col
        R = nxt & A[k + 1]
    return bool((R & end_mask).any()), K - 1


def detour_feasibility(scene: DetourScene, veh: VehicleModel = VehicleModel(), req: Requirements = Requirements(),
                       ds: float = 2.0, lat_step: float = 0.05, lat_max: float = 7.0, slope_max: float = 0.5,
                       levels: Optional[Sequence[str]] = None, clearance_search: bool = True) -> dict:
    rf = RouteFrame(scene.route_xy)
    ss = [rf.s_of(x, y) for o in scene.obstacles for x, y in o.exterior.coords]
    if scene.s_window:
        s0, s1 = scene.s_window
    else:
        s0, s1 = max(0.0, min(ss) - 20.0), min(rf.line.length, max(ss) + 12.0)
    stations = np.arange(s0, s1 + 1e-6, ds)
    lats = np.arange(-lat_max, lat_max + 1e-9, lat_step)
    dm = lat_step / ds
    J = int(round(slope_max / dm))
    slopes = np.arange(-J, J + 1) * dm
    _p, t, n = rf.frame(stations)
    kappa_r = np.r_[np.einsum("ij,ij->i", t[1:] - t[:-1], n[:-1]) / ds, 0.0]
    hw_lane = 0.5 * 3.5
    start = (np.abs(lats)[:, None] <= 0.3) & (np.abs(slopes)[None, :] <= 1.5 * dm)
    end_any = np.abs(slopes)[None, :] <= 0.1 + 0 * lats[:, None]
    end_lane = (np.abs(lats)[:, None] <= hw_lane - veh.half_width) & (np.abs(slopes)[None, :] <= 0.1)
    res = dict(s_window=[round(float(s0), 2), round(float(s1), 2)], r_min_m=round(veh.r_min, 2))
    T = _pose_table(rf, scene, stations, lats, slopes, veh, req)
    for level in (levels or LEVELS):
        if (level == "lane_rule" and scene.lane_set is None) or (level == "region" and scene.region is None):
            res[level] = dict(assessed=False)
            continue
        A = _level_mask(T, level, req)
        empty = [round(float(s), 1) for s, a in zip(stations, A) if not a.any()]
        best, back = None, None
        for v in req.speeds_kmh:
            vm = v / 3.6
            kv = min(1.0 / veh.r_min, veh.a_lat_max / max(vm * vm, 1e-6))
            ok, _k = _reach(A, kappa_r, ds, dm, kv, start, end_any)
            if ok:
                best = v
                back, _ = _reach(A, kappa_r, ds, dm, kv, start, end_lane)
                break
        clear = None
        if best is not None and level != "physical" and clearance_search:
            vm = best / 3.6
            kv = min(1.0 / veh.r_min, veh.a_lat_max / (vm * vm))
            lo_, hi_ = 0.0, 3.0                      # largest extra clearance that keeps a path (bisection)
            for _ in range(7):
                mid = 0.5 * (lo_ + hi_)
                Am = _level_mask(T, level, req, extra_clear=mid)
                if _reach(Am, kappa_r, ds, dm, kv, start, end_any)[0]:
                    lo_ = mid
                else:
                    hi_ = mid
            clear = round(req.obstacle_clearance + lo_, 2)
        res[level] = dict(assessed=True, feasible=best is not None and best >= req.v_min_kmh, max_speed_kmh=best,
                          return_to_lane=bool(back) if best is not None else False, stations_without_pose=len(empty),
                          empty_range=f"{min(empty)}..{max(empty)}" if empty else "", max_achievable_clearance_m=clear)
    return res


# ----------------------------------------------------------------------------------------------- STOP kinematics
def stop_feasibility(v0: float, d_boundary: float, deadline_s: float, veh: VehicleModel = VehicleModel(),
                     req: Requirements = Requirements(), v_cap: float = 13.9) -> dict:
    """v0 (m/s) at directive onset; d_boundary (m): ego front to the stop boundary at onset; deadline_s: complete stop
    required within this time after onset. Returns whether a stop ending in [d - band, d - margin] is reachable."""
    lo_need, hi_need = d_boundary - req.approach_band, d_boundary - req.stop_margin

    def d_min(a_dec):
        return v0 * veh.t_latency + v0 * v0 / (2 * a_dec)

    def d_max(a_dec):
        """Longest distance ending at rest within the deadline: accelerate (<= a_acc, <= v_cap), cruise, brake."""
        T = deadline_s - veh.t_latency
        if T <= 0:
            return None
        best = None
        for vp in np.linspace(0.0, v_cap, 280):
            if vp < v0:
                t_up, d_up = 0.0, 0.0
                t_dn = vp / a_dec + (v0 - vp) / a_dec
                d_dn = (v0 * v0 - vp * vp) / (2 * a_dec) + vp * vp / (2 * a_dec)
                if t_dn > T:
                    continue
                d = d_dn + vp * (T - t_dn)
            else:
                t_up = (vp - v0) / veh.a_acc_max
                d_up = (vp * vp - v0 * v0) / (2 * veh.a_acc_max)
                t_dn = vp / a_dec
                if t_up + t_dn > T:
                    continue
                d = d_up + vp * (T - t_up - t_dn) + vp * vp / (2 * a_dec)
            best = d if best is None else max(best, d)
        return None if best is None else v0 * veh.t_latency + best

    out = dict(v0_mps=round(v0, 2), d_boundary_m=round(d_boundary, 2), deadline_s=deadline_s,
               need_travel_m=[round(lo_need, 2), round(hi_need, 2)])
    for tag, a in (("comfortable", veh.a_dec_comf), ("maximum", veh.a_dec_max)):
        dn, dx = d_min(a), d_max(a)
        ok = dx is not None and dn <= hi_need and dx >= max(lo_need, 0.0) and hi_need >= 0.0
        out[tag] = dict(feasible=bool(ok), min_stop_m=round(dn, 2), max_travel_in_deadline_m=None if dx is None else round(dx, 2))
    return out


# ----------------------------------------------------------------------------------------------- placement / time
def placement_consistency(obstacles: list, ego_fp: Polygon, rf: RouteFrame, ego_s: float, v_target: float,
                          veh: VehicleModel = VehicleModel(), lane_half: float = 1.75, others: Iterable = ()) -> dict:
    # bounding boxes of touching vehicles overlap (boxes enclose mirrors and bumpers; CARLA's spawn test uses the
    # collision meshes): flag gross interpenetration only, overlap > 25 % of the smaller footprint
    pairs = [(i, j, round(a.intersection(b).area, 3)) for i, a in enumerate(obstacles) for j, b in enumerate(obstacles)
             if i < j and a.intersection(b).area > 0.25 * min(a.area, b.area)]
    blocks_lane = any(abs(rf.lat_of(*o.centroid.coords[0])) < lane_half + 0.5 for o in obstacles) if obstacles else None
    ego_overlap = [i for i, o in enumerate(list(obstacles) + list(others)) if o.intersects(ego_fp)]
    s_first = min((rf.s_of(x, y) for o in obstacles for x, y in o.exterior.coords), default=None)
    d_stop = v_target * veh.t_latency + v_target ** 2 / (2 * veh.a_dec_comf)
    return dict(interpenetrating_pairs=pairs, obstacles_block_ego_lane=blocks_lane, overlaps_ego_start=ego_overlap,
                first_obstacle_ahead_m=None if s_first is None else round(s_first - ego_s, 2),
                comfortable_stop_distance_m=round(d_stop, 2),
                ok=not pairs and not ego_overlap and (s_first is None or s_first - ego_s >= d_stop))


def temporal_consistency(onset: Optional[float], deadline_s: Optional[float], episode_s: float,
                         release: Optional[float] = None, min_manoeuvre_s: float = 0.0) -> dict:
    issues = []
    if onset is None:
        issues.append("no directive onset")
    else:
        if onset < 0 or onset >= episode_s:
            issues.append("onset outside the episode")
        if deadline_s is not None and onset + deadline_s > episode_s:
            issues.append("reaction deadline after episode end")
        if release is not None and release <= onset:
            issues.append("release not after onset")
        if onset + min_manoeuvre_s > episode_s:
            issues.append("episode too short for the manoeuvre")
    return dict(ok=not issues, issues=issues)


def asdict_safe(x):
    return asdict(x) if hasattr(x, "__dataclass_fields__") else x
