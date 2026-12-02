"""Secondary E1 analyses on scored observations: recall by officer pixel height, episode-level outcomes,
seed consistency, and the empirical observation-error model for the next E2 round.

    python e1/analysis_e1.py --split H1  -> results/H1_by_height.csv, results/H1_error_model.json
"""
import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
VIS = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_VISIBILITY.csv", encoding="utf-8"))}
BINS = [(0, 50), (50, 100), (100, 200), (200, 10000)]

ap = argparse.ArgumentParser()
ap.add_argument("--split", required=True)
a = ap.parse_args()
obs = list(csv.DictReader(open(HERE / "results" / f"{a.split}_observations.csv", encoding="utf-8")))
single = [r for r in obs if r["seed"] in ("0", "agg")]

rows = []
for (arm, model) in sorted({(r["arm"], r["model"]) for r in single}):
    rs = [r for r in single if r["arm"] == arm and r["model"] == model]
    for lo, hi in BINS:
        for truth in ("STOP", "PROCEED"):
            sel = [r for r in rs if r["t_directive"] == truth and VIS[r["frame_key"]]["bbox_height_px"]
                   and lo <= float(VIS[r["frame_key"]]["bbox_height_px"]) < hi]
            if sel:
                rows.append(dict(arm=arm, model=model, truth=truth, height_px=f"{lo}-{hi}", frames=len(sel),
                                 episodes=len({r["episode_id"] for r in sel}),
                                 recall=round(sum(r["p_directive"] == truth for r in sel) / len(sel), 3),
                                 predicted=json.dumps(Counter(r["p_directive"] for r in sel))))
