"""Pilots 2-4 (C4/D4) transition metrics from logged transitions and rendered arm truth (REV4 functions)."""
import sys, csv, collections, json
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "_review/rev4_scratch"))
import rev4_analysis as ra
T = collections.defaultdict(list)
for r in csv.DictReader(open(ROOT / "pilots/STATE_TRACE.csv", encoding="utf-8")):
    T[(r["run"], r["episode"])].append({"t": float(r["t"]), "from": r["from"] or None, "to": r["to"] or None,
                                        "rows": r["rows"]})
S = {(r["run"], r["episode"]): r for r in csv.DictReader(open(ROOT / "pilots/PILOT_SUMMARY.csv", encoding="utf-8"))}
out = []
for (run, epn), row in sorted(S.items()):
    pl, arm = run.split("/")
    if pl not in ("pilot2", "pilot3", "pilot4") or arm not in ("C4", "D4") or row["source"] != "observed":
        continue
    ep = ROOT / "e4" / pl / arm / epn
    tr = T.get((run, epn), [])
    tm = ra.transition_metrics(ep, tr)
    a2 = sum("A2]" in x["rows"] or "+A2+" in x["rows"] or x["rows"].endswith("+A2") or x["rows"] == "A2"
             for x in tr if x["to"] == "STOP")
    a2p = sum("A2P" in x["rows"] for x in tr)
    restop = sum(1 for i, x in enumerate(tr) if x["to"] == "STOP" and any(y["from"] == "STOP" and y["to"] != "STOP" for y in tr[:i]))
    out.append(dict(pilot=pl, arm=arm, system=row["system"], scenario=row["scenario"], verdict=row["strict_v2_verdict"],
                    collisions=row["collisions"], first_stop_t=row["stop_t"], release_t=row["release_t"],
                    false_releases=tm["false_releases"], down_stop_entries=tm["down_stop_entries"],
                    stop_at_end_while_down=tm["stop_at_end_while_down"], release_latency_s=tm["release_latency_s"],
                    truth_release_t=tm["truth_release_t"], a2_stop=a2, a2p=a2p, restops=restop,
                    min_line_before_release_m=row["min_line_before_release_m"], sustained_stop_line_m=row["sustained_stop_line_m"]))
with open(HERE / "P4_COMPARE.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
agg = collections.defaultdict(collections.Counter)
for r in out:
    a = agg[r["pilot"]]
    a["episodes"] += 1
    a["PASS"] += r["verdict"] == "PASS"
    a["false_releases"] += r["false_releases"]
    a["down_stop_entries"] += r["down_stop_entries"]
    a["stop_at_end_while_down"] += bool(r["stop_at_end_while_down"]) and r["scenario"] not in ("gs_absent", "gs_other_approach")
    a["a2_stop"] += r["a2_stop"]; a["a2p"] += r["a2p"]; a["restops"] += r["restops"]
    a["no_stop_in_stop_scen"] += r["scenario"] in ("gs_stop", "gs_occlusion", "gs_stop_proceed") and not r["first_stop_t"]
    a["crossed_line"] += (r["min_line_before_release_m"] in ("", None) or float(r["min_line_before_release_m"]) < 0) and r["scenario"] in ("gs_stop", "gs_occlusion", "gs_stop_proceed")
    a["collisions"] += int(r["collisions"] or 0)
for k, v in agg.items():
    print(k, dict(v))
lat = collections.defaultdict(list)
for r in out:
    if r["release_latency_s"] is not None: lat[(r["pilot"], r["scenario"])].append(r["release_latency_s"])
for k in sorted(lat): print(k, sorted(lat[k]))
