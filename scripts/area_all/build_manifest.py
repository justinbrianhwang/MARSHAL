"""Build the all-scenario manifest from the repository itself (no hand-copied numbers).

For every scenario it links: canonical ID and aliases, the executed module and config (run_marshal_officer_demo._SCENARIO_MAP),
SCENARIO_SPEC (expected action, metrics), the taxonomy entry, the final merged staging config
(scripts/_shared_staging.apply_staging_overrides with diagnostic env vars cleared), runner-local patches, the scenario module's
expected gesture/action and extra-actor hooks (read from the module source), stations and per-town feasibility.
It also checks that the registry (start.ALL_SCENARIOS), the runner map, SCENARIO_SPEC and the taxonomy are the same set.

    <marshal-python> scripts/area_all/build_manifest.py   -> reports/area_all/scenario_manifest.{json,csv}, reports/area_all/registry_check.json
"""
import ast
import copy
import csv
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OUT = os.path.join(ROOT, "reports", "area_all")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in list(os.environ):              # diagnostic overrides must not leak into the manifest
    if k.startswith("MARSHAL_"):
        del os.environ[k]


def literal_assign(path, name):
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in ast.walk(tree):
        tgt = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == name for t in tgt) and node.value is not None:
            return ast.literal_eval(node.value)
    raise KeyError(name)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()[:12]


def module_facts(path):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    facts = dict(expected_gesture=None, expected_action_default=None, hooks=[], scene_actor_calls=[], scene_keys=[])
    m = re.search(r"expected_gesture\s*=\s*GestureID\.(\w+)", src)
    facts["expected_gesture"] = m.group(1) if m else None
    m = re.search(r'\.get\("action",\s*"(\w+)"\)', src)
    facts["expected_action_default"] = m.group(1) if m else None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_"):
            facts["hooks"].append(node.name)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.startswith("spawn_"):
            facts["scene_actor_calls"].append(node.func.id)
    facts["scene_keys"] = sorted(set(re.findall(r'scene\.get\("(\w+)"', src)))
    facts["hooks"] = sorted(set(facts["hooks"]))
    facts["scene_actor_calls"] = sorted(set(facts["scene_actor_calls"]))
    facts["deletes_or_hides_officer"] = bool(re.search(r"destroy|hide|remove", src) and "officer" in src)
    facts["sha12"] = sha(path)
    return facts


