"""Select the live recogniser configuration from a live-replay grid (development data only).

    python c2_stage2/recog/select_live_config.py <grid dir>     -> <grid dir>/SELECTION_TABLE.csv (+ prints the winner)

Inputs: <grid dir>/CRITERIA_DEV23.csv (criteria_eval on DEV-2 + DEV-3 corrected cells) and
<grid dir>/{DEV-2,DEV-3}_HYBV_ROLE_QUERIES.csv. L2 = role latency incl. queue, p95 as the lower order statistic
x[floor(0.95 (n-1))] of all role queries of the configuration. Ordering (deviation D5): number of criteria passed
among R1, R2, R2b, R3, R4, R5, R6 and L2 (<= 8 s), descending; then R3 rate ascending; then fewer role workers; then
the all-vote rule (K = 0) first; then the longer query period.
"""
import csv
import sys
from pathlib import Path

K = ("R1", "R2", "R2b", "R3", "R4", "R5", "R6")


def main(d):
    d = Path(d)
    q = [r for s in ("DEV-2", "DEV-3") for r in csv.DictReader(open(d / f"{s}_HYBV_ROLE_QUERIES.csv", encoding="utf-8"))]
    l2 = {}
    for c in {r["config"] for r in q}:
        x = sorted(float(r["role_latency_incl_queue_s"]) for r in q if r["config"] == c)
        l2[c] = x[int(0.95 * (len(x) - 1))]
    out = []
    for r in csv.DictReader(open(d / "CRITERIA_DEV23.csv", encoding="utf-8")):
        if not r["arm"].startswith("HYBV_"):
            continue
        c = r["arm"][5:]
        p, w, k, mode = c.split("_")
        out.append(dict(config=c, passed=sum(r[x + "_pass"] == "PASS" for x in K) + (l2[c] <= 8.0),
                        L2_p95_s=round(l2[c], 3), L2_pass=l2[c] <= 8.0, R3_rate=r["R3_rate"],
                        workers=int(w[1:]), K=int(k[1:]), period_s=float(p[1:]), parallel=mode == "PAR",
                        **{x: r[x] for x in K}, **{x + "_pass": r[x + "_pass"] for x in K}))
    out.sort(key=lambda o: (-o["passed"], float(o["R3_rate"] or 9), o["workers"], o["K"] != 0, -o["period_s"]))
    for i, o in enumerate(out, 1):
        o["rank"] = i
    with open(d / "SELECTION_TABLE.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["rank"] + [k for k in out[0] if k != "rank"])
        w.writeheader()
        w.writerows(out)
    for o in out[:8]:
        print(o["rank"], o["config"], o["passed"], "L2", o["L2_p95_s"], "R3", o["R3_rate"],
              *[f"{x}={o[x]}{o[x + '_pass'][:1]}" for x in K])
    return out[0]


if __name__ == "__main__":
    main(sys.argv[1])
