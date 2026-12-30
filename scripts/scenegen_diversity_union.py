"""Union of the funnel stages over several manifests (VALID scenes only), with CARLA stages from eval CSVs.

    python scripts/scenegen_diversity_union.py <out.csv> <manifest>,<eval.csv> [...]
"""
import csv, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenegen_diversity import behaviour_sig  # noqa: E402

v, ev = [], {}
for arg in sys.argv[2:]:
    man, e = arg.split(",")
    v += [r for r in (json.loads(l) for l in open(man, encoding="utf-8")) if r["status"] == "VALID"]
    for r in csv.DictReader(open(e, encoding="utf-8")):
        ev[(r["scenario_id"], r["controller"])] = r
b = [behaviour_sig(r) for r in v]
f = dict(offline_valid=len(v), unique_configurations=len({r["config_hash"] for r in v}),
         semantically_distinct=len({r["semantic_signature"] for r in v}), behaviourally_distinct=len(set(b)),
         behaviour_x_layout=len({(x, r["layout"]["layout_class"]) for x, r in zip(b, v)}),
         behaviour_x_DSC=len({(x, tuple(sorted(r["levels"].items()))) for x, r in zip(b, v)}))
for ctl in ("oracle", "oracle_exp"):
    got = [ev.get((r["scenario_id"], ctl)) for r in v]
    f[f"executed_{ctl}"] = sum(1 for g in got if g and g["ext_final_status"] == "EVALUATED")
    f[f"g3_{ctl}"] = sum(1 for g in got if g and g["ext_final_grade"] == "G3")
    f[f"behaviours_all_g3_{ctl}"] = len(set(b) - {x for x, g in zip(b, got) if not g or g["ext_final_grade"] != "G3"})
with open(sys.argv[1], "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh); w.writerow(["stage", "union"]); w.writerows(f.items())
print(f)