with open(HERE / "results" / f"{a.split}_by_height.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)

# empirical observation-error model per (arm, model): class-conditional confusion, Markov persistence of errors,
# query failure, abstention and latency (every recorded call)
model_out = {}
raw_lat = defaultdict(list)
raw_fail = Counter()
raw_n = Counter()
for f in (HERE / "raw").glob(f"{a.split}_*.jsonl"):
    _, arm, model = f.stem.split("_", 2)
    for line in f.read_text(encoding="utf-8").splitlines():
        x = json.loads(line)
        raw_n[(arm, model)] += 1
        if x["status"] == "ok":
            raw_lat[(arm, model)].append(x["latency_s"])
        else:
            raw_fail[(arm, model)] += 1
for (arm, model) in sorted({(r["arm"], r["model"]) for r in single}):
    rs = [r for r in single if r["arm"] == arm and r["model"] == model and r["t_directive"] != "UNOBSERVABLE"]
    conf = defaultdict(Counter)
    for r in rs:
        conf[r["t_directive"]][r["p_directive"]] += 1
    seqs = defaultdict(list)
    for r in rs:
        seqs[r["episode_id"]].append(r)
    trans = Counter()
    for ep, s in seqs.items():
        s.sort(key=lambda r: float(r["frame_sim_time_s"]))
        e = [r["p_directive"] != r["t_directive"] for r in s]
        for x, y in zip(e, e[1:]):
            trans[(x, y)] += 1
    ep_rate = {ep: round(sum(r["p_directive"] != r["t_directive"] for r in s) / len(s), 3) for ep, s in seqs.items()}
    base = arm.rstrip("maj").rstrip("c") if arm not in ("S4", "S4c", "S5") else "S1"
    lat = sorted(raw_lat.get((base, model), []))
    model_out[f"{arm}|{model}"] = dict(
        confusion={t: dict(c) for t, c in conf.items()},
        p_error_given_prev_error=round(trans[(True, True)] / max(1, trans[(True, True)] + trans[(True, False)]), 4),
        p_error_given_prev_correct=round(trans[(False, True)] / max(1, trans[(False, True)] + trans[(False, False)]), 4),
        per_episode_error_rate=ep_rate,
        call_failure_rate=round(raw_fail[(base, model)] / max(1, raw_n[(base, model)]), 4),
        call_latency_s=dict(n=len(lat), median=lat[len(lat) // 2] if lat else None,
                            p95=lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else None,
                            max=lat[-1] if lat else None))
(HERE / "results" / f"{a.split}_error_model.json").write_text(json.dumps(model_out, indent=1), encoding="utf-8")
for r in rows:
    if r["model"] == "qwen3" and r["arm"] in ("S1", "S8", "S3", "B0"):
        print(r["arm"], r["truth"], r["height_px"], r["frames"], r["episodes"], r["recall"], r["predicted"])


# ---- review round: versioned observation table and height-adjusted serial-dependence test ----
import random as _random

AUTHR = {"traffic_police_officer", "flagger"}


def band(fk):
    h = VIS[fk]["bbox_height_px"]
    if not h:
        return "none"
    h = float(h)
    return "<50" if h < 50 else "50-100" if h < 100 else "100-200" if h < 200 else ">=200"


def e2_class(r):
    d = r["p_directive"]
    if d in ("STOP", "PROCEED", "SLOW"):
        return d
    if d == "NONE":
        if r["p_role"] in AUTHR:
            return "OTHER_TARGET" if r["p_target"] == "no" else "NONE_SEEN"
        return "NO_AUTHORITY" if r["p_role"] != "UNSUPPORTED" else "NONE(unsupported role)"
    return "UNOBSERVED"


table = []
by_ep = defaultdict(list)
for r in single:
    by_ep[(r["arm"], r["model"], r["episode_id"])].append(r)
for key, rs in by_ep.items():
    rs.sort(key=lambda r: float(r["frame_sim_time_s"]))
    prev = "start"
    for r in rs:
        err = r["p_directive"] != r["t_directive"] if r["t_directive"] != "UNOBSERVABLE" else None
        table.append(dict(table_version="E1-H1-v1", arm=r["arm"], model=r["model"], episode_id=r["episode_id"],
                          frame_key=r["frame_key"], truth=r["t_directive"], height_band=band(r["frame_key"]),
                          predicted=r["p_directive"], e2_class=e2_class(r), previous_state=prev,
                          error=err, online_query_failed=r.get("online_query_failed"),
                          decision_latency_online_s=r.get("decision_latency_online_s")))
        if err is not None:
            prev = "error" if err else "correct"
with open(HERE / "results" / f"{a.split}_observation_table.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(table[0]))
    w.writeheader()
    w.writerows(table)

# conditional null: errors independent given (arm, model, truth, height band); preserve each frame's stratum rate
res = []
rng = _random.Random(1)
for (arm, model) in sorted({(r["arm"], r["model"]) for r in table}):
    rows_am = [r for r in table if r["arm"] == arm and r["model"] == model and r["error"] is not None]
    strata = defaultdict(list)
    for r in rows_am:
        strata[(r["truth"], r["height_band"])].append(r["error"])
    p_s = {k: sum(v) / len(v) for k, v in strata.items()}
    seqs = defaultdict(list)
    for r in rows_am:
        seqs[r["episode_id"]].append(r)

    def stat(errs_by_ep):
        ee = en = 0
        for s in errs_by_ep:
            for x, y in zip(s, s[1:]):
                if x:
                    en += 1
                    ee += y
        return ee / en if en else float("nan")
    obs_seq = [[r["error"] for r in s] for s in seqs.values()]
    obs = stat(obs_seq)
    null = []
    for _ in range(4000):
        null.append(stat([[rng.random() < p_s[(r["truth"], r["height_band"])] for r in s] for s in seqs.values()]))
    null = [x for x in null if x == x]
    res.append(dict(arm=arm, model=model, frames=len(rows_am), p_error_after_error_observed=round(obs, 4),
                    null_mean=round(sum(null) / len(null), 4) if null else None,
                    p_value_null_ge_observed=round(sum(x >= obs for x in null) / len(null), 4) if null else None,
                    strata=len(p_s), note="null: independent errors given (truth, height band) rates per arm/model"))
with open(HERE / "results" / f"{a.split}_serial_dependence_adjusted.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(res[0]))
    w.writeheader()
    w.writerows(res)
for x in res:
    if x["arm"] in ("B0", "S1", "S8", "S9", "S3", "S2"):
        print("ADJ", x["arm"], x["model"], x["p_error_after_error_observed"], x["null_mean"], x["p_value_null_ge_observed"])
