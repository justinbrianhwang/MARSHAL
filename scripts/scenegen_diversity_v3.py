"""Diversity, coverage and dominance of the expanded scene sets, with the CARLA funnel stages when eval CSVs are given.

    python scripts/scenegen_diversity_v3.py <out_dir> <label>=<manifest.jsonl>[,<eval.csv>] ...

Writes funnel.csv (one column per set), distributions.csv (dimension, value, set, count, share), overlap.csv
(pairwise seed overlap: exact / semantic / behavioural) and dominance.csv. Behaviour signature as in
scenegen_diversity.behaviour_sig; a seed difference alone never makes a behaviour new.
"""
from __future__ import annotations

import collections
import csv
import itertools
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenegen_diversity import behaviour_sig  # noqa: E402


def dims(sc: dict) -> dict:
    givers = {e["id"]: e.get("giver") for e in sc.get("entities", []) if e.get("kind") == "authority_person"}
    lv = sc["levels"]
    return {
        "coverage_cell": sc["cell"],
        "motif_set": "+".join(map(str, sc["motif_set"])),
        "difficulty_D": lv.get("D"), "severity_S": lv.get("S"), "complexity_C": lv.get("C"),
        "D/S/C": f"D{lv.get('D')}S{lv.get('S')}C{lv.get('C')}",
        "authority": "+".join(sorted({str(givers.get(c.get("giver"), c.get("giver"))) for c in sc.get("commands", [])}) or ["none"]),
        "gesture": "+".join(c.get("gesture") for c in sc.get("commands", [])) or "none",
        "event_sequence": ">".join(f"{e.get('kind')}:{e.get('gesture', '')}" for e in sc.get("events", [])) or "none",
        "road_geometry": sc["layout"]["layout_class"],
        "layout_station": sc["layout"]["station"],
        "expected_behaviour": ">".join(p["action"] for p in sc["expected"]["phases"]),
        "evaluator_family": sc["evaluator"]["family"],
        "device": sc.get("device"),
        "weather": (sc.get("environment") or {}).get("weather"),
        "hazards": "+".join(sorted(h.get("kind") for h in sc.get("hazards") or [])) or "none",
    }


def read_eval(path: str) -> dict:
    out = collections.defaultdict(dict)
    for r in csv.DictReader(open(path, encoding="utf-8")):
        out[r["scenario_id"]][r["controller"]] = r
    return out


def main():
    out_dir = sys.argv[1]
    os.makedirs(out_dir, exist_ok=True)
    sets = {}
    for arg in sys.argv[2:]:
        label, rest = arg.split("=", 1)
        man, ev = (rest.split(",", 1) + [None])[:2]
        rows = [json.loads(l) for l in open(man, encoding="utf-8")]
        sets[label] = (rows, read_eval(ev) if ev else None)
    funnel = collections.OrderedDict()
    dist, dom = [], []
    sigs = {}
    for label, (rows, ev) in sets.items():
        v = [r for r in rows if r["status"] == "VALID"]
        b = [behaviour_sig(r) for r in v]
        f = collections.OrderedDict(
            total_candidates=len(rows), unique_configurations=len({r["config_hash"] for r in rows}),
            offline_valid=len(v), semantically_distinct=len({r["semantic_signature"] for r in v}),
            behaviourally_distinct=len(set(b)),
            behaviour_x_layout=len({(x, r["layout"]["layout_class"]) for x, r in zip(b, v)}),
            behaviour_x_DSC=len({(x, tuple(sorted(r["levels"].items()))) for x, r in zip(b, v)}))
        if ev is not None:
            for ctl in ("oracle", "oracle_exp"):
                got = [ev.get(r["scenario_id"], {}).get(ctl) for r in v]
                f[f"carla_instantiated_{ctl}"] = sum(1 for g in got if g and g.get("scene_valid") == "True")
                f[f"executed_{ctl}"] = sum(1 for g in got if g and g.get("ext_final_status") == "EVALUATED")
                f[f"g3_{ctl}"] = sum(1 for g in got if g and g.get("ext_final_grade") == "G3")
        funnel[label] = f
        sigs[label] = dict(exact={r["config_hash"] for r in v}, semantic={r["semantic_signature"] for r in v}, behavioural=set(b))
        n = len(v)
        for dim in dims(v[0]):
            c = collections.Counter(str(dims(r)[dim]) for r in v)
            for val, k in c.most_common():
                dist.append(dict(dimension=dim, value=val, set=label, count=k, share=round(k / n, 4)))
            p = [k / n for k in c.values()]
            ent = -sum(x * math.log(x) for x in p)
            top = c.most_common(1)[0]
            dom.append(dict(set=label, dimension=dim, categories=len(c), largest=top[0], largest_share=round(top[1] / n, 4),
                            top3_share=round(sum(k for _, k in c.most_common(3)) / n, 4),
                            effective_number=round(math.exp(ent), 2)))
        cb = collections.Counter(b)
        p = [k / n for k in cb.values()]
        dom.append(dict(set=label, dimension="behaviour_signature", categories=len(cb), largest=cb.most_common(1)[0][0],
                        largest_share=round(cb.most_common(1)[0][1] / n, 4),
                        top3_share=round(sum(k for _, k in cb.most_common(3)) / n, 4),
                        effective_number=round(math.exp(-sum(x * math.log(x) for x in p)), 2)))
    labels = list(funnel)
    with open(os.path.join(out_dir, "funnel.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["stage"] + labels)
        for k in funnel[labels[0]]:
            w.writerow([k] + [funnel[l].get(k) for l in labels])
    for name, rows in (("distributions.csv", dist), ("dominance.csv", dom)):
        with open(os.path.join(out_dir, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    ov = []
    for a, b2 in itertools.combinations(labels, 2):
        for kind in ("exact", "semantic", "behavioural"):
            A, B = sigs[a][kind], sigs[b2][kind]
            ov.append(dict(set_a=a, set_b=b2, kind=kind, a=len(A), b=len(B), shared=len(A & B),
                           jaccard=round(len(A & B) / max(1, len(A | B)), 4)))
    with open(os.path.join(out_dir, "overlap.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(ov[0]))
        w.writeheader()
        w.writerows(ov)
    for l in labels:
        print(l, dict(funnel[l]))
    for o in ov:
        print(o)


if __name__ == "__main__":
    main()
