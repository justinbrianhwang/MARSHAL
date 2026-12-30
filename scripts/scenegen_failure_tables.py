"""Failure-discovery tables: one mechanism label per scene (from the creep replay) and distributions by dimension.

    python scripts/scenegen_failure_tables.py <report_data_dir> <eval.csv> [<eval.csv> ...]

Mechanism of the reference oracle per scene: no_stop_phase | clear_corridor (no corridor actor before the first STOP)
| blocked_but_cruising (corridor actor, >= 4.1 m/s at the STOP) | creep_then_floor (corridor actor, < 4.1 m/s at the STOP).
Writes <data>/failure_discovery/scene_mechanism.csv and by_<dimension>.csv.
"""
import collections
import csv
import os
import sys

D, EVALS = sys.argv[1], sys.argv[2:]
O = os.path.join(D, "failure_discovery")
os.makedirs(O, exist_ok=True)
E = {r["scenario_id"]: r for p in EVALS for r in csv.DictReader(open(p, encoding="utf-8")) if r["controller"] == "oracle"}
G = {g["scenario_id"]: g for g in csv.DictReader(open(os.path.join(D, "full_run/tables/scene_grades.csv"), encoding="utf-8"))}
C = {r["episode"][4:]: r for r in csv.DictReader(open(os.path.join(D, "full_run/creep_trigger.csv"), encoding="utf-8"))}


def mech(c):
    if c is None:
        return "no_stop_phase"
    if not c["block_entity"]:
        return "clear_corridor"
    return "creep_then_floor" if float(c["speed_at_stop"]) < 4.1 else "blocked_but_cruising"


def blocker(c):
    if not c or not c["block_entity"]:
        return ""
    if c["block_entity"] == "director":
        return "director (walker)"
    t = c["block_type"]
    return t.split(".")[0] + ":" + ".".join(t.split(".")[1:])


rows = []
for sid, g in G.items():
    c, e = C.get(sid), E.get(sid, {})
    rows.append(dict(scenario_id=sid, seed=g["set"][-1], road_geometry=g["road_geometry"], motif_set=g["motif_set"],
                     D=g["difficulty_D"], S=g["severity_S"], C=g["complexity_C"], authority=g["authority"],
                     expected=g["expected_behaviour"], behaviour=g["behaviour"], ref=g["oracle"], exp=g["oracle_exp"],
                     mechanism=mech(c), blocker=blocker(c), block_beyond_line_m=(c or {}).get("block_beyond_line_m", ""),
                     speed_at_stop=(c or {}).get("speed_at_stop", ""), d_stop_ref=e.get("ext_stop_d_stop_m", "")))
with open(os.path.join(O, "scene_mechanism.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
for key in ("mechanism", "seed", "road_geometry", "motif_set", "D", "S", "C", "authority", "expected", "blocker", "behaviour"):
    c = collections.defaultdict(lambda: [0, 0, 0])
    for r in rows:
        v = c[r[key] or "(none)"]; v[0] += 1; v[1] += r["mechanism"] == "creep_then_floor"; v[2] += r["ref"] == "G2"
    out = [{key: k, "scenes": v[0], "creep_then_floor": v[1], "ref_G2": v[2], "G2_share": round(v[2] / v[0], 3),
            "G2_share_within_mechanism": round(v[2] / v[1], 3) if v[1] else ""} for k, v in sorted(c.items(), key=lambda x: -x[1][2])]
    with open(os.path.join(O, f"by_{key}.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
print(collections.Counter(r["mechanism"] for r in rows))
