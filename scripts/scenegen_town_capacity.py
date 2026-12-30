"""Offline capacity of CARLA 1.0 towns for the generator's junction template (no simulator needed).

    python scripts/scenegen_town_capacity.py <out_csv> [town ...]

For every driving lane that enters a junction, from the town's OpenDRIVE file:
  straight_exit      some junction connection leaves within 20 deg of the approach heading
  straight_before_m  straight length before the junction (heading within 10 deg of the entry heading, outside junctions)
  signalised         a traffic-light landmark (OpenDRIVE type 1000001) within 35 m of the junction entry
Counts approaches that satisfy what generator 0.2 requires of a station: signalised, straight exit, straight approach
>= 46.3 m (the shortest run-up of any realised scene), level approach (road height within 1.5 m over 60 m). The same rule applied to Town03 gives the number of Town03 stations
that the generator actually uses, which calibrates the estimate.
"""
import csv
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XD = os.path.join(os.path.dirname(ROOT), "CARLA_1.0", "CarlaUnreal", "Packs", "AdditionalMaps", "Content", "Maps", "OpenDrive")
NEED_M = 46.3
DZ_SPAN_M, MAX_DZ_M = 60.0, 1.5  # level approach (generator MAX_APPROACH_DZ_M) over the first 60 m before the junction
SIG_M = 35.0          # a traffic-light landmark within this distance of the junction entry (Town03 calibration below)


def yaw_of(w):
    return w.transform.rotation.yaw


def dyaw(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def town_rows(carla, town):
    m = carla.Map(town, open(os.path.join(XD, town + ".xodr"), encoding="utf-8").read())
    lights = [lm for lm in m.get_all_landmarks_of_type("1000001")]
    seen, rows = set(), []
    for w in m.generate_waypoints(2.0):
        if w.is_junction or w.lane_type != carla.LaneType.Driving:
            continue
        nxt = w.next(2.0)
        if not nxt or not any(n.is_junction for n in nxt):
            continue
        key = (w.road_id, w.lane_id, w.section_id)
        if key in seen:
            continue
        seen.add(key)
        h = yaw_of(w)
        exits = []
        for n in nxt:
            if not n.is_junction:
                continue
            far = n.next(25.0)
            exits += [dyaw(yaw_of(f), h) for f in far]
        straight_exit = any(d < 20.0 for d in exits)
        L, p, dz, z0 = 0.0, w, 0.0, w.transform.location.z
        while L < 150.0:
            prv = p.previous(2.0)
            if not prv or prv[0].is_junction or dyaw(yaw_of(prv[0]), h) > 10.0:
                break
            p, L = prv[0], L + 2.0
            if L <= DZ_SPAN_M:
                dz = max(dz, abs(p.transform.location.z - z0))
        loc = w.transform.location
        sig = any(lm.transform.location.distance(loc) < SIG_M for lm in lights)
        rows.append(dict(town=town, road=w.road_id, lane=w.lane_id, junction=nxt[0].get_junction().id if nxt[0].is_junction else None,
                         signalised=sig, straight_exit=straight_exit, straight_before_m=L, approach_dz_m=round(dz, 2),
                         qualifies=sig and straight_exit and L >= NEED_M and dz <= MAX_DZ_M))
    return rows


def main():
    sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]
    import scenegen_run as R
    carla = R.import_carla()
    towns = sys.argv[2:] or sorted(f[:-5] for f in os.listdir(XD) if f.endswith(".xodr"))
    allr, summ = [], []
    for t in towns:
        try:
            rows = town_rows(carla, t)
        except Exception as e:  # noqa: BLE001
            summ.append(dict(town=t, error=repr(e)[:120])); continue
        allr += rows
        summ.append(dict(town=t, junction_approaches=len(rows), signalised=sum(r["signalised"] for r in rows),
                         signalised_straight_exit=sum(r["signalised"] and r["straight_exit"] for r in rows),
                         not_level=sum(r["signalised"] and r["straight_exit"] and r["straight_before_m"] >= NEED_M and r["approach_dz_m"] > MAX_DZ_M for r in rows),
                         qualifying=sum(r["qualifies"] for r in rows),
                         qualifying_junctions=len({r["junction"] for r in rows if r["qualifies"]})))
        print(summ[-1], flush=True)
    with open(sys.argv[1], "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(dict.fromkeys(k for s in summ for k in s))); w.writeheader(); w.writerows(summ)
    with open(sys.argv[1].replace(".csv", "_approaches.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(allr[0])); w.writeheader(); w.writerows(allr)


if __name__ == "__main__":
    main()
