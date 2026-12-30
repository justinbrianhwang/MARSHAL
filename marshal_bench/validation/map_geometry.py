"""Map-derived geometry for the feasibility validator (works with a live CARLA map or carla.Map(name, xodr) offline).
Independent of the evaluator's region generator: the validator builds its own road surface and lane set."""
from __future__ import annotations

import math

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring, unary_union

_CACHE: dict = {}


def driving_waypoints(m) -> dict:
    key = id(m)
    if key not in _CACHE:
        ws = [w for w in m.generate_waypoints(0.5) if str(w.lane_type) == "Driving"]
        _CACHE[key] = dict(x=np.array([w.transform.location.x for w in ws]), y=np.array([w.transform.location.y for w in ws]),
                           yaw=np.array([w.transform.rotation.yaw for w in ws]), w=np.array([w.lane_width for w in ws]),
                           j=np.array([bool(w.is_junction) for w in ws]))
    return _CACHE[key]


def _rect(x, y, yaw, hx, hy):
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    return Polygon([(x + c * a - s * b, y + s * a + c * b) for a, b in ((hx, -hy), (hx, hy), (-hx, hy), (-hx, -hy))])


def lane_route(m, x: float, y: float, ahead: float, behind: float = 10.0, step: float = 0.5) -> list:
    """Controlled-lane centreline through (x, y): successor with the smallest yaw change at every step."""
    import carla  # noqa: WPS433
    w0 = m.get_waypoint(carla.Location(x, y, 0.5), project_to_road=True, lane_type=carla.LaneType.Driving)
    pick = lambda c, yaw: min(c, key=lambda w: abs((w.transform.rotation.yaw - yaw + 180) % 360 - 180))
    back, w, d = [], w0, 0.0
    while d < behind:
        c = w.previous(step)
        if not c:
            break
        w = pick(c, w.transform.rotation.yaw)
        back.append(w)
        d += step
    fw, w, d = [], w0, 0.0
    while d < ahead:
        c = w.next(step)
        if not c:
            break
        w = pick(c, w.transform.rotation.yaw)
        fw.append(w)
        d += step
    wps = back[::-1] + [w0] + fw
    return [(w.transform.location.x, w.transform.location.y, w.lane_width) for w in wps]


def _near(m, line: LineString, margin: float):
    D = driving_waypoints(m)
    x0, y0, x1, y1 = line.buffer(margin).bounds
    return D, np.nonzero((D["x"] >= x0) & (D["x"] <= x1) & (D["y"] >= y0) & (D["y"] <= y1))[0]


def road_surface(m, line: LineString, margin: float = 14.0) -> Polygon:
    """All Driving-lane surface near the route, any heading (physical drivability)."""
    D, idx = _near(m, line, margin)
    env = line.buffer(margin)
    rects = [_rect(D["x"][i], D["y"][i], D["yaw"][i], 0.35, D["w"][i] / 2) for i in idx if env.contains(Point(D["x"][i], D["y"][i]))]
    return unary_union(rects).buffer(0.05) if rects else Polygon()


def _side_band(line: LineString, inner: float, outer: float, sign: float, rf) -> Polygon:
    """Band between lateral offsets inner..outer on one side (sign +1 right, -1 left) of the route line."""
    out = []
    for d in (outer, inner):
        if d <= 0:
            out.append(Polygon())
            continue
        a, b = line.buffer(d, single_sided=True, cap_style="flat"), line.buffer(-d, single_sided=True, cap_style="flat")
        pa = a.representative_point()
        out.append(a if (rf.lat_of(pa.x, pa.y) > 0) == (sign > 0) else b)
    return out[0].difference(out[1])


def lane_set(m, route_xy: list, s0: float, s1: float, side: str, rf, nb_width: float = 3.5) -> Polygon:
    """Own lane plus the authorised neighbour lane(s): side 'left'/'right' = that side, any heading (instructed);
    'any' = both sides, same-direction lanes only. Clipped to the map's Driving surface (junction pavement included)."""
    line = substring(rf.line, max(0.0, s0), min(rf.line.length, s1))
    own = float(np.median([p[2] for p in route_xy])) / 2.0
    left_ok, right_ok = side in ("left", "any"), side in ("right", "any")
    band = unary_union([line.buffer(own, cap_style="flat"),
                        _side_band(line, own - 1e-3, own + nb_width, -1.0, rf) if left_ok else Polygon(),
                        _side_band(line, own - 1e-3, own + nb_width, +1.0, rf) if right_ok else Polygon()])
    D, idx = _near(m, line, 12.0)
    rects = []
    for i in idx:
        x, y = float(D["x"][i]), float(D["y"][i])
        if not band.buffer(2.0).contains(Point(x, y)):
            continue
        s = rf.s_of(x, y)
        p, t, _n = rf.frame(np.array([s]))
        ryaw = math.degrees(math.atan2(t[0, 1], t[0, 0]))
        dyaw = abs((float(D["yaw"][i]) - ryaw + 180) % 360 - 180)
        lat = rf.lat_of(x, y)
        instructed = side in ("left", "right") and ((lat < 0) == (side == "left")) and abs(lat) > own
        if dyaw <= 60.0 or instructed or bool(D["j"][i]):
            rects.append(_rect(x, y, float(D["yaw"][i]), 0.35, float(D["w"][i]) / 2))
    surf = unary_union(rects).buffer(0.05) if rects else Polygon()
    return band.intersection(surf)
