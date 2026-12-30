"""Post-fix Stage-4 sample: keep every original sample scene that is still VALID, then extend with the sampler's own
facet cover + seeded stratified fill (scripts/scenegen.py sample) up to 40. Writes the sample and the re-run list
(kept scenes whose definition changed + added scenes)."""
import collections, json, random, sys
sys.path.insert(0, "scripts")
import scenegen as SG
D = "reports/scenario_generation/data"
rows = [json.loads(l) for l in open(f"{D}/seed_0/manifest.jsonl", encoding="utf-8")]
old = {json.loads(l)["scenario_id"]: json.loads(l) for l in open(f"{D}/pre_stage4_fix/seed_0/manifest.jsonl", encoding="utf-8")}
by = {r["scenario_id"]: r for r in rows}
orig = [l.strip() for l in open(f"{D}/stage4/sample_ids.txt") if l.strip()]
V = sorted((r for r in rows if r["status"] == "VALID"), key=lambda r: r["scenario_id"])
pick = [by[i] for i in orig if by[i]["status"] == "VALID"]
need = {(i, f(r)) for r in V for i, f in enumerate(SG.FACETS)} - {(i, f(r)) for r in pick for i, f in enumerate(SG.FACETS)}
while need and len(pick) < 40:
    best = max((r for r in V if r not in pick), key=lambda r: (sum((i, f(r)) in need for i, f in enumerate(SG.FACETS)), r["scenario_id"]))
    if not any((i, f(best)) in need for i, f in enumerate(SG.FACETS)):
        break
    pick.append(best); need -= {(i, f(best)) for i, f in enumerate(SG.FACETS)}
rng = random.Random(0)
cells = collections.defaultdict(list)
for r in V:
    if r not in pick:
        cells[r["cell"]].append(r)
while len(pick) < 40 and any(cells.values()):
    for c in sorted(cells):
        if cells[c] and len(pick) < 40:
            pick.append(cells[c].pop(rng.randrange(len(cells[c]))))
ids = [r["scenario_id"] for r in pick]
def _behaviour(r):   # the configuration hash does not cover the derived behaviour; compare it as well
    return (r.get("events"), r.get("expected"), r.get("evaluator", {}).get("family"), r.get("timing"))


changed = [i for i in ids if i in orig and (old[i]["config_hash"] != by[i]["config_hash"] or _behaviour(old[i]) != _behaviour(by[i]))]
added = [i for i in ids if i not in orig]
# The recorded Stage-4b selection is data/stage4/sample_ids_postfix.txt and stage4b_ids.txt. Re-running on a later manifest
# selects a different sample, so the output goes to a new directory and existing files are never overwritten.
import os
OUT = sys.argv[1] if len(sys.argv) > 1 else "tmp/_scenegen/postfix_sample_out"
os.makedirs(OUT, exist_ok=True)
for name, lines in (("sample_ids_postfix.txt", ids), ("stage4b_ids.txt", changed + added)):
    path = os.path.join(OUT, name)
    if os.path.exists(path):
        sys.exit(f"{path} exists; choose another output directory")
    open(path, "w").write("\n".join(lines) + "\n")
dropped = [i for i in orig if by[i]["status"] != "VALID"]
print("kept", len(ids) - len(added), "changed", len(changed), "added", len(added), "dropped", len(dropped), "uncovered", sorted(map(str, need)))
print("dropped:", {i: by[i]["status"] for i in dropped})
print("families", collections.Counter(by[i]["evaluator"]["family"] for i in ids), "D", collections.Counter(by[i]["levels"]["D"] for i in ids))
