"""Every number the scenario-generation documents cite, recomputed from the generated manifests.

    python scripts/scenegen_stats.py [data_dir] > data_dir/doc_numbers.json
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
D = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "reports", "scenario_generation", "data")


def rows(name):
    return [json.loads(l) for l in open(os.path.join(D, name, "manifest.jsonl"), encoding="utf-8")]


def funnel(name):
    return {r[0]: int(r[1]) for r in (l.strip().split(",") for l in open(os.path.join(D, name, "tables", "funnel.csv")))
            if r[0] != "stage"}


out = {n: dict(funnel=funnel(n), status=collections.Counter(s["status"] for s in rows(n)))
       for n in ("seed_0", "seed_1", "seed_2", "seed_0_layoutx")}
S = rows("seed_0")
V = [s for s in S if s["status"] == "VALID"]
reasons = collections.Counter(r["label"] for s in S for r in s.get("validation", []))
vis = [r["reason"] for s in S for r in s.get("validation", []) if r["label"] == "INVALID_VISIBILITY"]
out["seed_0_detail"] = dict(
    valid_by_cell=collections.Counter(s["cell"] for s in V),
    valid_by_level={ax: collections.Counter(s["levels"][ax] for s in V) for ax in "DSC"},
    reason_label_counts=reasons,
    visibility_reasons=len(vis),
    visibility_by_giver=collections.Counter(next((w for w in ("responder", "flagger", "officer", "civilian", "guard") if w in t), "other")
                                            for t in vis),
    cell_motif_sets_with_valid=len({(s["cell"], tuple(s["motif_set"])) for s in V}),
    cell_motif_sets_total=len({(s["cell"], tuple(s["motif_set"])) for s in S}),
    dsc_cells_with_valid=len({(s["cell"], s["levels"]["D"], s["levels"]["S"], s["levels"]["C"]) for s in V}),
    d_trigger_range=[min(s["timing"]["d_trigger_m"] for s in V), max(s["timing"]["d_trigger_m"] for s in V)],
    t_react_values=sorted({s["timing"]["t_react_s"] for s in V}),
    av_comfortable_all=all(s["timing"].get("av_reference", {}).get("comfortable", {}).get("feasible") is True for s in V),
    unique_signatures=len({s["semantic_signature"] for s in V}),
    families=collections.Counter(s["evaluator"]["family"] for s in V),
    stations=collections.Counter(s["layout"]["station"] for s in V),
    evaluator_unsupported_sequences=collections.Counter(
        r["reason"].split("phase sequence ")[1].split(" is not")[0] for s in S for r in s.get("validation", [])
        if r["label"] == "EVALUATOR_UNSUPPORTED"),
    first_stop_budget_extended=sum(1 for s in V if s["timing"].get("t_react_first_stop_s") != s["timing"]["t_react_s"]),
)
# sensitivity of the VALID count to the assumed legibility floor (regenerates seed 0 with the floor changed)
from marshal_bench.scenegen import generate as G  # noqa: E402
_px = G.MIN_PERSON_PX
out["seed_0_detail"]["valid_by_min_person_px"] = {}
for px in (30.0, 35.0, 40.0, 50.0):
    G.MIN_PERSON_PX = px
    out["seed_0_detail"]["valid_by_min_person_px"][str(int(px))] = sum(s["status"] == "VALID" for s in G.generate_seed(0))
G.MIN_PERSON_PX = _px
json.dump(out, sys.stdout, indent=1, default=str)
