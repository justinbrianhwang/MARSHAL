"""F5 (candidate handover) counterfactual on logged observation streams (pilots 1-3, observed arms).

Valid only along the recorded trajectories (speed, frames and readings are those of the logged run). Baseline = the
frozen manager (or Stage-4 F3 manager for runs that logged it), candidate = the same plus F5 (REV9 design: C7 only
while the candidate's source is occluded, effective constraint = more restrictive of F5 manager and its shadow). Reports per episode the
first actionable acceptance, first STOP acceptance, releases, arms-down STOP entries and rendered-truth false releases.
"""
import sys, csv, json, glob
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "_review/rev4_scratch"))
sys.path.insert(0, str(ROOT / "framework"))
import rev4_analysis as ra
import manager_s4
mv3 = ra.mv3
ACT = mv3._m2.ACTIONABLE


def run(ep, f5):
    recs = ra.read_jsonl(ep / "c2_intervention/recognition_log.jsonl")
    cfg = next((r for r in recs if r.get("kind") == "config_v7"), {})
    f3 = bool(cfg.get("precaution_proceed_release"))
    stream = sorted((r for r in recs if r.get("kind") == "obs"), key=lambda r: (r["rho"], r["q"]))
    aliases = sorted((r for r in recs if r.get("kind") == "alias_apply"), key=lambda r: r["t"])   # REV10-3: every proposal
    prec, real = set(), set()
    m = manager_s4.DirectiveStateManagerS4(ra.manager_params(recs), prec, real, f3=f3, f5=f5)
    i = ia = 0
    tr = []
    for t, sp in ra.ticks(ep):
        while ia < len(aliases) and aliases[ia]["t"] <= t + 1e-9:
            a = aliases[ia]; m.alias(a["old"], a["new"], a["confidence"]); ia += 1
        b = []
        while i < len(stream) and stream[i]["rho"] <= t + 1e-9:
            r = stream[i]
            if r["cls"] in ACT and r.get("source") is not None:     # channel provenance sets (as _fuse maintains them)
                if r.get("gesture_src") in ("net_precaution", "vlm_precaution"):
                    prec.add(r["source"])
                elif f3:                                          # REV9-5: the channel records real provenance only with F3
                    real.add(r["source"])
            b.append(mv3.Observation(r["q"], r.get("source"), r["cls"], r["tau"], max(t, r["tau"]))); i += 1
        before = m.constraint(); n0 = len(m.records)
        m.step(t, b, sp)
        after = m.constraint()
        if after != before:
            tr.append({"t": t, "from": before, "to": after, "rows": "+".join(str(x.get("row")) for x in m.records[n0:])})
    return tr


rows = []
for ep in sorted(glob.glob(str(ROOT / "e4/pilot[123]/*/s4_observed_*"))):
    ep = Path(ep)
    base, cand = run(ep, False), run(ep, True)
    mb, mc = ra.transition_metrics(ep, base), ra.transition_metrics(ep, cand)
    first = lambda tr, f: next((x["t"] for x in tr if f(x)), None)
    rows.append(dict(run=ep.parent.parent.name + "/" + ep.parent.name, episode=ep.name,
                     changed=json.dumps(base) != json.dumps(cand),
                     act_base=first(base, lambda x: x["from"] is None and x["to"]), act_f5=first(cand, lambda x: x["from"] is None and x["to"]),
                     stop_base=first(base, lambda x: x["to"] == "STOP"), stop_f5=first(cand, lambda x: x["to"] == "STOP"),
                     c7c8=sum(("C7" in x["rows"]) or ("C8" in x["rows"]) for x in cand),
                     fr_base=mb["false_releases"], fr_f5=mc["false_releases"],
                     down_base=mb["down_stop_entries"], down_f5=mc["down_stop_entries"],
                     end_down_base=mb["stop_at_end_while_down"], end_down_f5=mc["stop_at_end_while_down"],
                     trans_base=" ".join(f'{x["t"]:.2f}:{x["to"]}[{x["rows"]}]' for x in base),
                     trans_f5=" ".join(f'{x["t"]:.2f}:{x["to"]}[{x["rows"]}]' for x in cand)))
with open(HERE / "F5_REPLAY.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
ch = [r for r in rows if r["changed"]]
print("episodes", len(rows), "changed", len(ch))
for k in ("fr", "down", "end_down"):
    print(k, sum(int(r[k + "_base"]) for r in rows), "->", sum(int(r[k + "_f5"]) for r in rows))
for r in ch:
    print(r["run"], r["episode"].replace("s4_observed_", "").replace("_C_s201", ""), "act", r["act_base"], "->", r["act_f5"],
          "stop", r["stop_base"], "->", r["stop_f5"], "fr", r["fr_base"], r["fr_f5"], "down", r["down_base"], r["down_f5"])
