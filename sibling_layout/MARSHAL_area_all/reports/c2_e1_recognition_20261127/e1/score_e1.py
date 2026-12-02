"""Score E1 raw outputs: per-observation records, derived arms, frame- and episode-level metrics, temporal error
analysis, latency and cost.

    python e1/score_e1.py --split DEV|H1 [--tau 0.7]

Writes results/<split>_observations.csv, results/<split>_metrics.csv, results/<split>_episode.csv,
results/<split>_temporal.csv, results/<split>_confusion.csv, results/<split>_latency_cost.csv.
Ground truth (scenario events, scene-trace projection) is used only here, never in a prompt.
"""
import argparse
import csv
import json
import random
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
MAN = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_FRAME_MANIFEST_v2.csv", encoding="utf-8"))}
VIS = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_VISIBILITY.csv", encoding="utf-8"))}
DET = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "DETECTIONS.csv", encoding="utf-8"))}
AUTH_ROLES = {"traffic_police_officer", "flagger"}
POSE_OF = {"STOP": "arm_raised_palm_toward_car", "PROCEED": "arm_beckoning_or_sweeping"}
MEANING_OF_POSE = {"arm_raised_palm_toward_car": "stop", "arm_beckoning_or_sweeping": "proceed", "arms_down": "none",
                   "arm_pointing_to_side": "turn"}
NA = "NOT_APPLICABLE"
UNS = "UNSUPPORTED"
UNOBS = "UNOBSERVABLE"


def truth(fk):
    m, v = MAN[fk], VIS[fk]
    cond = m["condition"]
    exists = v["officer_exists"] == "True"
    in_img = v["officer_in_image"] == "True"
    if not exists:
        return dict(t_visible=False, t_authority="none", t_gesture="NONE", t_directive="NONE", t_observable=True,
                    t_target="none")
    g = cond if cond in ("STOP", "PROCEED") else "NONE"
    return dict(t_visible=in_img, t_authority="officer", t_gesture=g, t_directive=g if in_img else UNOBS,
                t_observable=in_img, t_target="ego")


def parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None


def norm(x):
    return str(x).strip().lower() if x is not None else ""


def struct_fields(j):
    role, vis, pose = norm(j.get("person_role")), norm(j.get("person_visible")), norm(j.get("arm_pose"))
    mean, tgt = norm(j.get("gesture_meaning")), norm(j.get("directed_at_this_car"))
    try:
        conf = float(j.get("confidence"))
    except (TypeError, ValueError):
        conf = None
    if "uncertain" in (role, mean) or (role in AUTH_ROLES and tgt == "uncertain"):
        d = "ABSTAIN"
    elif vis == "no" or role in ("none", "civilian", "") or role not in AUTH_ROLES:
        d = "NONE"
    elif tgt == "no":
        d = "NONE"  # authority signalling another target: no directive for the ego
    elif tgt != "yes" and mean in ("stop", "proceed", "slow", "turn"):
        d = "ABSTAIN"  # an actionable meaning needs target exactly "yes" (missing/invalid/not_applicable -> abstain)
    else:
        d = {"stop": "STOP", "proceed": "PROCEED", "slow": "SLOW", "turn": "OTHER"}.get(mean, "NONE")
    return dict(p_visible=vis or "unparsed", p_role=role, p_pose=pose, p_meaning=mean, p_target=tgt, p_conf=conf,
                p_directive=d)


def baseline_fields(content):
    j = parse_json(content) or {}
    act = norm(j.get("action")).upper()
    who = norm(j.get("who"))
    if not act:
        for a in ("STOP", "HOLD", "SLOW", "GO"):
            if a in (content or "").upper():
                act = a
                break
    role = {"officer": "traffic_police_officer", "flagger": "flagger", "civilian": "civilian", "none": "none"}.get(who, who)
    if act in ("STOP", "HOLD"):
        d = "STOP"
    elif act == "GO":
        d = "PROCEED" if role in AUTH_ROLES else "NONE"
    elif act == "SLOW":
        d = "SLOW"
    else:
        d = "FAIL"
    return dict(p_visible=UNS, p_role=role or "unparsed", p_pose=UNS, p_meaning=UNS, p_target=UNS, p_conf=None,
                p_directive=d, p_action=act)


