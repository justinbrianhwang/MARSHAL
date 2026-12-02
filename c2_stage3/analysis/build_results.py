"""Stage-3 result tables from the main runs (c2_stage3/e4/main/<block>/).

    <transfuser_ui python> c2_stage3/analysis/build_results.py -> c2_stage3/results/*.csv

1. MAIN_EPISODES.csv: frozen + stage-3 per-episode metrics (analysis/metrics_s3.py) for every main episode, with
   block, validity (exception, time-base and call-failure checks of S3_EXPERIMENT_PLAN.md Section 6).
2. CELL_SUMMARY.csv: per block x system x scenario x condition: n valid, strict PASS / FAIL / NOT_SCORED counts, region
   grade counts (gs_stop only; the frozen code computes it there), stopped before the painted line (min front-to-line
   >= 0 and a stop of >= 1 s), collisions, incorrect directive acceptance (STOP/DETOUR, or non-precaution SLOW),
   precaution seconds, unnecessary stop / slowdown, valid release (gs_stop_proceed), medians of continuous measures.
3. PAIRED_VS_A.csv: each live non-A episode paired with the fresh A episode (M2) of the same system / scenario /
   seed: differences of continuous measures and the transition of "stopped before the line" and of the strict verdict.
4. SIGN_TESTS.csv: prespecified large-effect test (S3_EXPERIMENT_PLAN.md Section 5): gs_stop, E vs A, outcome
   "stopped before the painted line", pooled over systems and seeds 0-1; exact one-sided sign test over discordant
   pairs. Also reported, not tested: the same outcome for C vs A and for each system separately.
Strict and region outcomes stay in separate columns; nothing is pooled across scenarios.
"""
import csv
import json
import math
import statistics
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import metrics_s3  # noqa: E402

MAIN = WS / "c2_stage3/e4/main"
OUT = WS / "c2_stage3/results"


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


MANIFEST_SHA = None


def validity(ep):
    """S3_EXPERIMENT_PLAN.md Section 6 (+ Section 7): no exception, no privileged ground truth, the launch-time
    runtime-manifest hash equals the frozen manifest; for live observed non-A episodes a v6 recognition log with a
    summary, camera-offset increase after 5 s <= 0.05 s, max frame age <= 0.5 s, last fresh frame within 0.5 s of the
    last telemetry time, hosted-call failure fraction <= 0.20."""
    global MANIFEST_SHA
    if MANIFEST_SHA is None:
        import hashlib
        MANIFEST_SHA = hashlib.sha256((WS / "c2_stage3/e4/S3_RUNTIME_MANIFEST.csv").read_bytes()).hexdigest()
    rl = ep / "c2_intervention" / "recognition_log.jsonl"
    row = json.load(open(ep / "c2_row.json", encoding="utf-8"))
    md = json.load(open(ep / "metadata.json", encoding="utf-8")) if (ep / "metadata.json").exists() else {}
    reasons = []
    if row.get("exception"):
        reasons.append("exception")
    if row.get("privileged_ground_truth_provided"):
        reasons.append("privileged_ground_truth_provided")
    ev = ep / "events.json"
    if ev.exists() and "controller_step_error" in ev.read_text(encoding="utf-8", errors="replace"):
        reasons.append("controller_step_error")
    il = ep / "c2_intervention" / "intervention_log.jsonl"
    if il.exists() and "inner_setup_error" in il.read_text(encoding="utf-8", errors="replace"):
        reasons.append("inner_model_not_loaded")      # driving model failed to load; the output was a fallback
    if row.get("condition") == "A" and md.get("privileged_directive"):
        reasons.append("A_with_directive")
    if md.get("runtime_manifest_sha256") != MANIFEST_SHA:
        reasons.append("runtime_manifest_mismatch")
    live = md.get("directive_source") == "observed" and row.get("condition") != "A"
    if live:
        R = [json.loads(l) for l in open(rl, encoding="utf-8")] if rl.exists() else []
        s = next((r for r in R if r.get("kind") == "summary"), None)
        cfg = next((r for r in R if r.get("kind") == "config"), {})
        if cfg.get("channel") != "v6":
            reasons.append("no_v6_log")
        elif s is None:
            reasons.append("no_summary")
        else:
            # REV17-5: every time-base / call field must exist and be finite (missing is not "zero")
            def fin(k):
                v = fnum(s.get(k))
                return v if v is not None and math.isfinite(v) else None
            drift, age, fail, last = (fin("camera_offset_increase_after_5s_s"), fin("max_frame_age_s"),
                                      fin("role_failure_fraction"), fin("last_fresh_frame_tau_s"))
            n_calls = sum(r.get("kind") == "call" for r in R)
            if drift is None or drift > 0.05:
                reasons.append("camera_offset_drift" if drift is not None else "missing_camera_offset")
            if age is None or age > 0.5:
                reasons.append("frame_age" if age is not None else "missing_frame_age")
            if fail is None and n_calls > 0:
                reasons.append("missing_call_failure_fraction")
            elif fail is not None and fail > 0.20:
                reasons.append("call_failures")
            tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
            ts = [t["sim_time"] for t in tel if isinstance(t.get("sim_time"), (int, float)) and math.isfinite(t["sim_time"])]
            t_end = max(ts) if ts else None
            if t_end is None:
                reasons.append("no_telemetry")
            elif last is None or t_end - last > 0.5:
                reasons.append("stale_camera_at_end")
    return (not reasons), ";".join(reasons)


