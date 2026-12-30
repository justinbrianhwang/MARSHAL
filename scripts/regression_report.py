"""All-model regression across evaluator versions and the scenario repair.

    python scripts/regression_report.py <out_dir> <tag>=<episode_results.csv> ... [--replace <tag>=<episode_results.csv>]

Columns are applied left to right (e.g. original=area-0.7, region=area-0.7.1, budget=area-0.7.2, geometry=area-0.7.3);
--replace substitutes episodes re-run in a changed environment (matched on system/scenario/seed) into a final column.
Normalised grade = 100 * mean(grade value) / 3 over graded episodes (G3 = 3, G2 = 2, G1 = 1, G0 = 0); UNGRADED and
missing episodes and invalid scenes are counted, not scored. --replace may repeat.
"""
import csv
import os
import sys
from collections import Counter, defaultdict

VAL = {"G3": 3, "G2": 2, "G1": 1, "G0": 0}


def load(path):
    out = {}
    for r in csv.DictReader(open(path, encoding="utf-8")):
        # a scene the generator declared invalid is never scored (area status INVALID_SCENE, from the scene-setup record).
        # A strict INVALID verdict can also mean a controller/adapter failure: that is the system's result and stays graded.
        bad = "INVALID_SCENE" in (r.get("area_status") or "")
        out[(r["system"], r["scenario"], r["seed"])] = ("INVALID_SCENE" if bad else (r["area_grade"] or "UNGRADED"), r["codes"])
    return out


def norm(grades):
    g = [VAL[x] for x in grades if x in VAL]
    return round(100.0 * sum(g) / (3 * len(g)), 2) if g else None


def main(argv):
    out_dir = argv[0]
    cols, repl = [], None
    it = iter(argv[1:])
    for a in it:
        if a == "--replace":
            tag, p = next(it).split("=", 1)   # repeatable: later sets override earlier ones
            repl = (tag, {**(repl[1] if repl else {}), **load(p)})
        else:
            tag, p = a.split("=", 1)
            cols.append((tag, load(p)))
    os.makedirs(out_dir, exist_ok=True)
    keys = sorted(set().union(*[set(d) for _t, d in cols]))
    tags = [t for t, _d in cols] + ([repl[0]] if repl else [])
    rows = []
    for k in keys:
        r = dict(system=k[0], scenario=k[1], seed=k[2])
        for t, d in cols:
            r[t], r[t + "_codes"] = d.get(k, ("MISSING", ""))
        if repl:
            r[repl[0]], r[repl[0] + "_codes"] = repl[1].get(k, (r[cols[-1][0]], r[cols[-1][0] + "_codes"]))
            r["environment_rerun"] = k in repl[1]
        rows.append(r)
    with open(os.path.join(out_dir, "episode_all_versions.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    # per system: counts and normalised grade per column, and the change attributable to each step
    summ = []
    for sysname in sorted({r["system"] for r in rows}):
        R = [r for r in rows if r["system"] == sysname]
        s = dict(system=sysname, episodes=len(R))
        prev = None
        for t in tags:
            c = Counter(r[t] for r in R)
            s.update({f"{t}_G3": c["G3"], f"{t}_G2": c["G2"], f"{t}_G1": c["G1"], f"{t}_G0": c["G0"],
                      f"{t}_ungraded": c["UNGRADED"] + c["MISSING"], f"{t}_invalid_scene": c["INVALID_SCENE"], f"{t}_norm": norm([r[t] for r in R])})
            if prev:
                s[f"{t}_changed_episodes"] = sum(r[t] != r[prev] for r in R)
                s[f"{t}_up"] = sum(r[t] in VAL and r[prev] in VAL and VAL[r[t]] > VAL[r[prev]] for r in R)
                s[f"{t}_down"] = sum(r[t] in VAL and r[prev] in VAL and VAL[r[t]] < VAL[r[prev]] for r in R)
            prev = t
        summ.append(s)
    with open(os.path.join(out_dir, "system_summary.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summ[0]))
        w.writeheader()
        w.writerows(summ)
    # transitions per step
    tr = defaultdict(Counter)
    for r in rows:
        for a, b in zip(tags, tags[1:]):
            if r[a] != r[b]:
                tr[(a, b)][(r["system"], r["scenario"], r[a], r[b])] += 1
    with open(os.path.join(out_dir, "grade_transitions.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["from_column", "to_column", "system", "scenario", "from_grade", "to_grade", "episodes"])
        for (a, b), c in tr.items():
            for (sy, sc, ga, gb), n in sorted(c.items()):
                w.writerow([a, b, sy, sc, ga, gb, n])
    for s in summ:
        print(s["system"].ljust(12), " ".join(f"{t}:{s[t + '_norm']}" for t in tags))


if __name__ == "__main__":
    main(sys.argv[1:])
