"""Generation-to-benchmark stage counts with the excluded scenes and their reasons.

    python scripts/scenegen_stage_counts.py <out_dir> <report_data_dir> <manifest> [<manifest> ...]

Stages (scenes unless stated):
  generated candidates -> offline-valid -> instantiated (scene setup valid, both oracles) -> executed and graded (both)
  -> physically feasible (some privileged oracle reaches G3) -> sensor-observable (observation VALID for both episodes,
  person directors; device-only scenes are listed as camera-unverified) -> automatically validated -> the human
  plausibility review gate, reported two ways: the proposal gate (several motifs = composed, needs review) and the
  stricter generator gate (several motifs or a perturbed single motif stays PENDING until a person records a decision).
Contact scenes (a background pedestrian spawned inside a parked car) count as ready only with a runner-v3.3 rerun of
both oracles with valid observation and an oracle G3; a grade change on rerun is noted with the scene. Oracle G3 counts are reported beside the stages, not as a stage.
"""
from __future__ import annotations

import collections
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenegen_diversity import behaviour_sig  # noqa: E402


def rd(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def main():
    out, D, mans = sys.argv[1], sys.argv[2], sys.argv[3:]
    os.makedirs(out, exist_ok=True)
    lines, cand_ids, valid, hashes = 0, set(), {}, set()
    for m in mans:
        for line in open(m, encoding="utf-8"):
            sc = json.loads(line)
            lines += 1
            cand_ids.add(sc["scenario_id"])
            hashes.add(sc.get("config_hash"))
            if sc["status"] == "VALID":
                valid[sc["scenario_id"]] = sc
    grades = {r["scenario_id"]: r for r in rd(os.path.join(D, "full_run/tables/scene_grades.csv"))}
    obs, persons = collections.defaultdict(dict), {}
    for r in rd(os.path.join(D, "observation_audit/episodes.csv")):
        obs[r["scenario_id"]][r["controller"]] = r["status"]
        persons[r["scenario_id"]] = max(persons.get(r["scenario_id"], 0), int(r["persons"]))
    GR = {"G0", "G1", "G2", "G3"}
    contact = {r["episode"][4:] for r in rd(os.path.join(D, "full_run/spawn_contact_scan.csv"))
               if r["min_walker_vehicle_clearance_m"] and float(r["min_walker_vehicle_clearance_m"]) < 0}
    rerun = collections.defaultdict(dict)
    p = os.path.join(D, "runner_compat/overlap_v33_episodes.csv")
    for r in (rd(p) if os.path.exists(p) else []):
        rerun[r["scenario_id"]][r["controller"]] = r
    excl, ready, cam_ready = [], [], []
    st = collections.Counter()
    for sid, sc in valid.items():
        g = grades.get(sid)
        if g is None:
            excl.append((sid, "executed", "not executed")); continue
        if any(g[c] in ("INVALID", "", None) for c in ("oracle", "oracle_exp")):
            excl.append((sid, "instantiated", f"scene setup not valid: {g['oracle']}/{g['oracle_exp']}")); continue
        st["instantiated"] += 1
        if not all(g[c] in GR for c in ("oracle", "oracle_exp")):
            excl.append((sid, "executed", f"not graded: {g['oracle']}/{g['oracle_exp']}")); continue
        st["executed"] += 1
        if "G3" not in (g["oracle"], g["oracle_exp"]):
            excl.append((sid, "physically_feasible", "no privileged oracle reached G3")); continue
        st["feasible"] += 1
        o = obs.get(sid, {})
        evidence = "runner v3.0"
        if sid in contact:
            rr = rerun.get(sid, {})
            want = "NO_OBSERVATION_OPPORTUNITY" if persons.get(sid, 1) == 0 else "VALID_OBSERVATION"
            ok = len(rr) == 2 and all(x["observation_new"] == want for x in rr.values())
            if not ok:
                excl.append((sid, "sensor_observable", "spawn contact; runner-v3.3 rerun missing or not valid")); continue
            if "G3" not in (rr["oracle"]["grade_new"], rr["oracle_exp"]["grade_new"]):
                excl.append((sid, "physically_feasible", "spawn contact; no oracle G3 in the runner-v3.3 rerun")); continue
            evidence = "runner v3.3 rerun (decoration clearance)" + "".join(
                f"; {c} {x['grade_v30']}->{x['grade_new']} (band edge, document 17)" for c, x in sorted(rr.items())
                if x["same_grade"] != "True")
        else:
            want = "NO_OBSERVATION_OPPORTUNITY" if persons.get(sid, 1) == 0 else "VALID_OBSERVATION"
            bad = {c: s for c, s in o.items() if s != want}
            if bad or len(o) < 2:
                excl.append((sid, "sensor_observable", "observation " + ";".join(f"{c} {s}" for c, s in bad.items()) if bad
                             else "observation record missing")); continue
        if persons.get(sid, 1) == 0:
            st["device_only"] += 1
            ready.append((sid, evidence, "device only: camera visibility of the device not verified"))
            continue
        st["sensor_observable"] += 1
        ready.append((sid, evidence, ""))
        cam_ready.append(sid)
    beh_ready = {behaviour_sig(valid[s]) for s, _, _ in ready}
    beh_cam = {behaviour_sig(valid[s]) for s in cam_ready}
    # generator gate: provenance.human_plausibility_review is PENDING for composed or perturbed scenes
    review = {s: (valid[s].get("provenance") or {}).get("human_plausibility_review") for s, _, _ in ready}
    # literal proposal gate: one motif = grounded, several motifs = composed and needs review.
    # The generator is stricter and also marks perturbed single-motif scenes PENDING.
    multi = {s for s, _, _ in ready if len(valid[s]["motif_set"]) > 1}
    lit = [s for s, _, _ in ready if s not in multi]
    lit_obs = [s for s in cam_ready if s not in multi]
    gate = [s for s, _, _ in ready if review[s] == "NOT_REQUIRED"]
    gate_obs = [s for s in cam_ready if review[s] == "NOT_REQUIRED"]
    nb = lambda ids: f"{len({behaviour_sig(valid[s]) for s in ids})} behaviours"
    rows = [("generated candidates", len(cand_ids), f"{lines} manifest rows; {len(hashes)} distinct config hashes"), ("offline-valid", len(valid), ""),
            ("instantiated in CARLA (setup valid, both oracles)", st["instantiated"], ""),
            ("executed and graded (both oracles)", st["executed"], f"{2 * st['executed']} episodes"),
            ("physically feasible (a privileged oracle reached G3)", st["feasible"], ""),
            ("sensor-observable, person director (geometric audit, both episodes VALID_OBSERVATION)", st["sensor_observable"], ""),
            ("device-only, camera visibility not verified", st["device_only"], ""),
            ("automatically validated (state-based evaluation)", len(ready), f"{len(beh_ready)} behaviours"),
            ("observation-audited (pose, frustum, vehicle-box occlusion)", len(cam_ready), f"{len(beh_cam)} behaviours"),
            ("proposal gate (motif count): review pending, several motifs (composed)", len(multi), nb(multi)),
            ("proposal gate (motif count): benchmark-ready, one motif (grounded)", len(lit), nb(lit)),
            ("proposal gate (motif count): benchmark-ready and observation-audited", len(lit_obs), nb(lit_obs)),
            ("generator gate (composition or perturbation): review pending", sum(v == "PENDING" for v in review.values()), ""),
            ("generator gate (composition or perturbation): benchmark-ready, unperturbed single motif", len(gate), nb(gate)),
            ("generator gate: benchmark-ready and observation-audited", len(gate_obs), nb(gate_obs)),
            ("behaviourally distinct among offline-valid", len({behaviour_sig(s) for s in valid.values()}), "behaviour types"),
            ("reference oracle G3 (not a stage)", sum(g["oracle"] == "G3" for g in grades.values()), ""),
            ("experimental oracle G3 (not a stage)", sum(g["oracle_exp"] == "G3" for g in grades.values()), "")]
    with open(os.path.join(out, "stage_counts.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["stage", "count", "note"]); w.writerows(rows)
    with open(os.path.join(out, "excluded_scenes.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["scenario_id", "failed_stage", "reason"]); w.writerows(sorted(excl))
    def dump(name, rows_, head):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh); w.writerow(head); w.writerows(sorted(rows_))
    dump("automatically_validated_scenes.csv", ready, ["scenario_id", "evidence", "note"])
    cam = set(cam_ready)
    dump("benchmark_ready_scenes.csv",
         [(s, "yes" if s not in multi else "no", "yes" if review[s] == "NOT_REQUIRED" else "no",
           "yes" if s in cam else "no", len(valid[s]["motif_set"]), "yes" if valid[s].get("perturbation") else "no")
          for s, _, _ in ready if s not in multi or review[s] == "NOT_REQUIRED"],
         ["scenario_id", "ready_proposal_gate", "ready_generator_gate", "observation_audited", "n_motifs", "perturbed"])
    dump("review_pending_scenes.csv",
         [(s, "several motifs" if s in multi else "perturbed single motif", "yes" if s in multi else "no")
          for s, _, _ in ready if review[s] == "PENDING"],
         ["scenario_id", "pending_reason", "pending_under_proposal_gate"])
    for r in rows:
        print(f"{r[1]:>7}  {r[0]}  {r[2]}")
    print("excluded", len(excl), collections.Counter(e[1] for e in excl))


if __name__ == "__main__":
    main()