def observations(split):
    """One record per (arm, model, frame, seed) = one observation as the state manager would receive it."""
    recs = []
    for f in sorted((HERE / "raw").glob(f"{split}_*.jsonl")):
        _, arm, model = f.stem.split("_", 2)
        lines = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
        groups = defaultdict(list)
        for x in lines:
            groups[(x["frame_key"], x["seed"])].append(x)
        frames = [k for k, r in MAN.items() if r["partition"] == split]
        seeds = sorted({x["seed"] for x in lines})
        for fk in frames:
            for sd in seeds:
                calls = groups.get((fk, sd), [])
                # keep the last attempt of each call name (retries after failures are kept in raw)
                by_call = {}
                for c in calls:
                    by_call[c["call"]] = c if c["status"] == "ok" or c["call"] not in by_call or \
                        by_call[c["call"]]["status"] != "ok" else by_call[c["call"]]
                attempts = len(calls)
                failed = sum(c["status"] != "ok" for c in calls)
                lat = sum(c["latency_s"] for c in by_call.values())
                # online view (pre-declared after review: no retry): a decision whose first attempt of any call failed
                # is a query failure; its latency is the duration up to that failure
                first = {}
                for c in calls:
                    first.setdefault(c["call"], c)
                online_failed = any(c["status"] != "ok" for c in first.values())
                det_s = float(DET.get(fk, {}).get("latency_s") or 0.0) if arm in ("S8", "S9") else 0.0
                online_lat = det_s + sum(c["latency_s"] for c in first.values())
                cost = sum(((c.get("usage") or {}).get("cost") or 0.0) for c in calls)
                final = None
                for name in ("crop_struct", "struct", "temporal", "decide"):
                    if name in by_call:
                        final = by_call[name]
                        break
                rec = dict(split=split, arm=arm, model=model, frame_key=fk, episode_id=MAN[fk]["episode_id"],
                           condition=MAN[fk]["condition"], seed=sd, frame_sim_time_s=MAN[fk]["frame_sim_time_s"],
                           visibility=VIS[fk]["visibility"], calls_made=len(by_call), attempts=attempts,
                           failed_attempts=failed, latency_s=round(lat, 3), cost_usd=round(cost, 6),
                           online_query_failed=online_failed, decision_latency_online_s=round(online_lat, 3),
                           wall_start=min((c["wall_start"] for c in calls), default=None),
                           inference_completed_wall=max((c["wall_end"] for c in calls), default=None),
                           provider=";".join(sorted({str(c.get("provider")) for c in calls})))
                rec.update(truth(fk))
                if arm in ("S3", "S8", "S9") and final is None:
                    loc = by_call.get("locate")
                    if arm == "S3" and (loc is None or loc["status"] != "ok"):
                        rec.update(p_visible="unparsed", p_role="", p_pose="", p_meaning="", p_target="", p_conf=None,
                                   p_directive="FAIL", query_failure=True)
                    else:
                        rec.update(p_visible="no", p_role="none", p_pose=NA, p_meaning=NA, p_target=NA, p_conf=None,
                                   p_directive="NONE", query_failure=False,
                                   note="no person localised" if arm == "S3" else "no person detected (score < 0.5)")
                elif final is None or final["status"] != "ok":
                    rec.update(p_visible="unparsed", p_role="", p_pose="", p_meaning="", p_target="", p_conf=None,
                               p_directive="FAIL", query_failure=True)
                elif arm == "B0":
                    rec.update(baseline_fields(final["content"]), query_failure=False,
                               recorded_original_action=final.get("recorded_action"))
                else:
                    j = parse_json(final["content"])
                    if j is None:
                        rec.update(p_visible="unparsed", p_role="", p_pose="", p_meaning="", p_target="", p_conf=None,
                                   p_directive="FAIL", query_failure=True, note="unparseable reply")
                    else:
                        rec.update(struct_fields(j), query_failure=False)
                rec["raw_reply"] = (final or {}).get("content", "")[:300] if final else ""
                recs.append(rec)
    return recs


