"""Offline layout features of the curated stations (plan step 3, 'bind the layout'), from the OpenDRIVE map only.

    python -m marshal_bench.scenegen.layouts <Town03.xodr> [out.json]

Every curated Town03 station (configs/stations.json) is described by geometry the generator needs before any CARLA
launch: distance to the junction entry (the stop line of a signalised approach), straight approach length, lane width,
same-direction lane count, the lane type right of the ego lane (where a director stands), the exits through the
junction and whether other roads cross the junction. The CARLA 1.0 Town03_Opt OpenDRIVE is byte-identical to the
0.9.16 Town03 file (migration check, 2026-12-17), so the offline carla.Map is the map the executor runs on.
"""
from __future__ import annotations

import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
STATIONS = os.path.join(ROOT, "marshal_bench", "configs", "stations.json")
CACHE = os.path.join(HERE, "layouts_town03.json")
# stop lines recorded in CARLA 1.0 oracle runs (result.json ground_truth.stop_line), one per curated station
STOPLINES = json.load(open(os.path.join(HERE, "stoplines_town03_carla10.json"), encoding="utf-8"))


def _yaw_diff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def describe(m, carla, x: float, y: float, yaw: float) -> dict:
    wp = m.get_waypoint(carla.Location(x=x, y=y, z=0.0), project_to_road=True, lane_type=carla.LaneType.Driving)
    # forward to the junction entry
    s, n = 0.0, wp
    while not n.is_junction and s < 200.0:
        nx = n.next(0.5)
        if not nx:
            break
        n, s = nx[0], s + 0.5
    junction = n.get_junction() if n.is_junction else None
    entry = n
    # straight approach behind the junction entry: walk back while the heading stays within 5 deg
    back, p = 0.0, entry
    while back < 200.0:
        pv = p.previous(0.5)
        if not pv or pv[0].is_junction or _yaw_diff(pv[0].transform.rotation.yaw, entry.transform.rotation.yaw) > 5.0:
            break
        p, back = pv[0], back + 0.5
    # same-direction lanes
    same = 1
    for side in ("get_left_lane", "get_right_lane"):
        q = getattr(wp, side)()
        k = 0
        while q is not None and k < 4 and q.lane_type == carla.LaneType.Driving and (q.lane_id > 0) == (wp.lane_id > 0):
            same, q, k = same + 1, getattr(q, side)(), k + 1
    right = wp.get_right_lane()
    left = wp.get_left_lane()
    _same = [q is not None and q.lane_type == carla.LaneType.Driving and (q.lane_id > 0) == (wp.lane_id > 0) for q in (left, right)]
    has_adjacent_same = any(_same)
    # side of the adjacent same-direction lane in the generator's frame (lateral positive = right); left preferred
    adj_lat = -round(left.lane_width, 2) if _same[0] else (round(right.lane_width, 2) if _same[1] else None)
    # exits through the junction from the ego lane
    exits = []
    if junction is not None:
        for nx in entry.next(1.0):
            q, d = nx, 0.0
            while q.is_junction and d < 80.0:
                q2 = q.next(1.0)
                if not q2:
                    break
                q, d = q2[0], d + 1.0
            turn = (q.transform.rotation.yaw - entry.transform.rotation.yaw + 180.0) % 360.0 - 180.0
            kind = "straight" if abs(turn) < 25 else ("right" if turn > 0 else "left")   # CARLA: positive yaw = right turn
            exits.append(dict(kind=kind, length_m=round(d, 1), exit_road=q.road_id, exit_lane=q.lane_id))
    roads_in = set()
    if junction is not None:
        for a, b in junction.get_waypoints(carla.LaneType.Driving):
            pv = a.previous(2.0)
            if pv:
                roads_in.add(pv[0].road_id)
    return dict(road=wp.road_id, lane=wp.lane_id, lane_width_m=round(wp.lane_width, 2), same_dir_lanes=same,
                has_adjacent_same_dir_lane=has_adjacent_same, adjacent_same_dir_lat_m=adj_lat,
                adjacent_same_dir_lane=(left.lane_id if _same[0] else right.lane_id if _same[1] else None),
                right_lane_type=str(right.lane_type) if right is not None else "None",
                right_lane_width_m=round(right.lane_width, 2) if right is not None else 0.0,
                dist_to_junction_m=round(s, 1), straight_approach_m=round(back, 1),
                junction_id=junction.id if junction is not None else None,
                junction_approaches=len(roads_in), exits=exits,
                entry_xy=[round(entry.transform.location.x, 2), round(entry.transform.location.y, 2)],
                entry_yaw=round(entry.transform.rotation.yaw, 2))


