"""Why no AIM gesture pair is strictly matched (first-round data, no new run).

    python scripts/gi2_aim_pairs.py <stage1 eval dir> <stage2 rep1 eval dir> <stage2 rep2 eval dir> <out_dir>

1. Per controller: the difference in trigger time and in speed at the trigger between the two episodes of each Stage 1
   pair, against the pair tolerances (0.25 s, 0.30 m/s).
2. The same two differences between repetitions of the SAME scene (Stage 1 run against repeat 1 and repeat 2): the
   spread a controller shows with nothing changed. A controller whose own repeats exceed the tolerance cannot give
   strictly matched pairs whatever the condition.
3. The number of gesture pairs that would count as matched at wider tolerances, and their outcome agreement
   (sensitivity only; the frozen tolerances are not changed).
"""
import csv, os, sys
from collections import defaultdict

TOL_T, TOL_V = 0.25, 0.30


def rd(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def q(xs, f):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(f * len(xs)))], 3) if xs else ""


def main():
    s1, r1, r2, out = sys.argv[1:5]; os.makedirs(out, exist_ok=True)
    pairs = rd(os.path.join(s1, "pairs.csv"))
    ep = {(r["controller"], r["scenario_id"]): r for r in rd(os.path.join(s1, "episodes.csv"))}
    rows = []
    by = defaultdict(list)
    for p in pairs:
        if p["t0_diff"] and p["v0_diff"]:
            by[(p["controller"], "gesture" if p["contrast"] != "presence" else "presence")].append(p)
    for (c, kind), pp in sorted(by.items()):
        dt = [abs(float(p["t0_diff"])) for p in pp]; dv = [abs(float(p["v0_diff"])) for p in pp]
        rows.append(dict(source="Stage 1 pairs", controller=c, kind=kind, n=len(pp), median_abs_dt_s=q(dt, .5), max_abs_dt_s=q(dt, 1),
                         median_abs_dv_mps=q(dv, .5), max_abs_dv_mps=q(dv, 1),
                         within_tolerance=sum(a <= TOL_T and b <= TOL_V for a, b in zip(dt, dv))))
    rep = defaultdict(list)
    for d in (r1, r2):
        for r in rd(os.path.join(d, "episodes.csv")):
            o = ep.get((r["controller"], r["scenario_id"]))
            if o and r["t0"] and o["t0"] and r["v0"] and o["v0"]:
                rep[r["controller"]].append((abs(float(r["t0"]) - float(o["t0"])), abs(float(r["v0"]) - float(o["v0"])),
                                             r["outcome"] == o["outcome"]))
    for c, xs in sorted(rep.items()):
        dt = [x[0] for x in xs]; dv = [x[1] for x in xs]
        rows.append(dict(source="same scene repeated", controller=c, kind="no change", n=len(xs), median_abs_dt_s=q(dt, .5), max_abs_dt_s=q(dt, 1),
                         median_abs_dv_mps=q(dv, .5), max_abs_dv_mps=q(dv, 1),
                         within_tolerance=sum(a <= TOL_T and b <= TOL_V for a, b in zip(dt, dv)), same_outcome=sum(x[2] for x in xs)))
    sens = []
    for c in ("aim", "interfuser"):
        pp = by[(c, "gesture")]
        for tt, tv in ((0.25, 0.30), (0.5, 0.5), (1.0, 1.0), (2.0, 1.5), (1e9, 1e9)):
            m = [p for p in pp if abs(float(p["t0_diff"])) <= tt and abs(float(p["v0_diff"])) <= tv]
            sens.append(dict(controller=c, tolerance_t_s=tt if tt < 1e8 else "none", tolerance_v_mps=tv if tv < 1e8 else "none",
                             gesture_pairs=len(pp), matched=len(m), same_outcome_class=sum(p["outcome_treated"] == p["outcome_control"] for p in m),
                             cleared_differs=sum(p["cleared_diff"] not in ("0.0", "0", "") for p in m)))
    for name, rr in (("aim_pair_matching.csv", rows), ("aim_pair_tolerance_sensitivity.csv", sens)):
        cols = []
        for r in rr:
            cols += [k for k in r if k not in cols]
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rr)
    for r in rows + sens:
        print(r)


if __name__ == "__main__":
    main()