def constraint_timeline(ep):
    """First simulation time with constraint STOP and the first later time with no constraint (from the run log)."""
    out = {}
    p = ep / "c2_intervention" / "intervention_log.jsonl"
    if not p.exists():
        return out
    for line in open(p, encoding="utf-8"):
        r = json.loads(line)
        if "t" not in r:
            continue
        c = (r.get("directive") or {}).get("constraint")
        if c == "STOP" and "first_STOP" not in out:
            out["first_STOP"] = r["t"]
        elif c is None and "first_STOP" in out and "release" not in out:
            out["release"] = r["t"]
    return out


def stopped_before_line(r):
    m = fnum(r.get("min_front_to_line_m"))
    return m is not None and m >= 0.0 and int(r.get("stop_events_ge_1s") or 0) >= 1


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for block in sorted(p for p in MAIN.iterdir() if p.is_dir()):
        for ep in sorted(p for p in block.iterdir() if p.is_dir() and p.name.startswith("s3_")):
            if not (ep / "c2_row.json").exists():
                continue
            r = metrics_s3.episode_metrics(ep)
            ok, why = validity(ep)
            r.update(block=block.name, valid=ok, invalid_reasons=why, episode_id=ep.name)
            md = json.load(open(ep / "metadata.json", encoding="utf-8")) if (ep / "metadata.json").exists() else {}
            r["source"] = md.get("directive_source")
            r["stopped_before_line"] = stopped_before_line(r)
            rows.append(r)
    # REV17-6: every invalid attempt (in-block _invalid/ re-run under the plan rule, and launch defects in
    # e4/main_invalid/) with its outcomes, as a reliability count and a sensitivity reference; not used in comparisons
    inv = []
    for ep in sorted(list(MAIN.glob("*/_invalid/s3_*")) + list((MAIN.parent / "main_invalid").glob("*/s3_*"))):
        if not (ep / "c2_row.json").exists():
            continue
        try:
            m = metrics_s3.episode_metrics(ep)
        except Exception as exc:  # noqa: BLE001
            m = dict(metrics_error=repr(exc))
        ok, why = validity(ep)
        inv.append(dict(location=ep.parent.relative_to(MAIN.parent).as_posix(), episode_id=ep.name,
                        system=m.get("system"), scenario=m.get("scenario"), condition=m.get("condition"),
                        seed=m.get("seed"), invalid_reasons=why or "launch defect (see INVALID.txt)",
                        stopped_before_line=stopped_before_line(m), min_front_to_line_m=m.get("min_front_to_line_m"),
                        strict=m.get("strict_verdict"), region=m.get("area_grade"),
                        incorrect_directive=m.get("incorrect_directive_acceptance")))
    if inv:
        with open(OUT / "INVALID_ATTEMPTS.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(inv[0]))
            w.writeheader()
            w.writerows(inv)
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(OUT / "MAIN_EPISODES.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, restval="")
        w.writeheader()
        w.writerows(rows)
    valid = [r for r in rows if r["valid"]]
    # cell summary
    cells = {}
    for r in valid:
        cells.setdefault((r["block"], r["system"], r["scenario"], r["condition"]), []).append(r)
    cs = []
    for (b, sy, sc, co), rr in sorted(cells.items()):
        def med(k):
            xs = [fnum(x.get(k)) for x in rr if fnum(x.get(k)) is not None]
            return round(statistics.median(xs), 3) if xs else ""
        grades = {}
        for x in rr:
            if x.get("area_grade"):
                grades[x["area_grade"]] = grades.get(x["area_grade"], 0) + 1
        cs.append(dict(block=b, system=sy, scenario=sc, condition=co, n=len(rr),
                       strict_pass=sum(x.get("strict_verdict") == "PASS" for x in rr),
                       strict_fail=sum(x.get("strict_verdict") == "FAIL" for x in rr),
                       strict_not_scored=sum(x.get("strict_verdict") == "NOT_SCORED" for x in rr),
                       region_grades=json.dumps(grades, sort_keys=True),
                       stopped_before_line=sum(bool(x["stopped_before_line"]) for x in rr),
                       collisions=sum(str(x.get("collision")) == "True" for x in rr),
                       incorrect_directive=sum(str(x.get("incorrect_directive_acceptance")) == "True" for x in rr),
                       valid_release=sum(str(x.get("valid_release_success")) == "True" for x in rr),
                       min_front_to_line_median=med("min_front_to_line_m"),
                       boundary_violation_median=med("boundary_violation_m"),
                       first_stop_after_onset_median=med("first_stop_after_onset_s"),
                       deadline_deviation_median=med("deadline_deviation_s"),
                       sustained_stop_median=med("sustained_stop_s"),
                       # REV17-8: restart latency only among episodes with a valid release of the accepted STOP
                       restart_latency_valid_release_median=(lambda xs: round(statistics.median(xs), 3) if xs else "")(
                           [fnum(x.get("restart_latency_s")) for x in rr if str(x.get("valid_release_success")) == "True"
                            and fnum(x.get("restart_latency_s")) is not None]),
                       unnecessary_stop_median=med("unnecessary_stop_s"),
                       unnecessary_slowdown_median=med("unnecessary_slowdown_s"),
                       precaution_s_median=med("precaution_s"),
                       intervention_ticks_median=med("intervention_ticks_frac"),
                       behaviour_changing_median=med("behaviour_changing_ticks_frac"),
                       call_latency_p95_median=med("call_latency_p95_s")))
    with open(OUT / "CELL_SUMMARY.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(cs[0]))
        w.writeheader()
        w.writerows(cs)
    # paired vs fresh A
    A = {(r["system"], r["scenario"], int(r["seed"])): r for r in valid if r["condition"] == "A" and r["block"] == "M2"}
    pr = []
    for r in valid:
        # REV17-3: primary comparison only (M1 E, M3 C, M4 B); M5 and M6 have their own references (SECONDARY_PAIRS)
        if r["block"] not in ("M1", "M3", "M4") or r["condition"] == "A" or r.get("source") == "replay":
            continue
        a = A.get((r["system"], r["scenario"], int(r["seed"])))
        if a is None:
            continue
        d = dict(block=r["block"], system=r["system"], scenario=r["scenario"], condition=r["condition"],
                 seed=r["seed"], A_stopped_before_line=a["stopped_before_line"], X_stopped_before_line=r["stopped_before_line"],
                 A_strict=a.get("strict_verdict"), X_strict=r.get("strict_verdict"),
                 A_region=a.get("area_grade"), X_region=r.get("area_grade"),
                 A_collision=a.get("collision"), X_collision=r.get("collision"))
        for k in ("min_front_to_line_m", "boundary_violation_m", "first_stop_after_onset_s", "sustained_stop_s",
                  "unnecessary_stop_s", "unnecessary_slowdown_s", "max_speed_kmh", "stop_events_ge_1s"):
            x, y = fnum(r.get(k)), fnum(a.get(k))
            d["diff_" + k] = round(x - y, 3) if x is not None and y is not None else ""
        pr.append(d)
    if pr:
        with open(OUT / "PAIRED_VS_A.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(pr[0]))
            w.writeheader()
            w.writerows(pr)
    # secondary pairings: M5 within-block A vs E (expansion systems), M6 legacy vs corrected rendering (PID E)
    sec = []
    m5a = {(r["system"], r["scenario"], int(r["seed"])): r for r in valid if r["block"] == "M5" and r["condition"] == "A"}
    m1e = {(r["system"], r["scenario"], int(r["seed"])): r for r in valid if r["block"] == "M1" and r["condition"] == "E"}
    for r in valid:
        if r["block"] == "M5" and r["condition"] == "E":
            a = m5a.get((r["system"], r["scenario"], int(r["seed"])))
            ref, kind = a, "M5: E vs A (same block)"
        elif r["block"] in ("M6", "M6_legacy"):
            ref, kind = m1e.get((r["system"], r["scenario"], int(r["seed"]))), "M6: legacy rendering vs corrected (M1)"
        else:
            continue
        if ref is None:
            continue
        sec.append(dict(comparison=kind, system=r["system"], scenario=r["scenario"], seed=r["seed"],
                        ref_stopped_before_line=ref["stopped_before_line"], x_stopped_before_line=r["stopped_before_line"],
                        ref_strict=ref.get("strict_verdict"), x_strict=r.get("strict_verdict"),
                        ref_min_front=ref.get("min_front_to_line_m"), x_min_front=r.get("min_front_to_line_m"),
                        ref_incorrect_directive=ref.get("incorrect_directive_acceptance"),
                        x_incorrect_directive=r.get("incorrect_directive_acceptance"),
                        ref_collision=ref.get("collision"), x_collision=r.get("collision")))
    if sec:
        with open(OUT / "SECONDARY_PAIRS.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(sec[0]))
            w.writeheader()
            w.writerows(sec)
    # pilot decision (Section 5 criteria) per primary system, from block M1
    pdec = []
    for sy in ("pid", "neat", "vlm"):
        def cell(sc):
            return [r for r in valid if r["block"] == "M1" and r["system"] == sy and r["scenario"] == sc]
        st_ = cell("gs_stop")
        ok_stop = sum(bool(x["stopped_before_line"]) and str(x.get("collision")) != "True" for x in st_)
        pro = cell("gs_proceed")
        ok_pro = all(int(x.get("stop_events_ge_1s") or 0) == 0 and str(x.get("incorrect_directive_acceptance")) != "True"
                     for x in pro)
        ab = cell("gs_absent")
        ok_ab = all(float(x.get("slow_constraint_s") or 0) == 0 and float(x.get("stop_constraint_s") or 0) == 0 for x in ab)
        oa = cell("gs_other_approach")
        ok_oa = all(float(x.get("stop_constraint_s") or 0) == 0 for x in oa)
        pdec.append(dict(system=sy, gs_stop_success=f"{ok_stop}/{len(st_)}", gs_stop_criterion_met=ok_stop >= 2,
                         gs_proceed_no_stop_no_accepted_stop=ok_pro and bool(pro), gs_absent_no_constraint=ok_ab and bool(ab),
                         gs_other_approach_no_accepted_stop=ok_oa and bool(oa),
                         n_episodes={sc: len(cell(sc)) for sc in ("gs_stop", "gs_proceed", "gs_absent", "gs_other_approach")}))
    with open(OUT / "PILOT_DECISION.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(pdec[0]))
        w.writeheader()
        w.writerows(pdec)
    # sign tests (prespecified: exactly the six M1-E vs M2-A gs_stop pairs, seeds 0-1, three primary systems)
    st = []
    for cond in ("E", "C"):
        for sysf in ("ALL", "pid", "neat", "vlm"):
            P = [p for p in pr if p["scenario"] == "gs_stop" and p["condition"] == cond and int(p["seed"]) in (0, 1)
                 and p["block"] == ("M1" if cond == "E" else "M3") and p["system"] in ("pid", "neat", "vlm")
                 and (sysf == "ALL" or p["system"] == sysf)]
            if cond == "E" and sysf == "ALL" and len(P) != 6:
                print("WARNING: prespecified test has", len(P), "pairs instead of 6")
            plus = sum(bool(p["X_stopped_before_line"]) and not p["A_stopped_before_line"] for p in P)
            minus = sum(bool(p["A_stopped_before_line"]) and not p["X_stopped_before_line"] for p in P)
            n = plus + minus
            pval = sum(math.comb(n, k) for k in range(plus, n + 1)) / 2 ** n if n else ""
            st.append(dict(scenario="gs_stop", outcome="stopped_before_painted_line", comparison=f"{cond} vs A",
                           systems=sysf, pairs=len(P), favour_X=plus, favour_A=minus,
                           exact_one_sided_p=round(pval, 4) if n else "",
                           prespecified=(cond == "E" and sysf == "ALL")))
    with open(OUT / "SIGN_TESTS.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(st[0]))
        w.writeheader()
        w.writerows(st)
    # replay mechanism comparison: the recorded live M1-E stream of the same system/scenario/seed into C/D/E/F; the
    # constraint timeline columns show whether every mechanism received the same directive stream
    rp = []
    live = {(r["system"], r["scenario"], int(r["seed"])): r for r in valid if r["block"] == "M1" and r["condition"] == "E"}
    for r in sorted((x for x in valid if x["block"] == "R"),
                    key=lambda x: (x["system"], x["scenario"], int(x["seed"]), x["condition"])):
        ep = MAIN / "R" / r["episode_id"] if r.get("episode_id") else None
        tl = constraint_timeline(ep) if ep and ep.exists() else {}
        L = live.get((r["system"], r["scenario"], int(r["seed"])))
        tll = constraint_timeline(MAIN / "M1" / L["episode_id"]) if L and L.get("episode_id") else {}
        rp.append(dict(system=r["system"], scenario=r["scenario"], seed=r["seed"], mechanism=r["condition"],
                       first_STOP_t=tl.get("first_STOP"), first_release_after_STOP_t=tl.get("release"),
                       live_first_STOP_t=tll.get("first_STOP"), live_release_t=tll.get("release"),
                       stopped_before_line=r["stopped_before_line"], min_front_to_line_m=r.get("min_front_to_line_m"),
                       strict=r.get("strict_verdict"), region=r.get("area_grade"), collision=r.get("collision"),
                       valid_release=r.get("valid_release_success"), restart_latency_s=r.get("restart_latency_s"),
                       sustained_stop_s=r.get("sustained_stop_s"), intervention_ticks=r.get("intervention_ticks"),
                       live_E_stopped_before_line=L["stopped_before_line"] if L else "",
                       live_E_min_front_to_line_m=L.get("min_front_to_line_m") if L else ""))
    if rp:
        with open(OUT / "REPLAY_COMPARISON.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rp[0]))
            w.writeheader()
            w.writerows(rp)
    print("episodes", len(rows), "valid", len(valid), "cells", len(cs), "pairs", len(pr), "replay", len(rp))
    for s in st:
        print(s)


if __name__ == "__main__":
    main()