def _crossing_s(m, carla, wps, line_xy, yaw_deg: float, s_max: float = 40.0) -> list:
    """Distances past the stop line (along the straight ego path) at which a driving lane of crossing traffic (heading
    within ~32 deg of perpendicular) passes over the ego lane centre (|lateral| < 1.5 m), on the same level. Clustered
    to 1 m; this is where the executor can place cross traffic (the same rule as its _cross_lane)."""
    f = (math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg)))
    r = (-f[1], f[0])
    bz = m.get_waypoint(carla.Location(x=line_xy[0], y=line_xy[1], z=0.0), project_to_road=True,
                        lane_type=carla.LaneType.Driving).transform.location.z
    hits = []
    for w in wps:
        l = w.transform.location
        ds = (l.x - line_xy[0]) * f[0] + (l.y - line_xy[1]) * f[1]
        lat = (l.x - line_xy[0]) * r[0] + (l.y - line_xy[1]) * r[1]
        if 0.0 <= ds <= s_max and abs(lat) <= 1.5 and abs(l.z - bz) <= 3.0 \
                and abs(math.sin(math.radians(w.transform.rotation.yaw - yaw_deg))) >= 0.85:
            hits.append(round(ds, 1))
    out = []
    for h in sorted(hits):
        if not out or h - out[-1][-1] > 1.0:
            out.append([h])
        else:
            out[-1].append(h)
    return [round(sum(c) / len(c), 1) for c in out]


def build(xodr: str, out: str = CACHE) -> dict:
    import carla
    with open(xodr, encoding="utf-8") as fh:
        m = carla.Map("Town03", fh.read())
    st = json.load(open(STATIONS, encoding="utf-8"))["stations"]
    seen, layouts = {}, {}
    all_wps = [w for w in m.generate_waypoints(1.0) if w.lane_type == carla.LaneType.Driving]
    for key, p in st.items():
        pos = (round(p["x"], 1), round(p["y"], 1), round(p["yaw"], 0))
        if pos in seen:                      # gs01..gs10 share one pose; keep the first key, record aliases
            layouts[seen[pos]]["aliases"].append(key)
            continue
        seen[pos] = key
        d = describe(m, carla, p["x"], p["y"], p["yaw"])
        d.update(station=key, x=p["x"], y=p["y"], yaw=p["yaw"], tl_id=p.get("tl_id"), aliases=[])
        sl = STOPLINES.get(key) or (STOPLINES.get("green_stop") if key.startswith("gs") else None)
        if sl:   # the stop line recorded by the CARLA 1.0 runner (the OpenDRIVE junction starts several metres after it)
            w = m.get_waypoint(carla.Location(x=sl["stop_line"][0], y=sl["stop_line"][1], z=0.0), project_to_road=True,
                               lane_type=carla.LaneType.Driving)
            # the recorded line may lie inside the OpenDRIVE junction (Town03 junction areas begin before the painted
            # line), so the straight length is measured from the junction entry and shifted by the line offset
            line_from_station = math.hypot(sl["stop_line"][0] - p["x"], sl["stop_line"][1] - p["y"])
            back = d["straight_approach_m"] + (line_from_station - d["dist_to_junction_m"])
            d.update(crossing_s=_crossing_s(m, carla, all_wps, sl["stop_line"], p["yaw"]))
            d.update(stop_line_xy=sl["stop_line"], stop_line_recorded=True, straight_before_line_m=round(back, 1),
                     station_to_line_m=round(line_from_station, 2),
                     line_to_junction_m=round(w.transform.location.distance(carla.Location(x=d["entry_xy"][0], y=d["entry_xy"][1], z=0.0)), 1),
                     line_road=w.road_id, line_lane=w.lane_id)
        else:
            d.update(stop_line_recorded=False)
        layouts[key] = d
    doc = dict(map="Town03", source=os.path.basename(xodr), stations_file="marshal_bench/configs/stations.json",
               layouts=layouts)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
    return doc


def load(path: str | None = CACHE) -> dict:
    """One entry per distinct approach: stations that share a recorded stop line are one layout for the generator (the
    spawn is recomputed from the line), so only the first name (sorted) is kept and the others are listed as aliases.
    Stations without a recorded line are kept (they fail the layout check on their own)."""
    with open(path or CACHE, encoding="utf-8") as fh:
        lay = json.load(fh)["layouts"]
    out, seen = {}, {}
    for k in sorted(lay):
        v = lay[k]
        key = tuple(round(c, 1) for c in v["stop_line_xy"]) if v.get("stop_line_recorded") else None
        if key is not None and key in seen:
            out[seen[key]].setdefault("aliases", []).append(k)
            continue
        if key is not None:
            seen[key] = k
        out[k] = dict(v)
    return out


if __name__ == "__main__":
    doc = build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else CACHE)
    for k, v in doc["layouts"].items():
        print(f"{k:30s} J{v['junction_id']} d={v['dist_to_junction_m']:5.1f} straight={v['straight_approach_m']:5.1f} "
              f"lanes={v['same_dir_lanes']} right={v['right_lane_type']}({v['right_lane_width_m']}) "
              f"exits={[e['kind'] for e in v['exits']]} appr={v['junction_approaches']}")
