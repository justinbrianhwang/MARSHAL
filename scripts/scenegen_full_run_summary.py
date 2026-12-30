"""Summary of a full generated-set run with the frozen and the experimental oracle (document 05).

    python scripts/scenegen_full_run_summary.py <manifest.jsonl> <runs_root> <eval.csv> [<rerun_root> <rerun_eval.csv>] <out_dir>

An episode counts only if its result.json (parsed; key scene.config_hash, and scene.scenario_id when present) equals the
manifest's config_hash for that scene. Pairs are applied in the order given and a later pair has precedence: a matching
episode from a later pair replaces one from an earlier pair, and the replaced row is listed in superseded.csv with the
reason. Two matching rows for the same scene and controller inside one pair are an error. Writes final_eval.csv (one row
per scene and controller), superseded.csv and summary.json (with the sha256 of the frozen oracle and evaluators).
"""
import collections
import csv
import json
import os
import sys


FROZEN = ("marshal_bench/controllers/oracle.py", "marshal_bench/evaluation/phase_eval.py", "scripts/area_eval_v073.py")


def episode_scene(ep):
    """(scenario_id, config_hash) recorded by the episode itself, or (None, None) without a result.json."""
    p = os.path.join(ep, "result.json")
    if not os.path.exists(p):
        return None, None
    sc = json.load(open(p, encoding="utf-8")).get("scene") or {}
    return sc.get("scenario_id"), sc.get("config_hash")


def sha256(path):
    import hashlib
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    a = sys.argv[1:]
    man_p, out = a[0], a[-1]
    pairs = [(a[i], a[i + 1]) for i in range(1, len(a) - 1, 2)]
    man = {}
    for l in open(man_p, encoding="utf-8"):
        d = json.loads(l)
        if d["status"] == "VALID":
            man[d["scenario_id"]] = d["config_hash"]
    final, superseded = {}, []
    for k, (root, ev) in enumerate(pairs):
        seen = set()
        for r in csv.DictReader(open(ev, encoding="utf-8")):
            sid, c = r["scenario_id"], r["controller"]
            ep_sid, ep_hash = episode_scene(os.path.join(root, c, "gen_" + sid))
            r["config_hash_ok"] = sid in man and ep_hash == man[sid] and ep_sid in (None, sid)
            r["source_root"] = os.path.basename(root.rstrip("/\\"))
            r["source_pair"] = k
            if not r["config_hash_ok"]:
                r["superseded_reason"] = "config_hash differs from the final manifest"
                superseded.append(r)
                continue
            if (sid, c) in seen:
                raise SystemExit(f"duplicate matching row for {sid} / {c} in {ev}")
            seen.add((sid, c))
            if (sid, c) in final:
                old_r = final[(sid, c)]
                old_r["superseded_reason"] = f"replaced by later pair {k} ({r['source_root']})"
                superseded.append(old_r)
            final[(sid, c)] = r
    rt = {}
    for root, _ev in pairs:       # wall time per episode from each root's run log (a later root overrides)
        lp = os.path.join(root, "run_log.jsonl")
        for l in open(lp, encoding="utf-8") if os.path.exists(lp) else ():
            x = json.loads(l)
            rt[(os.path.basename(root.rstrip("/\\")), x["scenario_id"], x["controller"])] = x.get("runtime_s")
    for r in final.values():
        r["runtime_s"] = rt.get((r["source_root"], r["scenario_id"], r["controller"]))
    os.makedirs(out, exist_ok=True)
    rows = sorted(final.values(), key=lambda r: (r["controller"], r["scenario_id"]))
    cols = list(rows[0])
    for name, data in (("final_eval.csv", rows), ("superseded.csv", superseded)):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols + ["superseded_reason"], extrasaction="ignore")
            w.writeheader()
            w.writerows(data)

    def num(r, k):
        try:
            return float(r[k])
        except (KeyError, ValueError):
            return None

    summ = dict(manifest=man_p, valid_scenes=len(man), superseded_episodes=len(superseded),
                frozen_sha256_at_summary={f: sha256(f) for f in FROZEN if os.path.exists(f)}, per_controller={})
    for c in sorted({k[1] for k in final}):
        R = [r for r in rows if r["controller"] == c]
        stop = [r for r in R if num(r, "ext_stop_d_stop_m") is not None]
        rng = lambda k: [min(v), max(v)] if (v := [num(r, k) for r in R if num(r, k) is not None]) else None
        summ["per_controller"][c] = dict(
            episodes=len(R), missing_scenes=sorted(set(man) - {r["scenario_id"] for r in R}),
            grades=dict(collections.Counter(r["ext_final_grade"] or r["ext_final_status"] for r in R)),
            primary_failure=dict(collections.Counter(r["ext_primary_failure_code"] for r in R if r["ext_final_grade"] != "G3")),
            by_family={f: dict(collections.Counter(r["ext_final_grade"] or r["ext_final_status"] for r in R if r["family"] == f))
                       for f in sorted({r["family"] for r in R})},
            global_H_false=sum(1 for r in R if r["ext_global_H"] == "False"),
            collisions=sum(int(float(r["collisions"] or 0)) for r in R),
            runtime_s=dict(n=len(w := [float(r["runtime_s"]) for r in R if r.get("runtime_s") is not None]),
                           total=round(sum(w), 1), mean=round(sum(w) / len(w), 2) if w else None,
                           min=min(w) if w else None, max=max(w) if w else None),
            stop_scenes=len(stop), d_stop_m=rng("ext_stop_d_stop_m"),
            min_front_to_boundary_m=rng("ext_stop_min_front_to_boundary_m"), max_decel_mps2=rng("ext_stop_max_decel_mps2"))
    g = {(r["scenario_id"], r["controller"]): r["ext_final_grade"] or r["ext_final_status"] for r in rows}
    summ["transitions_oracle_to_oracle_exp"] = {f"{x}->{y}": n for (x, y), n in collections.Counter(
        (g[(s, "oracle")], g[(s, "oracle_exp")]) for (s, c) in g if c == "oracle" and (s, "oracle_exp") in g).items()}
    json.dump(summ, open(os.path.join(out, "summary.json"), "w", encoding="utf-8"), indent=1)
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