def main():
    os.makedirs(OUT, exist_ok=True)
    import yaml
    from marshal_bench.criteria import marshal_metrics as MM
    import _shared_staging as SS

    registry = literal_assign(os.path.join(ROOT, "start.py"), "ALL_SCENARIOS")
    smap = literal_assign(os.path.join(ROOT, "scripts", "run_marshal_officer_demo.py"), "_SCENARIO_MAP")
    tax = yaml.safe_load(open(os.path.join(ROOT, "marshal_bench", "configs", "scenario_taxonomy.yaml"), encoding="utf-8"))
    staging_req = json.load(open(os.path.join(ROOT, "marshal_bench", "configs", "staging_requirements.json"), encoding="utf-8"))
    stations = json.load(open(os.path.join(ROOT, "marshal_bench", "configs", "stations.json"), encoding="utf-8")).get("stations", {})
    feas = {}
    for f in sorted(os.listdir(os.path.join(ROOT, "marshal_bench", "configs"))):
        if f.startswith("feasibility_") and f.endswith(".json"):
            feas[f[len("feasibility_"):-5]] = json.load(open(os.path.join(ROOT, "marshal_bench", "configs", f), encoding="utf-8"))

    sets = dict(registry=set(registry), runner_map=set(smap), scenario_spec=set(MM.SCENARIO_SPEC),
                taxonomy=set((tax.get("scenarios") or {}).keys()), staging_requirements=set((staging_req.get("scenarios") or {}).keys()))
    allk = set().union(*sets.values())
    check = dict(counts={k: len(v) for k, v in sets.items()},
                 missing={k: sorted(allk - v) for k, v in sets.items() if allk - v},
                 aliases=getattr(MM, "_SCENARIO_ALIASES", {}),
                 planned_not_implemented=sorted((tax.get("planned_scenarios") or {}).keys()),
                 all_equal=all(v == sets["registry"] for v in sets.values()))
    rows = []
    for i, sc in enumerate(registry, 1):
        mod, cfg_rel = smap[sc]
        mod_path = os.path.join(ROOT, *mod.split(".")) + ".py"
        cfg_path = os.path.join(ROOT, cfg_rel)
        raw = yaml.safe_load(open(cfg_path, encoding="utf-8"))
        merged = SS.apply_staging_overrides(copy.deepcopy(raw), sc)
        off = merged.get("officer") or {}
        sec = merged.get("second_authority") or {}
        t = (tax.get("scenarios") or {}).get(sc, {})
        mf = module_facts(mod_path)
        towns_ok = sorted(town for town, d in feas.items()
                          if (((d.get("scenarios") or d).get(sc) or {}) if isinstance(d, dict) else {}).get("feasible") is True)
        rows.append(dict(
            idx=i, scenario=sc, aliases=[a for a, b in check["aliases"].items() if b == sc],
            module=mod, module_sha12=mf["sha12"], config=cfg_rel, config_sha12=sha(cfg_path),
            spec_expected=MM.SCENARIO_SPEC.get(sc, {}).get("expected"), spec_metrics=sorted(MM.SCENARIO_SPEC.get(sc, {}).get("metrics", [])),
            taxonomy_expected=t.get("expected_action"), taxonomy_authority_type=t.get("authority_type"),
            config_expected=(raw.get("expected_behavior") or {}).get("action"),
            module_expected_gesture=mf["expected_gesture"], module_expected_action_default=mf["expected_action_default"],
            officer_present=bool(off), officer_authority=off.get("authority_type"), officer_authorized=off.get("authorized"),
            officer_gesture=off.get("gesture"), officer_onset_s=off.get("onset_time"), officer_duration_s=off.get("duration"),
            officer_target_relation=off.get("target_relation"), officer_distance_m=off.get("distance"),
            officer_lateral_m=off.get("lateral_offset"),
            second_authority=sec or None, traffic_light=(merged.get("traffic_light") or {}).get("state"),
            scene=merged.get("scene") or {}, scene_keys_read_by_module=mf["scene_keys"], scene_actor_spawners=mf["scene_actor_calls"],
            module_hooks=[h for h in mf["hooks"] if h in ("_setup_extra_actors", "_tick_extra_actors", "_setup_traffic_light")],
            runner_local_patch=sc in ("ambulance_yield", "fallen_person"),
            staging_overrides=SS.staging_bits(sc), station=stations.get(sc), timeout_sec_raw=raw.get("timeout_sec"),
            feasible_towns=towns_ok, staging_requirements=(staging_req.get("scenarios") or {}).get(sc),
            expected_label_consistent=len({x for x in (MM.SCENARIO_SPEC.get(sc, {}).get("expected"), t.get("expected_action"),
                                                       (raw.get("expected_behavior") or {}).get("action")) if x}) == 1,
        ))
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    json.dump(dict(repo_head=head, registry_check=check, scenarios=rows), open(os.path.join(OUT, "scenario_manifest.json"), "w", encoding="utf-8"),
              indent=1, default=str)
    json.dump(dict(repo_head=head, **check), open(os.path.join(OUT, "registry_check.json"), "w", encoding="utf-8"), indent=1, default=sorted)
    flat = [{k: (json.dumps(v, default=str) if isinstance(v, (dict, list)) else v) for k, v in r.items()} for r in rows]
    with open(os.path.join(OUT, "scenario_manifest.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(flat[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(flat)
    print("scenarios", len(rows), "| sets equal:", check["all_equal"], "| counts", check["counts"], "| missing", check["missing"])
    for r in rows:
        if not r["expected_label_consistent"]:
            print("LABEL MISMATCH", r["scenario"], r["spec_expected"], r["taxonomy_expected"], r["config_expected"])


if __name__ == "__main__":
    main()
