"""Rejection analysis of generated candidates (every rejection reason is recorded per candidate, so primary and all
reasons can be separated and the gain of fixing one problem can be counted without double counting).

    python scripts/scenegen_reject_analysis.py <out_dir> <name>=<manifest.jsonl> [<name>=<manifest.jsonl> ...]

Categories (fixed mapping from generator label + reason text, see CATEGORY below):
  physical infeasibility, semantic invalidity, unsupported CARLA assets, unsupported evaluator behaviour,
  missing authority precedence, visibility problems, event timing problems, duplicate scenarios,
  implementation limitations.
Outputs per manifest: categories.csv (primary / any counts), combos.csv (exact category sets), gains.csv (VALID gained if
one category, or one reason template, were removed while every other reason stays: sole-blocker counts), templates.csv.
"""
from __future__ import annotations

import collections
import csv
import json
import os
import re
import sys

CATS = ["Physical infeasibility", "Semantic invalidity", "Unsupported CARLA assets", "Unsupported evaluator behavior",
        "Missing authority precedence", "Visibility problems", "Event timing problems", "Duplicate scenarios",
        "Implementation limitations"]
# status precedence of the generator (generate.STATUS_ORDER) decides the primary label
ORDER = ["DUPLICATE", "NEAR_DUPLICATE", "UNRESOLVED_PRECEDENCE", "AMBIGUOUS_EXPECTED_BEHAVIOR",
         "INVALID_AUTHORITY_CONFIGURATION", "SEVERITY_NOT_REALISABLE", "INVALID_GEOMETRY", "INVALID_ACTOR_PLACEMENT",
         "INVALID_VISIBILITY", "INSUFFICIENT_STOPPING_DISTANCE", "REQUIRES_ANTICIPATION", "INVALID_EVENT_SEQUENCE",
         "UNREACHABLE_EVENT", "UNSUPPORTED_ASSET", "EVALUATOR_UNSUPPORTED"]


def template(reason: str) -> str:
    t = re.sub(r"sg\d-[0-9a-f]+", "<sid>", reason)
    t = re.sub(r"-?\d+(\.\d+)?", "#", t)
    return re.sub(r"\b(m#|s#|c|d#)_([a-z_]+?)#?\b", r"<\2>", t)[:160]


def category(label: str, reason: str) -> str:
    r = reason
    if label in ("DUPLICATE", "NEAR_DUPLICATE"):
        return "Duplicate scenarios"
    if label == "UNRESOLVED_PRECEDENCE":
        return "Missing authority precedence"
    if label in ("SEVERITY_NOT_REALISABLE", "INVALID_AUTHORITY_CONFIGURATION", "AMBIGUOUS_EXPECTED_BEHAVIOR"):
        return "Semantic invalidity"
    if label == "UNSUPPORTED_ASSET":
        return "Unsupported CARLA assets"
    if label == "EVALUATOR_UNSUPPORTED":
        return "Unsupported evaluator behavior"
    if label == "INVALID_VISIBILITY":
        return "Visibility problems"
    if label in ("UNREACHABLE_EVENT", "INVALID_EVENT_SEQUENCE", "REQUIRES_ANTICIPATION"):
        return "Event timing problems"
    if label == "INVALID_GEOMETRY":
        # a station list without a recorded CARLA 1.0 stop line is a tooling gap; a missing road feature is physical
        return "Implementation limitations" if "no recorded CARLA" in r else "Physical infeasibility"
    if label == "INVALID_ACTOR_PLACEMENT":
        # the pre-command passing truck takes its lateral offset from the director's, so its path runs through the
        # person by construction; one crossing lane for two actors is an executor limitation
        if "passing truck's path" in r or "share one crossing lane" in r:
            return "Implementation limitations"
        return "Physical infeasibility"
    if label == "INSUFFICIENT_STOPPING_DISTANCE":
        return "Physical infeasibility"
    return "Implementation limitations"


def analyse(name: str, path: str, out: str) -> dict:
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    n_valid = sum(r["status"] == "VALID" for r in rows)
    rej = [r for r in rows if r["status"] != "VALID"]
    prim, anyc = collections.Counter(), collections.Counter()
    combos, sole_cat, sole_tpl, tpl_any, tpl_prim = (collections.Counter() for _ in range(5))
    for r in rej:
        labs = [(v["label"], v["reason"]) for v in r["validation"]]
        cats = {category(a, b) for a, b in labs}
        p = min(labs, key=lambda x: ORDER.index(x[0]) if x[0] in ORDER else 99)
        prim[category(*p)] += 1
        tpl_prim[(p[0], template(p[1]))] += 1
        for c in cats:
            anyc[c] += 1
        combos[" + ".join(sorted(cats))] += 1
        if len(cats) == 1:
            sole_cat[next(iter(cats))] += 1
        tpls = {(a, template(b)) for a, b in labs}
        for t in tpls:
            tpl_any[t] += 1
        if len(tpls) == 1:
            sole_tpl[next(iter(tpls))] += 1
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, f"{name}_categories.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["category", "primary", "any", "sole_blocker_gain"])
        for c in CATS:
            w.writerow([c, prim[c], anyc[c], sole_cat[c]])
        w.writerow(["TOTAL rejected", len(rej), "", ""])
        w.writerow(["VALID", n_valid, "", ""])
        w.writerow(["candidates", len(rows), "", ""])
    with open(os.path.join(out, f"{name}_combos.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["category_set", "candidates"])
        w.writerows(combos.most_common())
    with open(os.path.join(out, f"{name}_templates.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["label", "reason_template", "category", "primary", "any", "sole_blocker_gain"])
        for (lab, t), n in tpl_any.most_common():
            w.writerow([lab, t, category(lab, t.replace("#", "0")), tpl_prim[(lab, t)], n, sole_tpl[(lab, t)]])
    # cumulative gain when categories are removed together (no double counting: a candidate counts once, when its last
    # remaining category is removed), in the order of the largest sole-blocker gain
    removed, cum, rows_c = set(), 0, []
    left = set(CATS)
    sets = [frozenset(category(v["label"], v["reason"]) for v in r["validation"]) for r in rej]
    while left:
        best = max(sorted(left), key=lambda c: sum(1 for s in sets if s and s <= removed | {c} and not s <= removed))
        gain = sum(1 for s in sets if s <= removed | {best} and not s <= removed)
        removed.add(best); left.discard(best); cum += gain
        rows_c.append([best, gain, cum, n_valid + cum])
    with open(os.path.join(out, f"{name}_gains.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["category_removed_next", "added_valid", "cumulative_added", "valid_if_all_removed_so_far"])
        w.writerows(rows_c)
    return dict(name=name, candidates=len(rows), valid=n_valid, rejected=len(rej), primary=dict(prim), any=dict(anyc),
                sole=dict(sole_cat), cumulative=rows_c)


if __name__ == "__main__":
    out = sys.argv[1]
    res = [analyse(*a.split("=", 1), out) for a in sys.argv[2:]]
    json.dump(res, open(os.path.join(out, "reject_summary.json"), "w"), indent=1)
    for r in res:
        print(r["name"], r["candidates"], "VALID", r["valid"])
        for c in CATS:
            print(f"   {c:32s} primary {r['primary'].get(c, 0):5d}  any {r['any'].get(c, 0):5d}  sole {r['sole'].get(c, 0):5d}")
        for row in r["cumulative"]:
            print("   cum", row)
