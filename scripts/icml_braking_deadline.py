"""Time available between gesture onset and the latest brake command, from measured stopping distances.

    python scripts/icml_braking_deadline.py <braking_measured.csv> <out csv>

For each speed and each front-to-line gap at onset:  T = (gap - d_stop - margin) / v,  with d_stop measured
(scripts/icml_braking.py) for full brake ("emergency") and brake input 0.3 ("comfortable", about 3.8 m/s2), and with
the analytic model d = v t_r + v^2 / (2 a) + margin of the written proposal (t_r 1.3 s, a 3.4 m/s2, margin 1 m).
Speed is assumed constant until the brake command. Negative T = the stop cannot be completed before the line.
"""
import csv
import statistics
import sys
from collections import defaultdict

MARGIN, T_R, A = 1.0, 1.3, 3.4
GAPS = (16.6, 20.7)          # the two onset gaps of the paired scenes (trigger distances)


def main():
    g = defaultdict(list)
    for r in csv.DictReader(open(sys.argv[1], encoding="utf-8")):
        g[(int(r["target_kmh"]), float(r["brake"]))].append(r)
    rows = []
    for kmh in sorted({k[0] for k in g}):
        v = statistics.mean(float(x["v0_mps"]) for x in g[(kmh, 1.0)])
        de = statistics.mean(float(x["stop_distance_m"]) for x in g[(kmh, 1.0)])
        dc = statistics.mean(float(x["stop_distance_m"]) for x in g[(kmh, 0.3)])
        da = v * T_R + v * v / (2 * A)
        for gap in GAPS:
            rows.append(dict(target_kmh=kmh, v0_mps=round(v, 2), onset_gap_m=gap,
                             d_stop_emergency_measured_m=round(de, 2), d_stop_comfortable_measured_m=round(dc, 2),
                             d_stop_analytic_m=round(da, 2),
                             T_available_emergency_s=round((gap - de - MARGIN) / v, 2),
                             T_available_comfortable_s=round((gap - dc - MARGIN) / v, 2),
                             T_available_analytic_s=round((gap - da - MARGIN) / v + T_R, 2),
                             analytic_stop_fits=gap >= da + MARGIN))
    with open(sys.argv[2], "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(r["target_kmh"], r["onset_gap_m"], "emerg", r["T_available_emergency_s"], "comf", r["T_available_comfortable_s"],
              "analytic(incl. its 1.3 s reaction)", r["T_available_analytic_s"], r["analytic_stop_fits"])


if __name__ == "__main__":
    main()
