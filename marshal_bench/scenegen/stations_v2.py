"""Generator 0.2 station set: every signalised Town03 approach lane, from the traffic lights' stop waypoints (CARLA 1.0
server export, scripts/dac2027_carla_util.py export-map) and the offline OpenDRIVE map.

    python -m marshal_bench.scenegen.stations_v2 <Town03.xodr> <town03_traffic_lights.json> [out.json]

A station is a pose STATION_BACK_M before the stop waypoint on the same lane; its stop line is the stop waypoint. Approaches
whose stop line lies within 1 m of a curated station's recorded line keep the curated name (same approach). The output
has the layouts_town03.json schema plus the pose and centre-to-line distance the executor needs, so compile.py can place
a new station without configs/stations.json. The 0.1 files (stations.json, layouts_town03.json, stoplines) are not read
for writing and stay unchanged.
"""
from __future__ import annotations

import json
import math
import os
import sys

from marshal_bench.scenegen import layouts as L

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "layouts_town03_v2.json")
STATION_BACK_M = 10.0


APPROACH_DZ_SPAN_M = 60.0


def _approach_dz(line_wp, span: float) -> float:
    """Largest road-height difference to the stop line along the approach lane (5 m steps, up to `span` m back): the
    executor places the ego and every actor on a straight, level approach, so ramps are recorded and rejected."""
    z0, out, w, d = line_wp.transform.location.z, 0.0, line_wp, 0.0
    while d < span:
        prv = w.previous(5.0)
        if not prv:
            break
        w, d = prv[0], d + 5.0
        out = max(out, abs(w.transform.location.z - z0))
    return round(out, 2)


def build(xodr: str, tl_json: str, out: str = OUT) -> dict:
    import carla
    m = carla.Map("Town03", open(xodr, encoding="utf-8").read())
    all_wps = [w for w in m.generate_waypoints(1.0) if w.lane_type == carla.LaneType.Driving]
    curated = L.load()
    cur_lines = {k: v["stop_line_xy"] for k, v in curated.items() if v.get("stop_line_recorded")}
    tls = json.load(open(tl_json, encoding="utf-8"))["traffic_lights"]
    layouts, seen = {}, []
    for tl in tls:
        for sw in tl["stop_waypoints"]:
            w = m.get_waypoint(carla.Location(x=sw["x"], y=sw["y"], z=0.0), project_to_road=True,
                               lane_type=carla.LaneType.Driving)
            line = (round(sw["x"], 3), round(sw["y"], 3))
            if any(math.hypot(line[0] - a, line[1] - b) < 1.0 for a, b in seen):
                continue
            seen.append(line)
            prev = w.previous(STATION_BACK_M)
            if not prev:
                continue
            p = prev[0]
            x, y, yaw = p.transform.location.x, p.transform.location.y, p.transform.rotation.yaw
            name = next((k for k, xy in cur_lines.items() if math.hypot(xy[0] - line[0], xy[1] - line[1]) < 1.0), None)
            key = name or f"tl{tl['opendrive_id']}_r{sw['road_id']}_l{sw['lane_id']}"
            d = L.describe(m, carla, x, y, yaw)
            f = (math.cos(math.radians(yaw)), math.sin(math.radians(yaw)))
            c2l = (line[0] - x) * f[0] + (line[1] - y) * f[1]
            lat_err = abs(-(line[0] - x) * f[1] + (line[1] - y) * f[0])
            back = d["straight_approach_m"] + (c2l - d["dist_to_junction_m"])
            lw = m.get_waypoint(carla.Location(x=line[0], y=line[1], z=0.0), project_to_road=True, lane_type=carla.LaneType.Driving)
            d.update(station=key, curated=name is not None, x=round(x, 3), y=round(y, 3), yaw=round(yaw, 2), z=round(p.transform.location.z + 0.5, 2),
                     tl_id=tl["actor_id"], tl_opendrive_id=tl["opendrive_id"], aliases=[], stop_line_xy=list(line),
                     stop_line_recorded=True, stop_line_source="traffic-light stop waypoint (CARLA 1.0)",
                     center_to_line=round(c2l, 3), line_lateral_error_m=round(lat_err, 3),
                     straight_before_line_m=round(back, 1), station_to_line_m=round(c2l, 2),
                     crossing_s=L._crossing_s(m, carla, all_wps, list(line), yaw),
                     line_to_junction_m=round(lw.transform.location.distance(carla.Location(x=d["entry_xy"][0], y=d["entry_xy"][1], z=0.0)), 1),
                     line_road=lw.road_id, line_lane=lw.lane_id, approach_dz_m=_approach_dz(lw, min(back, APPROACH_DZ_SPAN_M)))
            layouts[key] = d
    doc = dict(map="Town03", source=os.path.basename(xodr), stations_file=None, station_back_m=STATION_BACK_M,
               traffic_lights=os.path.basename(tl_json), layouts=layouts)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
    return doc


if __name__ == "__main__":
    doc = build(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else OUT)
    print(len(doc["layouts"]), "approaches;", sum(v["curated"] for v in doc["layouts"].values()), "match curated stations")
