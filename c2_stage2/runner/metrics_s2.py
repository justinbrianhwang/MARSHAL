"""Per-episode metrics for stage-2 runs with the UNCHANGED stage-1 E3 metric code (c2/e3/metrics_e3.py, imported
read-only; same evaluators, same definitions), plus the selector log of condition E.

    <transfuser_ui python> c2_stage2/runner/metrics_s2.py --runs c2_stage2/e3p/runs [more dirs] --out <csv>
"""
import argparse
import collections
import csv
import importlib.util
import json
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("metrics_e3_s1", WS / "c2/e3/metrics_e3.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ap = argparse.ArgumentParser()
ap.add_argument("--runs", nargs="+", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
rows = []
for d in a.runs:
    for ep in sorted(Path(d).glob("s2_*")):
        if not (ep / "c2_row.json").exists():
            continue
        r = m.episode_metrics(ep)
        r["episode"], r["run_dir"] = ep.name, Path(d).name
        sel, sw = collections.Counter(), 0
        logf = ep / "c2_intervention" / "intervention_log.jsonl"
        if logf.exists():
            for line in open(logf, encoding="utf-8"):
                x = json.loads(line)
                if x.get("selected"):
                    sel[x["selected"]] += 1
                sw += bool(x.get("mechanism_switch"))
        r["selected_ticks"] = json.dumps(dict(sel))
        r["mechanism_switches"] = sw
        rows.append(r)
keys = []
for r in rows:
    keys += [k for k in r if k not in keys]
Path(a.out).parent.mkdir(parents=True, exist_ok=True)
with open(a.out, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=keys)
    w.writeheader()
    w.writerows(rows)
print(len(rows), "episodes ->", a.out)