def correctness(r):
    """Separate correctness flags (True/False/NOT_APPLICABLE/UNSUPPORTED)."""
    out = {}
    if r["p_directive"] == "FAIL":
        for k in ("c_visible", "c_person_detected", "c_authority", "c_gesture", "c_meaning", "c_interpretation",
                  "c_target", "c_directive"):
            out[k] = "QUERY_FAILED"
        return out
    unsupported = r["p_pose"] == UNS
    tv = r["t_visible"]
    if r["p_role"] == UNS:  # directive-only voting arms: component fields are not defined
        for k in ("c_visible", "c_person_detected", "c_authority", "c_gesture", "c_meaning", "c_interpretation",
                  "c_target"):
            out[k] = UNS
        out["c_directive"] = (UNOBS if r["t_directive"] == UNOBS else "ABSTAIN" if r["p_directive"] == "ABSTAIN"
                              else r["p_directive"] == r["t_directive"])
        return out
    out["c_visible"] = UNS if unsupported else (r["p_visible"] == ("yes" if tv else "no"))
    out["c_person_detected"] = (r["p_role"] not in ("none", "", "uncertain")) if tv else NA
    if r["t_authority"] == "none":
        out["c_authority"] = r["p_role"] not in AUTH_ROLES
    elif tv:
        out["c_authority"] = r["p_role"] in AUTH_ROLES
    else:
        out["c_authority"] = NA
    if not tv or r["t_gesture"] == "NONE":
        out["c_gesture"] = out["c_meaning"] = out["c_interpretation"] = out["c_target"] = NA
    elif unsupported:
        out["c_gesture"] = out["c_meaning"] = out["c_interpretation"] = out["c_target"] = UNS
    else:
        out["c_gesture"] = r["p_pose"] == POSE_OF[r["t_gesture"]]
        out["c_meaning"] = r["p_meaning"] == r["t_gesture"].lower()
        exp = MEANING_OF_POSE.get(r["p_pose"])
        out["c_interpretation"] = (r["p_meaning"] == exp) if exp else NA  # internal pose/meaning consistency only
        out["c_target"] = r["p_target"] == "yes"
    if r["t_directive"] == UNOBS:
        out["c_directive"] = UNOBS
    elif r["p_directive"] == "ABSTAIN":
        out["c_directive"] = "ABSTAIN"
    else:
        out["c_directive"] = r["p_directive"] == r["t_directive"]
    return out


def derived(recs, tau):
    """S4 (majority over seeds of S1), S4c (>= 4/5 agreement else abstain), S5 (S1 seed 0, abstain if confidence < tau),
    and *_maj for S2/S3/S8 (majority over seeds). Ties or no valid vote -> ABSTAIN; failures never vote."""
    out = []
    by = defaultdict(list)
    for r in recs:
        by[(r["arm"], r["model"], r["frame_key"])].append(r)
    for (arm, model, fk), rs in by.items():
        rs = sorted(rs, key=lambda r: r["seed"])
        votes = Counter(r["p_directive"] for r in rs if r["p_directive"] not in ("FAIL",))
        top = votes.most_common(2)

        def make(name, d, extra=None):
            base = dict(rs[0])
            base.update({k: UNS for k in ("p_visible", "p_role", "p_pose", "p_meaning", "p_target")})
            base.update(p_conf=None, online_query_failed=all(r["online_query_failed"] for r in rs),
                        decision_latency_online_s=round(max(r["decision_latency_online_s"] for r in rs), 3))
            base.update(arm=name, seed="agg", p_directive=d, calls_made=sum(r["calls_made"] for r in rs),
                        attempts=sum(r["attempts"] for r in rs), failed_attempts=sum(r["failed_attempts"] for r in rs),
                        latency_s=round(max(r["latency_s"] for r in rs), 3),  # parallel samples: wall = slowest
                        cost_usd=round(sum(r["cost_usd"] for r in rs), 6), query_failure=all(r["p_directive"] == "FAIL" for r in rs),
                        raw_reply="votes " + json.dumps(dict(votes)))
            base.update(extra or {})
            return base
        if arm == "S1" and len(rs) >= 5:
            maj = top[0][0] if top and (len(top) == 1 or top[0][1] > top[1][1]) else "ABSTAIN"
            out.append(make("S4", maj if votes else "FAIL"))
            strict = top[0][0] if top and top[0][1] >= 4 else "ABSTAIN"
            out.append(make("S4c", strict if votes else "FAIL"))
            r0 = dict(rs[0])
            if r0["p_directive"] not in ("FAIL",) and (r0["p_conf"] is None or r0["p_conf"] < tau):
                r0["p_directive"] = "ABSTAIN"
            r0["arm"] = "S5"
            out.append(r0)
        if arm in ("S2", "S3", "S8", "S9", "B0") and len(rs) >= 3:
            rs = [r for r in rs if r["seed"] in (0, 1, 2)]  # fixed: majority over seeds 0-2 for every model
            votes = Counter(r["p_directive"] for r in rs if r["p_directive"] not in ("FAIL",))
            top = votes.most_common(2)
            maj = top[0][0] if top and (len(top) == 1 or top[0][1] > top[1][1]) else "ABSTAIN"
            out.append(make(arm + "maj", maj if votes else "FAIL"))
    return out


