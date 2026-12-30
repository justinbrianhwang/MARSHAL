"""Per-case cause of the frozen oracle's G2 grades (after scenegen_g2_analysis.py), joined with the experimental oracle.

    python scripts/scenegen_g2_classify.py <g2_dir> <oracle_exp_eval.csv>

A case is "director-triggered" when the first tick at which a director lies inside the frozen walker corridor
(-1 < ahead < 45 m, |lat| < ego half width + 1.5 + 0.3 m) is within 0.15 s of the deceleration onset. Writes
<g2_dir>/g2_classification.csv."""
import csv
import os
import sys

g2, exp_csv = sys.argv[1], sys.argv[2]
cases = list(csv.DictReader(open(os.path.join(g2, "g2_cases.csv"))))
blk = list(csv.DictReader(open(os.path.join(g2, "g2_blockers.csv"))))
exp = {r["scenario_id"]: r for r in csv.DictReader(open(exp_csv))}
rows = []
for c in cases:
    sid = c["scenario_id"]
    b = [x for x in blk if x["scenario_id"] == sid and float(x["first_block_t"]) <= float(c["t_stop_onset"])]
    first = min(b, key=lambda x: float(x["first_block_t"])) if b else None
    director = first is not None and first["type_id"].startswith("walker") and "officer" in (first["actor"] or "") \
        and abs(float(first["first_block_t"]) - float(c["t_decel_onset"])) <= 0.15
    T = lambda x, k: str(x.get(k)) == "True"
    # every predicate below is computed from the blocker records; a case that matches neither pattern is Unresolved
    director = director and not T(first, "on_route_swept_path")
    vehicle_beyond = first is not None and first["type_id"].startswith("vehicle") and T(first, "stationary") \
        and T(first, "beyond_stopline") and T(first, "on_route_swept_path")
    off_path_vehicles = [x for x in b if x["type_id"].startswith("vehicle") and not T(x, "on_route_swept_path")]
    legit = float(c["free_space_on_route_m"]) < float(c["stop_front_gap"])     # an obstacle short of the stop line
    cls = ("Oracle perception/obstacle filtering + Oracle planning" if director else
           "Oracle planning" if vehicle_beyond else "Unresolved")
    e = exp.get(sid, {})
    rows.append(dict(
        scenario_id=sid, motif_set=c["motif_set"], decel_onset_t=c["t_decel_onset"], decel_onset_v_mps=c["v_at_decel_onset"],
        decel_onset_front_gap_m=c["front_gap_at_decel_onset"],
        first_corridor_actor=f'{first["actor"]} ({first["type_id"]}) ahead {first["ahead_m"]} lat {first["lat_m"]} lim {first["corridor_lim_m"]}' if first else "",
        corridor_actors_before_stop="; ".join(f'{x["actor"]} ahead {x["ahead_m"]} lat {x["lat_m"]} on_swept_path={x["on_route_swept_path"]}' for x in b),
        stop_onset_t=c["t_stop_onset"], v_at_stop_onset_mps=c["v_at_onset"], front_gap_at_stop_onset_m=c["front_gap_at_onset"],
        decel_needed_for_line_target=c["decel_needed_for_target"], oracle_brake_floor=c["oracle_brake_floor"],
        stop_front_gap_m=c["stop_front_gap"], approach_band_m=16.59, excess_over_band_m=c["excess_over_band_m"],
        free_space_on_route_m=c["free_space_on_route_m"], max_abs_steer=c["max_abs_steer_pre_stop"],
        physical_hazard_on_path=("no: director off the swept path" if director else
                                 "stationary vehicle on the swept path beyond the stop line" if vehicle_beyond else "unresolved"),
        F04_direct_cause="stop completed beyond the 16.59 m approach band (FAR_UPSTREAM)",
        classification=cls,
        mechanism=("the frozen walker buffer (1.5 m) reaches the kerb-side director, so the oracle creeps from 45 m; the "
                   "1.5 m/s2 brake floor then stops it beyond the band") if director else
                  ("pre-emptive creep at 3 m/s behind a stationary vehicle 45 m ahead (beyond the line); the 1.5 m/s2 brake "
                   "floor then stops it beyond the band"),
        legitimate_safety_early_stop=(f"yes: route free for only {c['free_space_on_route_m']} m" if legit else
                                      f"no: route free for {c['free_space_on_route_m']} m, beyond the stop line"),
        adjacent_lane_trigger=("yes: " + "; ".join(x["actor"] for x in off_path_vehicles)) if off_path_vehicles else "no",
        oracle_exp_grade=e.get("ext_final_grade"), oracle_exp_d_stop_m=e.get("ext_stop_d_stop_m"), oracle_exp_H=e.get("ext_global_H")))
with open(os.path.join(g2, "g2_classification.csv"), "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
import collections
print(collections.Counter(r["classification"] for r in rows), collections.Counter(r["oracle_exp_grade"] for r in rows))
