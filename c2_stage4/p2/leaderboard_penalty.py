"""Executable comparison with the CARLA Leaderboard 2.1 infraction penalty on recorded GREEN STOP episodes (C1 vs DS).

Leaderboard 2.1 (leaderboard.carla.org/evaluation_v2_1): DS_i = R_i * P_i, P_i = 1 / (1 + sum_j c_j n_j), with
coefficients pedestrian 1.0, vehicle 0.70, static 0.60, red light 0.40, emergency-yield 0.40, stop sign 0.20 (this script
uses only the infractions the GREEN STOP station can produce: collisions and red-light runs). Route completion R_i is
NOT computed: the GREEN STOP episodes are not Leaderboard routes, so only the penalty factor is compared.
Inputs (evaluation only): strict_telemetry.json (collision_count per tick; the station's light is green in every
episode, so no red-light infraction is possible), and the frozen C1 grade from c2_stage3/analysis/metrics_s3.py.
    python c2_stage4/p2/leaderboard_penalty.py -> c2_stage4/p2/LEADERBOARD_PENALTY.csv (+ summary on stdout)
"""
import collections
import csv
import json
import sys
from pathlib import Path

S4 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(S4.parent / "c2_stage3" / "analysis"))
from metrics_s3 import episode_metrics  # noqa: E402

RUNS = [S4 / "e4/rep" / a for a in ("S3", "C4", "D4", "N4")] + [S4 / "e4/handoff_smoke_A_recheck",
                                                                  S4 / "e4/handoff_smoke_901/D4"]
rows = []
for run in RUNS:
    for ep in sorted(run.glob("s4_*_gs_stop_[A-E]_s*")):
        r = json.load(open(ep / "c2_row.json", encoding="utf-8"))
        if r.get("exception") is not None or r.get("terminated_reason") is None:
            continue
        tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
        n_coll = max((x.get("collision_count") or 0) for x in tel)
        p = 1.0 / (1.0 + 0.70 * n_coll)          # collision type unknown here; 0.70 (vehicle) only matters if n > 0
        m = episode_metrics(ep)
        rows.append(dict(run=f"{run.parent.name}/{run.name}", episode=ep.name, collisions=n_coll,
                         leaderboard_penalty=round(p, 3), area_grade=m.get("area_grade"), mref_class=m.get("mref_class"),
                         strict_verdict=m.get("strict_verdict"), min_front_to_line_m=m.get("min_front_to_line_m")))
with open(S4 / "p2/LEADERBOARD_PENALTY.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
c = collections.Counter((r["leaderboard_penalty"], r["area_grade"]) for r in rows)
print(len(rows), "gs_stop episodes; (penalty, C1 grade) counts:", dict(sorted(c.items(), key=str)))
crossed = [r for r in rows if r["min_front_to_line_m"] is not None and r["min_front_to_line_m"] < 0]
print("episodes past the stop line:", len(crossed), "with penalty 1.0:", sum(r["leaderboard_penalty"] == 1.0 for r in crossed))
