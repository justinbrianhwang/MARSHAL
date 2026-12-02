"""Pilot 4: F5 attribution from the logged mgr records (C7 rows, primary-governed periods, primary/shadow row divergence)."""
import json, glob, csv, collections
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parents[1]
out = []
for ep in sorted(glob.glob(str(ROOT / "e4/pilot4/*/s4_*"))):
    recs = [json.loads(l) for f in glob.glob(ep + "/**/recognition*.jsonl", recursive=True) for l in open(f, encoding="utf-8")]
    mg = [r for r in recs if r.get("kind") == "mgr"]
    c7 = [r["t"] for r in mg for x in r["rows_primary"] if x.get("row") == "C7"]
    prim = [r["t"] for r in mg if r.get("governed_by") == "primary"]
    div = [r["t"] for r in mg if [x.get("row") for x in r["rows_primary"]] != [x.get("row") for x in r["rows_shadow"]]]
    ceq = sum(r["c_primary"] != r["c_shadow"] for r in mg)
    p = Path(ep); out.append(dict(arm=p.parent.name, episode=p.name, mgr_records=len(mg), c7_t=";".join(map(str, c7)),
        primary_governed_first=prim[0] if prim else "", primary_governed_last=prim[-1] if prim else "", primary_governed_ticks=len(prim),
        row_divergence_first=div[0] if div else "", constraint_diff_ticks=ceq))
with open(HERE / "MGR_AUDIT.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
for r in out:
    if r["c7_t"] or r["primary_governed_ticks"] or r["row_divergence_first"] != "": print(r)
print(len(out), "episodes;", sum(r["mgr_records"] == 0 for r in out), "without mgr records")
