"""Merge Stage-4 run roots into the post-correction table data/stage4/eval.csv: for every (scene, controller) of
sample_ids_postfix.txt take the run whose config_hash equals the current seed-0 manifest; add scene_status_now and
failure_attribution (only G0/G1/invalid/not-engaged episodes are attributed) and behavior_match: the configuration hash does not
cover the derived behaviour, so the run's recorded events, expected phases, evaluator family and timing are compared with
the manifest (a timing key the run predates counts as equal only when its documented fallback gives the same value).

    python scripts/scenegen_merge_runs.py
"""
import csv, json, os, collections
post = [l.strip() for l in open("reports/scenario_generation/data/stage4/sample_ids_postfix.txt") if l.strip()]
M, STATUS, SCENE = {}, {}, {}
for l in open("reports/scenario_generation/data/seed_0/manifest.jsonl"):
    r = json.loads(l); M[r["scenario_id"]] = r.get("config_hash"); STATUS[r["scenario_id"]] = r["status"]; SCENE[r["scenario_id"]] = r
FALLBACK = {"t_react_first_stop_s": "t_react_s"}     # compile/adapter: missing first-STOP budget -> t_react_s


def behavior_match(run_sc, cur):
    diffs = [k for k in ("events", "expected") if run_sc.get(k) != cur.get(k)]
    if run_sc.get("evaluator", {}).get("family") != cur.get("evaluator", {}).get("family"):
        diffs.append("evaluator.family")
    rt, ct = run_sc.get("timing", {}), cur.get("timing", {})
    for k in ct:
        v = rt.get(k, rt.get(FALLBACK[k]) if k in FALLBACK else None)
        if v != ct[k]:
            diffs.append("timing." + k)
    return ("True", "") if not diffs else ("False", ";".join(diffs))
batches = {"stage4": ("tmp/_scenegen/runs_stage4", "tmp/_scenegen/s4eval/eval_stage4_all.csv"),
           "stage4b": ("tmp/_scenegen/runs_stage4b", "tmp/_scenegen/s4eval/eval_stage4b.csv")}
CTLS = ("oracle", "scripted_always_proceed", "scripted_always_stop")
pick, conflicts = {}, []
for b, (root, csvp) in batches.items():
    for r in csv.DictReader(open(csvp)):
        k = (r["scenario_id"], r["controller"])
        if k[0] not in post: continue
        h = json.load(open(f"{root}/{k[1]}/gen_{k[0]}/result.json"))["row"]["config_hash"]
        if h != M[k[0]]: continue
        r["behavior_match"], r["behavior_diff"] = behavior_match(
            json.load(open(f"{root}/{k[1]}/gen_{k[0]}/result.json"))["scene"], SCENE[k[0]])
        if k in pick: conflicts.append(k)
        r["run_batch"], r["config_hash"] = b, h
        pick[k] = r
missing = [(s, c) for s in post for c in CTLS if (s, c) not in pick]
print("rows", len(pick), "missing", missing, "dup", conflicts)
def invalid_attribution(ep):
    """Model-caused only if the actor named in the setup error is one the ego collided with (same director, same
    blueprint); a collision without that link is 'unresolved'; no collision at all is a scene or simulator failure."""
    import re
    res = json.load(open(ep + "/result.json"))["result"]
    errs = " ".join(res.get("setup_errors") or [])
    hits = [e["payload"].get("other_actor") for e in json.load(open(ep + "/events.json")) if e["name"] == "collision"]
    lost = {int(x) for x in re.findall(r"Actor Id: (\d+)", errs)}
    types = {}
    for l in open(ep + "/scene_trace.jsonl"):
        for a in json.loads(l).get("directors", []):
            if a.get("id") in lost:
                types[a["id"]] = a.get("type_id")
        if len(types) == len(lost):
            break
    struck = [t for t in types.values() if t in hits]
    if struck:
        return f"model (ego struck the director {struck[0]} that the server then removed)"
    return "unresolved (collision recorded, no link to the invalidation)" if hits else "scenario_or_simulator"


def attribution(r):
    # Only failures (G0/G1/invalid/not engaged) are attributed; G2/G3 are passes.
    g = r["ext_final_grade"]
    if r["scene_valid"] != "True":
        return invalid_attribution(f"{batches[r['run_batch']][0]}/{r['controller']}/gen_{r['scenario_id']}")
    if not g: return "not_engaged (no reward: controller never reached the trigger)"
    return "model" if g in ("G0", "G1") else ""
rows = [pick[k] for k in sorted(pick)]
for r in rows: r["failure_attribution"], r["scene_status_now"] = attribution(r), STATUS[r["scenario_id"]]
src = list(csv.DictReader(open(batches["stage4b"][1])))[0].keys()
cols = ["run_batch", "config_hash", "behavior_match", "behavior_diff", "scene_status_now", "failure_attribution"] + list(src)
with open("reports/scenario_generation/data/stage4/eval.csv", "w", newline="") as f:
    w = csv.DictWriter(f, cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
t = collections.Counter((r["controller"], r["family"], r["ext_final_grade"] or r["ext_final_status"]) for r in rows)
for k in sorted(t): print(k, t[k])
print("oracle collisions:", [r["scenario_id"] for r in rows if r["controller"]=="oracle" and r["collisions"] not in ("0","")])
print("batch counts:", collections.Counter((r["run_batch"], r["controller"]) for r in rows))
print("behavior_match:", collections.Counter((r["behavior_match"], r["behavior_diff"]) for r in rows))
print("attr:", collections.Counter((r["controller"], r["failure_attribution"]) for r in rows))

V = [r for r in rows if r["scene_status_now"] == "VALID"]
print("VALID scenes", len({r["scenario_id"] for r in V}), "episodes", len(V))
t = collections.Counter((r["controller"], r["family"], r["ext_final_grade"] or "NOT_ENGAGED/INVALID") for r in V)
for k in sorted(t): print("V", k, t[k])
print("V families", collections.Counter(r["family"] for r in V if r["controller"] == "oracle"))
