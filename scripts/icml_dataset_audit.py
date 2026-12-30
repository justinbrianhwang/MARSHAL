"""Offline recount of the generated scenario set (scenario generation v3) from manifests and run files.

  python scripts/icml_dataset_audit.py

Reads only. Writes CSV / JSON under reports/marshal_icml_benchmark/_work/dataset/.
Sources: generation manifests named by each run_lock.json, tmp/_scenegen_v3/runs/expanded_s{0,1,2} (run_log.jsonl,
eval.csv, events.json, result.json), reports/scenario_generation_v3/data (derived audit tables, used where stated).
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports/marshal_icml_benchmark/_work/dataset"
RUNS = ROOT / "tmp/_scenegen_v3/runs"
V3 = ROOT / "reports/scenario_generation_v3/data"
SEEDS = (0, 1, 2)
C = collections.Counter
RELEASES = ("PROCEED", "RELEASE", "FIRST_ARRIVAL_CLEARS", "IDLE")
CLAIM = dict(valid={0: 1136, 1: 1126, 2: 1150}, total=3412, exp_g3=3412, ref_g3=2691, ref_g2=721, episodes=6824,
             behaviours=66, tests=787)


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def h16(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def write(name, rows, keys=None):
    rows = list(rows)
    keys = keys or list(dict.fromkeys(k for r in rows for k in r))
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def rd(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------------------------------------ keys
def behaviour_key(sc):
    """Same key as scripts/scenegen_diversity.py:30 (behaviour_sig), re-implemented here."""
    givers = {e["id"]: e.get("giver") for e in sc["entities"] if e.get("kind") == "authority_person"}
    cmds = sorted((givers.get(c.get("giver"), c.get("giver")), c.get("gesture"), c.get("addressee", "ego"), c.get("clear", True),
                   json.dumps(c.get("checks"), sort_keys=True)) for c in sc["commands"])
    return h16(dict(cell=sc["cell"], motifs=sc["motif_set"], device=sc["device"], cmds=cmds,
                    phases=[p["action"] for p in sc["expected"]["phases"]], occupant=sc["severity"]["occupant"]))


def authority_combo(sc):
    kinds = {e["giver"] for e in sc["entities"] if e.get("kind") == "authority_person"}
    kinds |= {c["giver"] for c in sc["commands"] if c["giver"] in ("dark_signal", "stop_arm")}
    return "+".join(sorted(kinds)) or "none"


def phases(sc):
    return ">".join(p["action"] for p in sc["expected"]["phases"])


def gesture_seq(sc):
    """Commands in generator order: giver kind:gesture, with addressee / clarity flags where not default."""
    g = {e["id"]: e.get("giver") for e in sc["entities"] if e.get("kind") == "authority_person"}
    out = []
    for e in sc["events"]:
        if e["kind"] == "command":
            out.append(f"{g.get(e['giver'], e['giver'])}:{e['gesture']}" + ("" if e["addressee"] == "ego" else "@other")
                       + ("" if e["clear"] else "?"))
    return ">".join(out)


def interaction(sc):
    roles = sorted({e.get("role") for e in sc["entities"] if e.get("role") and e.get("role") not in ("background", "parked", "oncoming")})
    return "hz[" + ",".join(sorted({h["kind"] + ":" + h["lane"] for h in sc["hazards"]})) + "] roles[" + ",".join(roles) + "]"


def visibility_cond(sc):
    occ = sorted({e["role"] for e in sc["entities"] if e.get("role") in ("occluder", "pre_command_occluder", "lead_occluder")})
    unclear = any(not c.get("clear", True) for c in sc["commands"])
    return f"D{sc['levels']['D']}:{sc['environment']['difficulty_choice']}|occ[{','.join(occ)}]|unclear={int(unclear)}"


def structure_key(sc):
    """Behaviour key + road-geometry class + difficulty realisation + non-background roles. Drops: seed, continuous
    draws, station position inside a class, weather name, background count (complexity level)."""
    return h16([behaviour_key(sc), sc["layout"]["layout_class"], sc["environment"]["difficulty_choice"], sc["timing"]["a_ref"],
                sorted({e.get("role") or e.get("giver") or e["kind"] for e in sc["entities"] if e.get("role") not in ("background", "parked", "oncoming")})])


def event_classes(sc):
    """Trigger classes of one scene's event list (generate.py:804 _events; executor marshal_generated_demo.py:420 _due)."""
    ents = {e["id"]: e for e in sc["entities"]}
    n = C()
    last = {}
    for e in sc["events"]:
        t = e["trigger"]
        n["type:" + t["type"]] += 1
        if "fallback_s" in t:
            n["time_fallback_abs"] += 1
        if "fallback_after_s" in t:
            n["time_fallback_rel"] += 1
        if "not_before_s" in t:
            n["time_not_before"] += 1
        if t.get("after"):
            n["previous_event_dependency"] += 1
        if e["kind"] == "command":
            n["command"] += 1
            if e["gesture"] in RELEASES:
                n["instruction_release"] += 1
            prev = last.get(e["giver"])
            if prev is not None:
                n["gesture_transition_same_giver"] += 1
                if prev in RELEASES and e["gesture"] in ("STOP", "HOLD", "STOP_ARM"):
                    n["instruction_reversal_go_to_stop"] += 1
            last[e["giver"]] = e["gesture"]
        else:
            kind = (ents.get(e["actor"]) or {}).get("kind")
            n["actor_event"] += 1
            n["vehicle_movement" if kind == "vehicle" else "pedestrian_movement"] += 1
            if e["action"] in ("occlude", "shuttle", "lead"):
                n["occlusion_actor"] += 1
            if e["id"] == "s3_enter":
                n["hazard_appearance"] += 1
            if e["action"] == "remove":
                n["hazard_clearance"] += 1
    if sc.get("conflicting"):
        n["conflicting_commands_scene"] += 1
    if any(e.get("role") == "crossing" for e in sc["entities"]):     # no event row: starts with the first command
        n["implicit_crossing_person"] += 1
        n["pedestrian_movement"] += 1
        n["hazard_appearance"] += 1
    return n


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    res = collections.OrderedDict()
    checks = []

    def chk(name, got, want, src):
        checks.append(dict(quantity=name, recomputed=got, claimed=want, match=(got == want), source=src))

    # -------------------------------------------------------------------------------------------- A: raw load
    cand, valid, ev, logs = {}, {}, {}, {}
    funnel, status_rows, runner_rows = [], [], []
    import marshal_bench.scenegen.generate as G
    for s in SEEDS:
        rdir = RUNS / f"expanded_s{s}"
        lock = json.load(open(rdir / "run_lock.json", encoding="utf-8"))
        man = ROOT / lock["manifest"]
        rows = [json.loads(l) for l in open(man, encoding="utf-8")]
        cand[s] = rows
        valid[s] = [r for r in rows if r["status"] == "VALID"]
        ids = [x for x in open(ROOT / f"tmp/_scenegen_v3/ids/expanded_s{s}.txt").read().split()]
        ev[s] = rd(rdir / "eval.csv")
        logs[s] = [json.loads(l) for l in open(rdir / "run_log.jsonl", encoding="utf-8")]
        vid = {r["scenario_id"] for r in valid[s]}
        f = collections.OrderedDict(seed=s, manifest=lock["manifest"], manifest_sha256_matches_lock=sha(man) == lock["manifest_sha256"])
        f["generated_candidates"] = len(rows)
        f["distinct_config_hashes"] = len({r["config_hash"] for r in rows})
        st = C(r["status"] for r in rows)
        anyl = C(l for r in rows for l in {v["label"] for v in r["validation"]})
        for lab in G.STATUS_ORDER[1:]:
            f[f"rejected_status_{lab}"] = st.get(lab, 0)
            status_rows.append(dict(seed=s, label=lab, candidates_with_status=st.get(lab, 0), candidates_with_label_any=anyl.get(lab, 0)))
        f["offline_valid"] = len(valid[s])
        f["ids_listed_for_run"] = len(ids)
        f["ids_equal_valid_set"] = set(ids) == vid
        f["locked_scenes"] = len(lock["scenes"])
        f["run_log_rows"] = len(logs[s])
        f["run_log_attempt_gt0"] = sum(1 for r in logs[s] if r.get("attempt"))
        f["run_log_exceptions"] = sum(1 for r in logs[s] if r.get("exception"))
        f["invalid_setup_dir_exists"] = (rdir / "_invalid_setup").exists()
        for ctl in ("oracle", "oracle_exp"):
            e = [r for r in ev[s] if r["controller"] == ctl]
            f[f"episode_dirs_{ctl}"] = sum(1 for d in os.scandir(rdir / ctl) if d.is_dir())
            f[f"eval_rows_{ctl}"] = len(e)
            f[f"eval_ids_equal_valid_{ctl}"] = {r["scenario_id"] for r in e} == vid
            f[f"scene_valid_{ctl}"] = sum(r["scene_valid"] == "True" for r in e)
            f[f"evaluated_{ctl}"] = sum(r["ext_final_status"] == "EVALUATED" for r in e)
            for g in ("G3", "G2", "G1", "G0"):
                f[f"{g}_{ctl}"] = sum(r["ext_final_grade"] == g for r in e)
        funnel.append(f)
        chk(f"seed {s} valid configurations", len(valid[s]), CLAIM["valid"][s], lock["manifest"])
        # runner code identity of this run
        cur = {p: (sha(ROOT / p) if (ROOT / p).exists() else None) for p in lock["files"]}
        runner_rows += [dict(run=f"expanded_s{s}", created=lock["created"], file=p, sha256_locked=h, same_as_worktree_now=cur[p] == h)
                        for p, h in lock["files"].items()]
    allv = [r for s in SEEDS for r in valid[s]]
    alle = [r for s in SEEDS for r in ev[s]]
    grade = {(r["scenario_id"], r["controller"]): r for r in alle}
    chk("total valid configurations", len(allv), CLAIM["total"], "three manifests")
    chk("oracle episodes graded", len(alle), CLAIM["episodes"], "tmp/_scenegen_v3/runs/expanded_s*/eval.csv")
    chk("experimental oracle G3", sum(r["controller"] == "oracle_exp" and r["ext_final_grade"] == "G3" for r in alle), CLAIM["exp_g3"], "eval.csv")
    chk("frozen oracle G3", sum(r["controller"] == "oracle" and r["ext_final_grade"] == "G3" for r in alle), CLAIM["ref_g3"], "eval.csv")
    chk("frozen oracle G2", sum(r["controller"] == "oracle" and r["ext_final_grade"] == "G2" for r in alle), CLAIM["ref_g2"], "eval.csv")
    beh = {r["scenario_id"]: behaviour_key(r) for r in allv}
    chk("distinct behavioural patterns", len(set(beh.values())), CLAIM["behaviours"], "behaviour key, see notes")
    pt = V3 / "tests/pytest_v36.txt"
    chk("tests passed in saved runner-v3.6 test output", sum(1 for l in open(pt, encoding="utf-8", errors="replace") if l.startswith("PASSED")),
        CLAIM["tests"], "reports/scenario_generation_v3/data/tests/pytest_v36.txt")
    # runner version of the expanded run against the recorded v3.x hash lists
    vers = {}
    for v in ("v33", "v34", "v35", "v36"):
        p = V3 / f"hashes/sha256_runner_{v}.txt"
        vers[v] = {l.split()[1].lstrip("*"): l.split()[0] for l in open(p, encoding="utf-8") if l.strip()}
    lock0 = json.load(open(RUNS / "expanded_s0/run_lock.json", encoding="utf-8"))["files"]
    res["expanded_run_files_equal_to_v36_list"] = {p: lock0.get(p) == h for p, h in vers["v36"].items() if p in lock0}
    res["expanded_run_matches_runner_v36"] = all(res["expanded_run_files_equal_to_v36_list"].values())
    sets = []
    for d in sorted(os.scandir(RUNS), key=lambda d: d.name):
        lk = Path(d.path) / "run_lock.json"
        if not lk.exists():
            sets.append(dict(run=d.name, run_lock=False))
            continue
        L_ = json.load(open(lk, encoding="utf-8"))
        match = [v for v, hh in vers.items() if all(L_["files"].get(p) == h for p, h in hh.items() if p in L_["files"])]
        nlog = sum(1 for _ in open(Path(d.path) / "run_log.jsonl", encoding="utf-8")) if (Path(d.path) / "run_log.jsonl").exists() else 0
        sets.append(dict(run=d.name, run_lock=True, created=L_["created"], scenes=len(L_["scenes"]), run_log_rows=nlog,
                         common_py_sha=L_["files"].get("marshal_bench/scenarios/_common.py", "")[:8],
                         executor_sha=L_["files"].get("marshal_bench/scenarios/marshal_generated_demo.py", "")[:8],
                         matches_hash_list=";".join(match) or "none (pre-v3.3)"))
    write("runner_versions_by_run.csv", sets)
    write("runner_lock_files_expanded.csv", runner_rows)

    # reproducibility: regenerate every VALID row from (seed, template, index) and compare the configuration hash
    G.enable_v2()
    G.LAYOUT_DB = str(ROOT / "marshal_bench/scenegen/layouts_town03_v2.json")
    try:
        import shapely  # noqa: F401
        res["regeneration_note"] = "repository AV-reference module used"
    except ModuleNotFoundError:
        # the AV-reference stopping value is logged under timing only (generate.py:1011-1016) and is not part of the
        # configuration hash (generate.py:107-111), so a stand-in keeps the hash comparison exact without shapely
        import types
        m = types.ModuleType("marshal_bench.validation.feasibility")
        m.stop_feasibility = lambda *a, **k: dict(comfortable=None, maximum=None)
        sys.modules["marshal_bench.validation.feasibility"] = m
        res["regeneration_note"] = "shapely absent: logged-only AV-reference value stubbed (not hashed)"
    try:
        bad = [r["scenario_id"] for r in allv
               if G.generate(r["master_seed"], r["template_id"], r["scenario_index"], layout_expansion=True)["config_hash"] != r["config_hash"]]
        res["regenerated_valid_rows_same_config_hash"] = f"{len(allv) - len(bad)}/{len(allv)}"
    except Exception as e:  # noqa: BLE001
        res["regenerated_valid_rows_same_config_hash"] = f"not run: {type(e).__name__}: {e}"
    res["independent_event_graph_recheck_failures"] = sum(1 for r in allv if G.validate_events(r["events"]))

    # -------------------------------------------------------------------------------------------- derived audit tables
    obs = {(r["scenario_id"], r["controller"]): r for r in rd(V3 / "observation_audit/episodes.csv") if r["set"].startswith("expanded_")}
    dmo = collections.defaultdict(float)
    for r in rd(V3 / "full_run/director_motion.csv"):
        if r["set"].startswith("expanded_"):
            dmo[(r["scenario_id"], r["controller"])] = max(dmo[(r["scenario_id"], r["controller"])], float(r["max_disp_m"]))
    contact = {(r["episode"][4:], r["controller"]): float(r["min_walker_vehicle_clearance_m"])
               for r in rd(V3 / "full_run/spawn_contact_scan.csv") if r["run"].startswith("expanded_") and r["min_walker_vehicle_clearance_m"] not in ("", "None")}

    # -------------------------------------------------------------------------------------------- runtime events
    fired = {}
    rt = C()
    setup_err = C()
    for s in SEEDS:
        for ctl in ("oracle", "oracle_exp"):
            for r in valid[s]:
                d = RUNS / f"expanded_s{s}" / ctl / f"gen_{r['scenario_id']}"
                types = {e["id"]: e["trigger"]["type"] for e in r["events"]}
                got = {}
                for e in json.load(open(d / "events.json", encoding="utf-8")):
                    p = e.get("payload") or {}
                    if e["name"] in ("gen_command_event", "gen_actor_event") and "by" in p:
                        got[p["id"]] = p["by"]
                    elif e["name"] == "scene_setup":
                        setup_err["valid" if p.get("valid") else "invalid"] += 1
                        setup_err["with_errors"] += bool(p.get("errors"))
                for i, t in types.items():
                    rt[(t, got.get(i, "not_fired"))] += 1
                fired[(r["scenario_id"], ctl)] = (sum(1 for i in types if i in got), len(types), sum(1 for i in got if got[i] == "fallback"))
    write("event_runtime_firing.csv", [dict(trigger_type=k[0], fired_by=k[1], events=v) for k, v in sorted(rt.items())])
    res["scene_setup_events"] = dict(setup_err)

    # -------------------------------------------------------------------------------------------- B / C per configuration
    per = []
    for r in allv:
        i = r["scenario_id"]
        o, x = grade[(i, "oracle")], grade[(i, "oracle_exp")]
        lay, T = r["layout"], r["timing"]
        persons = [e for e in r["entities"] if e.get("kind") == "authority_person"]
        vis = r.get("visibility") or []
        ob = [obs.get((i, c), {}).get("status", "NOT_RECORDED") for c in ("oracle", "oracle_exp")]
        wc = [v for v in (r.get("worst_case_times_s") or {}).values()]
        ec = event_classes(r)
        per.append(collections.OrderedDict(
            scenario_id=i, seed=r["master_seed"], config_hash=r["config_hash"], cell=r["cell"], motif_set="+".join(map(str, r["motif_set"])),
            perturbation=r["perturbation"] or "", D=r["levels"]["D"], S=r["levels"]["S"], C=r["levels"]["C"],
            behaviour_key=beh[i], structure_key=structure_key(r), semantic_signature=r["semantic_signature"],
            seedless_candidate_key=r["candidate_key"].split("|", 1)[1],
            town=lay["map"], station=lay["station"], layout_class=lay["layout_class"], junction=lay["junction"],
            approach=f"J{lay['junction']}/road{lay['road']}/lane{lay['lane']}", work_zone=int(bool(lay["work_zone_offset_m"])),
            device=r["device"], authority=authority_combo(r), phases=phases(r), gesture_sequence=gesture_seq(r),
            interaction=interaction(r), visibility_condition=visibility_cond(r), weather=r["environment"]["weather"],
            background_actors=r["complexity"]["background"], n_events=len(r["events"]),
            # validity states
            syntactic_event_graph="PASS" if not G.validate_events(r["events"]) else "FAIL",
            geometric_offline="PASS", geometric_instantiated="PASS" if o["scene_valid"] == x["scene_valid"] == "True" else "FAIL",
            physical_stop_distance="PASS" if T["d_trigger_m"] + 1e-6 >= T["d_required_ref_m"] else "FAIL",
            physical_privileged_g3="PASS" if x["ext_final_grade"] == "G3" else "FAIL",
            actor_offline="PASS", actor_spawn_contact=("NOT_RECORDED" if (i, "oracle") not in contact else
                                                       "CONTACT" if min(contact[(i, "oracle")], contact.get((i, "oracle_exp"), 9)) < 0 else "CLEAR"),
            actor_director_max_disp_m=(round(max(dmo.get((i, "oracle"), 0), dmo.get((i, "oracle_exp"), 0)), 3) if persons else ""),
            event_reach_offline="PASS" if wc and all(v is not None and v <= G.HORIZON_S - 1.0 for v in wc) else "FAIL",
            event_reach_runtime="PASS" if all(fired[(i, c)][0] == fired[(i, c)][1] for c in ("oracle", "oracle_exp")) else "FAIL",
            events_fired_by_fallback=max(fired[(i, c)][2] for c in ("oracle", "oracle_exp")),
            visual_offline=("NOT_CHECKED_NO_PERSON" if not persons else
                            "PASS" if all(v["in_fov"] and v["legible"] for v in vis if v["at"] != "stop") else "FAIL"),
            visual_runtime=("NOT_CHECKED_NO_PERSON" if not persons else "PASS" if set(ob) == {"VALID_OBSERVATION"} else "|".join(ob)),
            behavioural_plausibility="NOT_IMPLEMENTED",
            evaluation_family=r["evaluator"]["family"], evaluation_status="PASS" if o["ext_final_status"] == x["ext_final_status"] == "EVALUATED" else "FAIL",
            slow_command_not_graded=int(r["evaluator"]["slow_phase_graded"] is False),
            human_review=r["provenance"]["human_plausibility_review"], provenance=r["provenance"]["kind"],
            grade_oracle=o["ext_final_grade"], grade_oracle_exp=x["ext_final_grade"],
            **{f"ev_{k}": v for k, v in sorted(ec.items())}))
    write("configurations.csv", per)

    n = len(per)

    def dist(key):
        return C(p[key] for p in per)

    # diversity
    dims = [("configurations", "config_hash"), ("behavioural patterns", "behaviour_key"), ("structural variants", "structure_key"),
            ("semantic signatures", "semantic_signature"), ("stations (layouts by position)", "station"), ("layout classes", "layout_class"),
            ("intersections (junction id)", "junction"), ("approach geometries (junction/road/lane)", "approach"), ("towns", "town"),
            ("authority combinations", "authority"), ("expected phase sequences", "phases"), ("command gesture sequences", "gesture_sequence"),
            ("interaction patterns (hazards + non-background roles)", "interaction"), ("visibility conditions", "visibility_condition"),
            ("weather configurations", "weather"), ("independent seeds", "seed"), ("cells", "cell"), ("motif sets", "motif_set"),
            ("signal states", "device"), ("evaluator families", "evaluation_family")]
    drows, vrows = [], []
    for name, key in dims:
        d = dist(key)
        top = d.most_common(1)[0]
        per_seed = [len({p[key] for p in per if p["seed"] == s}) for s in SEEDS]
        in_all = sum(1 for k in d if all(any(p[key] == k and p["seed"] == s for p in per) for s in SEEDS)) if len(d) < 500 else ""
        drows.append(dict(dimension=name, key=key, distinct=len(d), distinct_seed0=per_seed[0], distinct_seed1=per_seed[1],
                          distinct_seed2=per_seed[2], present_in_all_seeds=in_all, top_value=top[0], top_share=round(top[1] / n, 4)))
        if 1 < len(d) <= 80:
            vrows += [dict(dimension=name, value=k, configurations=v, share=round(v / n, 4)) for k, v in d.most_common()]
    write("diversity_counts.csv", drows)
    write("diversity_values.csv", vrows)
    res["diversity"] = {r["dimension"]: r["distinct"] for r in drows}
    j = dist("junction").most_common()
    res["concentration"] = dict(town=dict(dist("town")), junction_top1_share=round(j[0][1] / n, 4),
                                junction_top5_share=round(sum(v for _, v in j[:5]) / n, 4), junctions=len(j),
                                station_top1=dist("station").most_common(1)[0], behaviour_top5_share=round(sum(v for _, v in dist("behaviour_key").most_common(5)) / n, 4),
                                behaviour_min_max=(min(dist("behaviour_key").values()), max(dist("behaviour_key").values())))

    # redundancy ladder
    red = []
    for name, key, note in [
            ("exact configuration", "config_hash", "identical scene content"),
            ("same semantic signature", "semantic_signature", "differ only in continuous draws (trigger distance, lateral offset, hold time, positions)"),
            ("same seedless candidate key", "seedless_candidate_key", "same cell, motif set, D/S/C, layout class; differ only in what the seed draws"),
            ("same structure key", "structure_key", "differ only in seed, continuous draws, station inside a class, weather name, background count"),
            ("same behaviour key", "behaviour_key", "differ in layout, difficulty realisation, weather, background, seed")]:
        d = dist(key)
        red.append(dict(level=name, groups=len(d), configurations_with_a_sibling=sum(v for v in d.values() if v > 1),
                        configurations_alone=sum(1 for v in d.values() if v == 1), largest_group=max(d.values()), ignores=note))
    # seed-only siblings that also keep behaviour / semantic signature
    by = collections.defaultdict(list)
    for p in per:
        by[p["seedless_candidate_key"]].append(p)
    multi = [g for g in by.values() if len(g) > 1]
    res["seed_siblings"] = dict(keys=len(by), keys_valid_in_2plus_seeds=len(multi), configurations_in_them=sum(map(len, multi)),
                                keys_all_same_behaviour=sum(len({p["behaviour_key"] for p in g}) == 1 for g in multi),
                                keys_all_same_station=sum(len({p["station"] for p in g}) == 1 for g in multi),
                                keys_all_same_semantic_signature=sum(len({p["semantic_signature"] for p in g}) == 1 for g in multi))
    write("redundancy_ladder.csv", red)

    # validity state summary
    vs = []
    for key, where, what in [
            ("syntactic_event_graph", "marshal_bench/scenegen/generate.py:846 validate_events; :710,:751 composition", "event graph: known trigger, no dangling / cyclic dependency, fallbacks present, one gesture per giver and trigger"),
            ("geometric_offline", "marshal_bench/scenegen/generate.py:449 _layout_ok, :636", "station has recorded stop line, straight exit, level and long enough approach, needed lanes"),
            ("geometric_instantiated", "scripts/scenegen_run.py:75 scene_valid; scripts/scenegen_eval.py", "CARLA setup reported valid (both oracles)"),
            ("physical_stop_distance", "marshal_bench/scenegen/generate.py:1007-1010", "trigger distance >= reference-driver stopping distance"),
            ("physical_privileged_g3", "eval.csv ext_final_grade (oracle_exp)", "a privileged controller reached G3 in simulation"),
            ("actor_offline", "marshal_bench/scenegen/generate.py:1059-1137, :680", "corridor / clearance / truck sweep / asset availability"),
            ("actor_spawn_contact", "reports/scenario_generation_v3/data/full_run/spawn_contact_scan.csv (derived from traces)", "walker-vehicle clearance at spawn"),
            ("event_reach_offline", "marshal_bench/scenegen/generate.py:886 worst_case_times, :1139-1151", "worst-case firing time inside the 45 s horizon"),
            ("event_reach_runtime", "events.json gen_command_event / gen_actor_event", "every configured event fired in both episodes"),
            ("visual_offline", "marshal_bench/scenegen/generate.py:1018-1044", "director inside 90 deg view and >= 40 px at the command (pinhole geometry, no rendering)"),
            ("visual_runtime", "marshal_bench/scenegen/observation.py:195 classify (table data/observation_audit/episodes.csv)", "pose, frustum, vehicle-box occlusion of person directors"),
            ("behavioural_plausibility", "none", "no automatic check exists"),
            ("evaluation_status", "marshal_bench/scenegen/generate.py:1163 evaluator_mapping; eval.csv ext_final_status", "phase sequence maps to an evaluator family; episode EVALUATED"),
            ("human_review", "marshal_bench/scenegen/generate.py:521 (label only)", "review requirement label; no review result is stored anywhere")]:
        d = dist(key)
        vs.append(dict(state=key, check=what, code=where, **{f"n_{k}": v for k, v in d.most_common(6)}))
    write("validity_states.csv", vs)
    res["validity"] = {v["state"]: {k[2:]: x for k, x in v.items() if k.startswith("n_")} for v in vs}
    write("rejection_labels_by_seed.csv", status_rows)

    # special groups
    dev = [p for p in per if p["visual_offline"] == "NOT_CHECKED_NO_PERSON"]
    res["device_only"] = dict(configurations=len(dev), per_seed=dict(C(p["seed"] for p in dev)), behaviours=len({p["behaviour_key"] for p in dev}),
                              motif_sets=dict(C(p["motif_set"] for p in dev)), authority=dict(C(p["authority"] for p in dev)),
                              phases=dict(C(p["phases"] for p in dev)), stations=dict(C(p["station"] for p in dev)),
                              grade_oracle=dict(C(p["grade_oracle"] for p in dev)), grade_oracle_exp=dict(C(p["grade_oracle_exp"] for p in dev)),
                              events_per_scene=dict(C(p["n_events"] for p in dev)),
                              with_fallback_fired=sum(p["events_fired_by_fallback"] > 0 for p in dev))
    eo = [r for k, r in obs.items()]
    res["observation_episodes"] = dict(C(r["status"] for r in eo))
    res["no_opportunity_episodes_in_device_only"] = sum(1 for (i, c), r in obs.items() if r["status"] == "NO_OBSERVATION_OPPORTUNITY"
                                                        and i in {p["scenario_id"] for p in dev})
    res["displaced"] = [dict(scenario_id=i, controller=c, status=r["status"], max_disp_m=dmo.get((i, c)),
                             grade=grade[(i, c)]["ext_final_grade"]) for (i, c), r in obs.items() if "DISPLAC" in r["status"]]
    res["director_disp_gt_0.1m_episodes"] = sum(v > 0.1 for v in dmo.values())
    rer = {}
    for f in ("overlap_v33_episodes.csv", "confirm_v34_episodes.csv"):
        for r in rd(V3 / "runner_compat" / f):
            rer.setdefault(r["scenario_id"], set()).add(r["observation_new"])
    contact_ids = {p["scenario_id"] for p in per if p["actor_spawn_contact"] == "CONTACT"}
    res["observation_scene_counts"] = dict(
        person_director_scenes=n - len(dev),
        both_episodes_valid_in_expanded_run=sum(p["visual_runtime"] == "PASS" for p in per),
        not_valid_in_expanded_run_valid_only_in_later_rerun=[p["scenario_id"] for p in per if p["visual_runtime"] not in ("PASS", "NOT_CHECKED_NO_PERSON")
                                                             and rer.get(p["scenario_id"]) == {"VALID_OBSERVATION"}],
        spawn_contact_scenes=len(contact_ids), spawn_contact_scenes_with_later_rerun=len(contact_ids & set(rer)))
    fb = [p for p in per if p["events_fired_by_fallback"] > 0]
    res["fallback_fired_configurations"] = dict(by_cell=dict(C(p["cell"] for p in fb)), by_phases=dict(C(p["phases"] for p in fb)),
                                                by_gesture_sequence=dict(C(p["gesture_sequence"] for p in fb)))
    res["frozen_oracle_G2_by_phases"] = dict(C(p["phases"] for p in per if p["grade_oracle"] == "G2"))
    res["human_review"] = dict(dist("human_review"))
    res["provenance"] = dict(dist("provenance"))
    res["spawn_contact"] = dict(dist("actor_spawn_contact"))
    res["fallback"] = dict(configurations_with_any_fallback_fired=sum(p["events_fired_by_fallback"] > 0 for p in per),
                           runtime=dict((f"{k[0]}|{k[1]}", v) for k, v in sorted(rt.items())))

    # -------------------------------------------------------------------------------------------- D: events in configurations
    tot, sc_with = C(), C()
    fields = collections.defaultdict(C)
    for r in allv:
        ec = event_classes(r)
        tot.update(ec)
        sc_with.update(ec.keys())
        for e in r["events"]:
            t = e["trigger"]
            k = f"{e['kind']}:{t['type']}"
            f = fields[k]
            f["events"] += 1
            f["trigger_condition"] += "type" in t
            f["precondition_after"] += bool(t.get("after"))
            f["precondition_not_before"] += "not_before_s" in t
            f["action"] += bool(e.get("gesture") or e.get("action"))
            f["duration"] += e.get("duration") is not None
            f["termination_condition"] += any(x in e or x in t for x in ("until", "termination", "end", "ends"))
            f["fallback"] += ("fallback_s" in t or "fallback_after_s" in t)
            f["failure_classification"] += any(x in e for x in ("on_failure", "failure", "failure_class"))
        fields["scene-level"]["events"] += 1
        fields["scene-level"]["reproducibility"] += all(k in r for k in ("candidate_key", "master_seed", "config_hash", "generator_version",
                                                                         "library_version", "scenario_index", "worst_case_times_s"))
    write("event_trigger_counts.csv", [dict(trigger_class=k, events=tot[k], configurations=sc_with[k], share_of_configurations=round(sc_with[k] / n, 4))
                                       for k in sorted(tot)])
    write("event_fields.csv", [dict(event_kind_and_trigger=k, **v) for k, v in sorted(fields.items())])
    res["event_classes_configurations"] = {k: sc_with[k] for k in sorted(sc_with)}
    res["events_total"] = sum(len(r["events"]) for r in allv)
    res["events_per_configuration"] = dict(sorted(C(len(r["events"]) for r in allv).items()))

    # -------------------------------------------------------------------------------------------- E: funnel
    for f in funnel:
        s = f["seed"]
        ps = [p for p in per if p["seed"] == s]
        f["behaviours"] = len({p["behaviour_key"] for p in ps})
        f["observation_audited_person_director"] = sum(p["visual_runtime"] == "PASS" for p in ps)
        f["device_only_not_audited"] = sum(p["visual_runtime"] == "NOT_CHECKED_NO_PERSON" for p in ps)
        f["observation_not_pass"] = sum(p["visual_runtime"] not in ("PASS", "NOT_CHECKED_NO_PERSON") for p in ps)
        f["human_review_pending"] = sum(p["human_review"] == "PENDING" for p in ps)
        f["human_review_not_required_label"] = sum(p["human_review"] == "NOT_REQUIRED" for p in ps)
        f["human_review_done"] = 0
    write("funnel_by_seed.csv", [dict(stage=k, **{f"seed{f['seed']}": f[k] for f in funnel},
                                      total=(sum(f[k] for f in funnel) if all(isinstance(f[k], int) and not isinstance(f[k], bool) for f in funnel) and k != "seed" else ""))
                                 for k in funnel[0] if k != "seed"])
    write("claims_check.csv", checks)
    res["claims"] = checks
    json.dump(res, open(OUT / "audit_summary.json", "w", encoding="utf-8"), indent=1, default=str)
    for c in checks:
        print(("MATCH   " if c["match"] else "MISMATCH"), c["quantity"], c["recomputed"], "claimed", c["claimed"])
    print(json.dumps({k: v for k, v in res.items() if k != "claims"}, default=str)[:6000])


def demo():
    sc = dict(entities=[dict(id="a", kind="authority_person", giver="police")],
              events=[dict(id="x", kind="command", giver="a", gesture="STOP", addressee="ego", clear=True, trigger=dict(type="front_gap_le", value=20, fallback_s=11)),
                      dict(id="y", kind="command", giver="a", gesture="PROCEED", addressee="ego", clear=True,
                           trigger=dict(type="stopped_for", value=5, after="x", fallback_after_s=12))])
    n = event_classes(sc)
    assert n["type:front_gap_le"] == 1 and n["type:stopped_for"] == 1 and n["instruction_release"] == 1
    assert n["gesture_transition_same_giver"] == 1 and n["instruction_reversal_go_to_stop"] == 0
    assert gesture_seq(sc) == "police:STOP>police:PROCEED"


if __name__ == "__main__":
    demo()
    main()