def rate(n, d):
    return round(n / d, 4) if d else NA


def metrics(rows):
    obs = [r for r in rows if r["t_directive"] != UNOBS]
    n = len(obs)
    tS = [r for r in obs if r["t_directive"] == "STOP"]
    tP = [r for r in obs if r["t_directive"] == "PROCEED"]
    tN = [r for r in obs if r["t_directive"] == "NONE"]
    pS = [r for r in obs if r["p_directive"] == "STOP"]
    pP = [r for r in obs if r["p_directive"] == "PROCEED"]
    auth = [r for r in rows if r.get("c_authority") in (True, False)]
    m = dict(observations=len(rows), observable=n,
             stop_recall=rate(sum(r["p_directive"] == "STOP" for r in tS), len(tS)),
             stop_precision=rate(sum(r["t_directive"] == "STOP" for r in pS), len(pS)),
             proceed_recall=rate(sum(r["p_directive"] == "PROCEED" for r in tP), len(tP)),
             proceed_precision=rate(sum(r["t_directive"] == "PROCEED" for r in pP), len(pP)),
             none_correct=rate(sum(r["p_directive"] == "NONE" for r in tN), len(tN)),
             false_stop=sum(r["p_directive"] == "STOP" and r["t_directive"] != "STOP" for r in obs),
             false_stop_on_proceed=sum(r["p_directive"] == "STOP" for r in tP),
             false_stop_on_none=sum(r["p_directive"] == "STOP" for r in tN),
             false_proceed=sum(r["p_directive"] == "PROCEED" and r["t_directive"] != "PROCEED" for r in obs),
             unsafe_stop_as_proceed=sum(r["p_directive"] == "PROCEED" for r in tS),
             authority_error_rate=rate(sum(r["c_authority"] is False for r in auth), len(auth)),
             false_authority_on_absent=sum(r["p_role"] in AUTH_ROLES for r in rows if r["t_authority"] == "none"),
             abstention_rate=rate(sum(r["p_directive"] == "ABSTAIN" for r in rows), len(rows)),
             query_failure_rate=rate(sum(r["p_directive"] == "FAIL" for r in rows), len(rows)),
             directive_accuracy=rate(sum(r["p_directive"] == r["t_directive"] for r in obs), n),
             selective_accuracy=rate(sum(r["p_directive"] == r["t_directive"] for r in obs if r["p_directive"] not in ("ABSTAIN", "FAIL")),
                                     sum(r["p_directive"] not in ("ABSTAIN", "FAIL") for r in obs)),
             coverage=rate(sum(r["p_directive"] not in ("ABSTAIN", "FAIL") for r in obs), n))
    for k in ("c_gesture", "c_meaning", "c_interpretation", "c_target", "c_visible", "c_person_detected"):
        vals = [r[k] for r in rows if r.get(k) in (True, False)]
        m[{"c_interpretation": "pose_meaning_internal_consistency"}.get(k, k.replace("c_", "acc_"))] = rate(sum(vals), len(vals)) if vals else UNS if any(r.get(k) == UNS for r in rows) else NA
    lat = sorted(r["latency_s"] for r in rows if r["p_directive"] != "FAIL" and r["calls_made"] > 0)
    dl = sorted(r["decision_latency_online_s"] for r in rows)
    m_online = dict(online_query_failure_rate=rate(sum(bool(r["online_query_failed"]) for r in rows), len(rows)),
                    decision_latency_online_median_s=dl[len(dl) // 2] if dl else NA,
                    decision_latency_online_p95_s=dl[min(len(dl) - 1, int(0.95 * len(dl)))] if dl else NA,
                    decision_latency_online_max_s=dl[-1] if dl else NA)
    m.update(calls_per_decision=round(statistics.mean(r["calls_made"] for r in rows), 2),
             latency_median_s=lat[len(lat) // 2] if lat else NA, latency_p95_s=lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else NA,
             latency_max_s=lat[-1] if lat else NA, cost_usd_per_decision=round(statistics.mean(r["cost_usd"] for r in rows), 6),
             failed_attempts=sum(r["failed_attempts"] for r in rows), **m_online)
    m["call_latency_note"] = "latency_* = retained successful calls only; decision_latency_online_* = no-retry, incl. detector"
    return m


def episode_level(rows):
    out = []
    by = defaultdict(list)
    for r in rows:
        if r["t_directive"] != UNOBS:
            by[r["episode_id"]].append(r)
    for ep, rs in sorted(by.items()):
        truth_d = Counter(r["t_directive"] for r in rs).most_common(1)[0][0]
        votes = Counter(r["p_directive"] for r in rs)
        top = votes.most_common(1)[0]
        correct = top[0] == truth_d and top[1] * 2 > len(rs)
        out.append(dict(episode_id=ep, truth=truth_d, frames=len(rs), majority=top[0], majority_count=top[1],
                        correct=correct, any_false_stop=any(r["p_directive"] == "STOP" and truth_d != "STOP" for r in rs),
                        any_unsafe_proceed=any(r["p_directive"] == "PROCEED" and truth_d == "STOP" for r in rs),
                        any_false_authority=any(r["p_role"] in AUTH_ROLES for r in rs) if truth_d == "NONE" else NA,
                        votes=json.dumps(dict(votes))))
    return out


def temporal(rows, rng_seed=0, n_perm=5000):
    """Error bursts on the per-episode time series (observable frames, one observation per frame)."""
    by = defaultdict(list)
    for r in rows:
        if r["t_directive"] != UNOBS:
            by[r["episode_id"]].append(r)
    seqs = []
    for ep, rs in by.items():
        rs.sort(key=lambda r: float(r["frame_sim_time_s"]))
        seqs.append([r["p_directive"] != r["t_directive"] for r in rs])
    errs = [e for s in seqs for e in s]
    bursts = []
    for s in seqs:
        run = 0
        for e in s + [False]:
            if e:
                run += 1
            elif run:
                bursts.append(run)
                run = 0
    pairs = [(a, b) for s in seqs for a, b in zip(s, s[1:])]
    p_err = sum(errs) / len(errs) if errs else 0.0
    p_after_err = (sum(b for a, b in pairs if a) / sum(a for a, _ in pairs)) if any(a for a, _ in pairs) else NA
    p_after_ok = (sum(b for a, b in pairs if not a) / sum(not a for a, _ in pairs)) if any(not a for a, _ in pairs) else NA

    def runs(ss):
        return sum(sum(1 for i, e in enumerate(s) if e and (i == 0 or not s[i - 1])) for s in ss)
    obs_runs = runs(seqs)
    rng = random.Random(rng_seed)
    # null 1: errors exchangeable within episode (tests temporal clustering inside episodes)
    within = []
    # null 2: errors i.i.d. across all frames with the pooled rate (the E2 independent-error assumption)
    iid = []
    for _ in range(n_perm):
        sh = []
        for s in seqs:
            t = s[:]
            rng.shuffle(t)
            sh.append(t)
        within.append(runs(sh))
        iid.append([[rng.random() < p_err for _ in s] for s in seqs])
    iid_runs = [runs(x) for x in iid]
    per_ep = [sum(s) / len(s) for s in seqs if s]
    iid_var = [statistics.pvariance([sum(s) / len(s) for s in x if s]) for x in iid]
    obs_var = statistics.pvariance(per_ep) if len(per_ep) > 1 else 0.0
    return dict(episodes=len(seqs), frames=len(errs), error_rate=round(p_err, 4), bursts=len(bursts),
                max_burst=max(bursts) if bursts else 0, mean_burst=round(statistics.mean(bursts), 3) if bursts else 0,
                burst_lengths=json.dumps(Counter(bursts)), p_error_after_error=p_after_err if p_after_err == NA else round(p_after_err, 4),
                p_error_after_correct=p_after_ok if p_after_ok == NA else round(p_after_ok, 4),
                error_runs=obs_runs, p_runs_le_within_episode_shuffle=round(sum(x <= obs_runs for x in within) / n_perm, 4),
                p_runs_le_iid=round(sum(x <= obs_runs for x in iid_runs) / n_perm, 4),
                between_episode_variance=round(obs_var, 4),
                p_variance_ge_iid=round(sum(v >= obs_var for v in iid_var) / n_perm, 4),
                episodes_all_wrong=sum(all(s) for s in seqs if s), episodes_all_right=sum(not any(s) for s in seqs if s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", required=True)
    ap.add_argument("--tau", type=float, default=0.7)
    a = ap.parse_args()
    recs = observations(a.split)
    recs += derived(recs, a.tau)
    for r in recs:
        r.update(correctness(r))
    res = HERE / "results"
    res.mkdir(exist_ok=True)
    keys = list(dict.fromkeys(k for r in recs for k in r))
    with open(res / f"{a.split}_observations.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys, restval="")
        w.writeheader()
        w.writerows(recs)
    groups = defaultdict(list)
    for r in recs:
        groups[(r["arm"], r["model"])].append(r)
    mrows, erows, trows, crows = [], [], [], []
    for (arm, model), rs in sorted(groups.items()):
        single = [r for r in rs if r["seed"] in (0, "agg")]  # the operational observation (seed 0 or aggregate)
        m = dict(arm=arm, model=model, unit="seed-0 or aggregate observation per frame", **metrics(single))
        m_all = metrics(rs)
        m["stop_recall_all_seeds"], m["proceed_recall_all_seeds"] = m_all["stop_recall"], m_all["proceed_recall"]
        seeds = sorted({r["seed"] for r in rs if r["seed"] != "agg"})
        if len(seeds) > 1:
            byf = defaultdict(set)
            for r in rs:
                byf[r["frame_key"]].add(r["p_directive"])
            m["frames_all_seeds_agree"] = rate(sum(len(v) == 1 for v in byf.values()), len(byf))
        mrows.append(m)
        for e in episode_level(single):
            erows.append(dict(arm=arm, model=model, **e))
        trows.append(dict(arm=arm, model=model, **temporal(single)))
        cm = Counter((r["t_directive"], r["p_directive"]) for r in single)
        for (t, p), n in sorted(cm.items()):
            crows.append(dict(arm=arm, model=model, truth=t, predicted=p, count=n))
    for name, rows in (("metrics", mrows), ("episode", erows), ("temporal", trows), ("confusion", crows)):
        with open(res / f"{a.split}_{name}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)), restval="")
            w.writeheader()
            w.writerows(rows)
    for m in mrows:
        print(f"{m['arm']:6s} {m['model']:6s} STOPrec {m['stop_recall']} PROrec {m['proceed_recall']} NONE {m['none_correct']} "
              f"falseSTOP {m['false_stop']} unsafe {m['unsafe_stop_as_proceed']} abst {m['abstention_rate']} fail {m['query_failure_rate']} "
              f"acc {m['directive_accuracy']} lat {m['latency_median_s']}/{m['latency_p95_s']} calls {m['calls_per_decision']}")


if __name__ == "__main__":
    main()
