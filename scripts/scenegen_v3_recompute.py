"""Recompute the headline numbers of the v3 report from raw run data and check that the documents state them.

    python scripts/scenegen_v3_recompute.py <report_dir> <run_root> [<run_root> ...] -- <manifest> [<manifest> ...]

Sources: each run root's eval.csv (grades), the manifests (candidates, offline-valid, behaviours), the report data
(observation audit, creep replay, runner compatibility, stage counts). Every value is formatted as the documents write
it (thousands separator) and searched for in the named document. Writes <report_dir>/data/recompute.csv; exit 1 on any
mismatch.
"""
import collections
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenegen_diversity import behaviour_sig  # noqa: E402

i = sys.argv.index("--")
R, roots, mans = sys.argv[1], sys.argv[2:i], sys.argv[i + 1:]
D = os.path.join(R, "data")
rd = lambda p: list(csv.DictReader(open(p, encoding="utf-8")))  # noqa: E731
fmt = "{:,}".format

ev = [r for root in roots for r in rd(os.path.join(root, "eval.csv"))]
g = collections.Counter((r["controller"], r["ext_final_grade"]) for r in ev)
valid, cand = [], 0
for m in mans:
    for line in open(m, encoding="utf-8"):
        cand += 1
        sc = json.loads(line)
        if sc["status"] == "VALID":
            valid.append(sc)
obs = collections.Counter(r["status"] for r in rd(os.path.join(D, "observation_audit/episodes.csv")))
mech = collections.Counter(r["mechanism"] for r in rd(os.path.join(D, "failure_discovery/scene_mechanism.csv")))
mech_g2 = sum(r["mechanism"] == "creep_then_floor" and r["ref"] == "G2"
              for r in rd(os.path.join(D, "failure_discovery/scene_mechanism.csv")))
st = {r["stage"]: int(r["count"]) for r in rd(os.path.join(D, "funnel_stages/stage_counts.csv"))}
comp = {k: json.load(open(os.path.join(D, "runner_compat/summary.json")))[k] for k in ("overlap_v33", "compat_v33")}

checks = [
    ("episodes graded", fmt(len(ev)), "04", sum(r["ext_final_grade"] in ("G0", "G1", "G2", "G3") for r in ev) == len(ev)),
    ("reference G3", fmt(g[("oracle", "G3")]), "04", True),
    ("reference G2", fmt(g[("oracle", "G2")]), "04", True),
    ("experimental G3", fmt(g[("oracle_exp", "G3")]), "04", True),
    ("reference G1+G0 = 0", "0", "04", g[("oracle", "G1")] + g[("oracle", "G0")] == 0),
    ("experimental non-G3 = 0", "0", "04", sum(v for (c, k), v in g.items() if c == "oracle_exp" and k != "G3") == 0),
    ("candidates", fmt(cand), "00", True),
    ("offline-valid", fmt(len(valid)), "00", True),
    ("behaviours", str(len({behaviour_sig(s) for s in valid})), "00", True),
    ("observation VALID episodes", fmt(obs["VALID_OBSERVATION"]), "15", True),
    ("observation NO_OPP episodes", fmt(obs["NO_OBSERVATION_OPPORTUNITY"]), "15", True),
    ("creep mechanism scenes", fmt(mech["creep_then_floor"]), "14", True),
    ("creep mechanism G2", fmt(mech_g2), "14", mech_g2 == g[("oracle", "G2")]),
    ("corridor clear scenes", fmt(mech["clear_corridor"]), "14", True),
    ("blocked but cruising scenes", fmt(mech["blocked_but_cruising"]), "14", True),
    ("no STOP phase scenes", fmt(mech["no_stop_phase"]), "14", True),
    ("observation-audited", fmt(st["observation-audited (pose, frustum, vehicle-box occlusion)"]), "13", True),
    ("automatically validated", fmt(st["automatically validated (state-based evaluation)"]), "13", True),
    ("observation-audited in summary", fmt(st["observation-audited (pose, frustum, vehicle-box occlusion)"]), "00", True),
    ("proposal gate pending (several motifs)", fmt(st["proposal gate (motif count): review pending, several motifs (composed)"]), "00",
     st["proposal gate (motif count): review pending, several motifs (composed)"] == sum(len(x["motif_set"]) > 1 for x in valid)),
    ("proposal gate ready (one motif)", fmt(st["proposal gate (motif count): benchmark-ready, one motif (grounded)"]), "13",
     st["proposal gate (motif count): benchmark-ready, one motif (grounded)"] == sum(len(x["motif_set"]) == 1 for x in valid)),
    ("generator gate pending", fmt(st["generator gate (composition or perturbation): review pending"]), "00",
     st["generator gate (composition or perturbation): review pending"] == sum(
         (x.get("provenance") or {}).get("human_plausibility_review") == "PENDING" for x in valid)),
    ("generator gate ready", fmt(st["generator gate (composition or perturbation): benchmark-ready, unperturbed single motif"]), "13", True),
    ("distinct config hashes", "36,445", "13", "36445 distinct config hashes" in open(os.path.join(D, "funnel_stages/stage_counts.csv")).read()),
    ("contact rerun same grade", f"{comp['overlap_v33']['same_grade']}", "17", True),
    ("sample rerun same grade", f"{comp['compat_v33']['same_grade']}", "17", True),
]
docs = {os.path.basename(p)[:2]: open(os.path.join(R, p), encoding="utf-8").read()
        for p in os.listdir(R) if p.endswith(".md") and p[:2].isdigit()}
bad = 0
with open(os.path.join(D, "recompute.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["quantity", "recomputed", "document", "consistent_in_data", "found_in_document"])
    for name, val, doc, ok in checks:
        found = val in docs.get(doc, "")
        bad += not (ok and found)
        w.writerow([name, val, doc, ok, found])
        print(f"{'OK ' if ok and found else 'BAD'} {name}: {val} (doc {doc}{'' if found else ', NOT FOUND'})")
sys.exit(1 if bad else 0)
