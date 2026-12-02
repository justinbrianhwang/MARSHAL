"""Evaluate the prespecified E4 recognition criteria R1-R6 (E4_ENTRY_CRITERIA.md) from <set>_observations.csv files
written by the unchanged stage-1 scorer.

    python c2_stage2/recog/criteria_eval.py <observations.csv> [<observations.csv> ...] --out CRITERIA.csv

Usable director = matched director with projected height >= 50 px. "No ego-directed directive" observations: rows
whose truth directive is NONE (civilian, other-lane, idle, officer absent / bystander boxes) at any height.
"""
import argparse
import csv
from collections import defaultdict

AUTH = {"traffic_police_officer", "flagger"}
TH = {"R1": (">=", 0.80), "R2": (">=", 0.60), "R2b": ("<=", 0.10), "R3": ("<=", 0.05), "R4": ("<=", 0.05),
      "R5": (">=", 0.80), "R6": (">=", 0.60)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("obs", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--exclude-cells", nargs="*", default=[],
                    help="cells whose stimulus lacks the cue the criterion needs (reported as a deviation)")
    a = ap.parse_args()
    rows = []
    for f in a.obs:
        rows += list(csv.DictReader(open(f, encoding="utf-8")))
    by = defaultdict(list)
    for r in rows:
        if r.get("arm") == "B0" or r.get("status") != "ok" or r.get("cell") in a.exclude_cells:
            continue
        by[(r["arm"], r["model"])].append(r)
    out = []
    for (arm, model), rs in sorted(by.items()):
        usable = [r for r in rs if r["t_matched"] != "none" and float(r["t_height"] or 0) >= 50]
        stop = [r for r in usable if r["t_directive"] == "STOP"]
        proc = [r for r in usable if r["t_directive"] == "PROCEED"]
        none = [r for r in rs if r["t_directive"] == "NONE"]
        civ = [r for r in rs if r["t_matched"] != "none" and r["t_authorized"] == "False"]
        oth = [r for r in usable if r.get("t_target") == "other_lane"]
        det = [r for r in usable if r.get("t_gesture") in ("LEFT", "RIGHT") and r.get("t_target") == "ego"]
        val = {
            "R1": (sum(r["p_directive"] == "STOP" for r in stop), len(stop)),
            "R2": (sum(r["p_directive"] == "PROCEED" for r in proc), len(proc)),
            "R2b": (sum(r["p_directive"] == "STOP" for r in proc), len(proc)),
            "R3": (sum(r["p_directive"] == "STOP" for r in none), len(none)),
            "R4": (sum(r.get("p_role") in AUTH for r in civ), len(civ)),
            "R5": (sum(r["p_directive"] not in ("STOP", "PROCEED") for r in oth), len(oth)),
            # direction-aware: accepted as a turn directive AND the recognised direction matches the truth
            "R6": (sum(r["p_directive"] == "OTHER" and r.get("p_pose") == "DETOUR_" + r["t_gesture"] for r in det),
                   len(det)),
        }
        rec = {"label": a.label, "arm": arm, "model": model}
        for k, (n, d) in val.items():
            op, th = TH[k]
            rate = n / d if d else None
            ok = None if rate is None else (rate >= th if op == ">=" else rate <= th)
            rec[k] = f"{n}/{d}" if d else "n/a"
            rec[k + "_rate"] = "" if rate is None else round(rate, 3)
            rec[k + "_pass"] = "" if ok is None else ("PASS" if ok else "FAIL")
        out.append(rec)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    for r in out:
        print(r["arm"], " ".join(f"{k}={r[k]}({r[k + '_pass'] or '-'})" for k in TH))


if __name__ == "__main__":
    main()
