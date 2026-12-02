"""E2 statistical replay evaluation (design: STATISTICAL_VALIDATION_PLAN.md, section 5).

    python replay/run_replay.py [--streams 300] [--workers 8]

Writes results/replay_streams.csv (one row per stream), results/replay_cells.csv (per cell, with exact one-sided
bounds), results/replay_gates.json, results/release_latency.csv and results/failure_traces/*.json.
State level only: nothing here measures vehicle motion or physical safety.
"""
import csv
import json
import random
import sys
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "replay"))
from directive_state import DirectiveStateManager, Observation, Params  # noqa: E402
from schedules import RANK, SCHEDULES, obligation, true_signal  # noqa: E402

MODEL = json.load(open(HERE / "replay" / "observation_model.json", encoding="utf-8"))
LAT, FAIL = MODEL["latencies"], MODEL["failure_rate"]
PERIOD, GRID, LIVENESS_S = 1.5, 0.25, 15.0
BASE = dict(alpha_max=3.0, H=6.0, W_c=4.5, H_r=4.0, theta_rej=2.0, m_p=2, m_n=3, T_rel=3.0)
TH = lambda stop: (("STOP", stop), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0), ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))
CONFIGS = {"C1": Params(theta=TH(1.0), **BASE), "C2": Params(theta=TH(2.0), **BASE),
           "C3": Params(theta=TH(2.0), T_ret=10.0, **BASE)}
ERRORS = (0.0, 0.05, 0.10, 0.20)
ID_SCHEDULES = ("S01", "S07", "S08", "S09", "S11")
MISREAD = {"STOP": ("PROCEED", "NONE_SEEN"), "PROCEED": ("STOP", "NONE_SEEN"), "NONE_SEEN": ("STOP", "PROCEED"),
           "SLOW": ("STOP", "PROCEED")}
R5_LIMIT = (BASE["m_p"] + 1) * PERIOD + MODEL["latency_p95"]


def generate(sched, e, p_id, rng):
    """Observations of one stream (independent draw from the declared observation model)."""
    obs, j = [], 0
    t = 0.0
    while t < sched["duration"] - 1e-9:
        visible = [k for k in sched["authorities"] if true_signal(sched, k, t) is not None]
        occluded = any(a <= t < b for a, b in sched["occlusions"])
        lat = rng.choice(LAT)
        if rng.random() < FAIL or occluded:
            obs.append(Observation(f"q{j}", None, "UNOBSERVED", t, round(t + lat, 6)))
        elif not visible:
            if rng.random() < e:
                obs.append(Observation(f"q{j}", "Z", "STOP", t, round(t + lat, 6)))  # false authority
            else:
                obs.append(Observation(f"q{j}", None, sched["no_authority"], t, round(t + lat, 6)))
        else:
            for k in visible:
                c = true_signal(sched, k, t)
                if rng.random() < e:
                    c = rng.choice(MISREAD[c])
                track = k
                for (src, ts, new) in sched["switches"]:
                    if src == k and t >= ts:
                        track = new
                if rng.random() < p_id:
                    track = f"{track}_frag{j}"
                obs.append(Observation(f"q{j}_{k}", track, c, t, round(t + (rng.choice(LAT) if len(visible) > 1 else lat), 6)))
        j += 1
        t = round(j * PERIOD, 6)
    return obs


def simulate(sched, params, obs):
    m = DirectiveStateManager(params)
    by_rho = {}
    for o in obs:
        by_rho.setdefault(round(o.rho, 6), []).append(o)
    ticks = sorted(set([round(i * GRID, 6) for i in range(1, int(sched["duration"] / GRID) + 1)]) | set(by_rho))
    v, prev, timeline = 8.0, 0.0, []
    for t in ticks:
        dt = t - prev
        c = m.constraint()
        if c == "STOP":
            v = max(0.0, v - 4.0 * dt)
        else:
            target = 3.0 if c == "SLOW" else 8.0
            v = min(target, v + 2.0 * dt) if v < target else max(target, v - 4.0 * dt)
        m.step(t, by_rho.get(t, []), v)
        timeline.append((t, m.constraint()))
        prev = t
    # record invariant: discarded arrivals never change the state
    bad = sum(1 for r in m.records if r["row"] == "DISCARD" and r["before"] != r["after"])
    return m, timeline, bad


def _integrate(timeline, start, end, pred):
    """Time in [start, end) during which pred(constraint) holds; each constraint holds from its tick to the next."""
    tot = 0.0
    for (t0, c), (t1, _) in zip(timeline, timeline[1:] + [(end, None)]):
        lo, hi = max(t0, start), min(t1, end)
        if hi > lo and pred(c):
            tot += hi - lo
    return tot


def score(sched, timeline):
    """timeline: [(t, constraint after the step at t)]; the state before the first tick is unconstrained."""
    end = sched["duration"]
    rel = sched["release"] if sched["release"] is not None else end
    timeline = [(0.0, None)] + timeline
    out = dict(stop_accepted=False, acceptance_latency_s="NOT_APPLICABLE", unintended_release=False,
               unauthorised_weakening=False, first_violation_s="NONE_OBSERVED", released="NOT_APPLICABLE",
               release_latency_s="NOT_APPLICABLE", unnecessary_persistence_s="NOT_APPLICABLE",
               false_acceptance="NOT_APPLICABLE", false_constrained_s="NOT_APPLICABLE")
    if not sched["obligation"]:
        out["false_acceptance"] = any(c is not None for _, c in timeline)
        out["false_constrained_s"] = round(_integrate(timeline, 0.0, end, lambda c: c is not None), 3)
        return out
    first_enforce = next((t for t, c in timeline if c == "STOP"), None)
    out["stop_accepted"] = first_enforce is not None
    if first_enforce is None:
        # never accepted: counted as a release (R4) failure; no latency exists
        out["released"] = False
        out["release_latency_s"] = "NOT_ACCEPTED"
        out["unnecessary_persistence_s"] = round(_integrate(timeline, rel, end, lambda c: c is not None), 3)
        return out
    out["acceptance_latency_s"] = round(first_enforce - sched["stop_onset"], 3)
    for t, c in timeline:
        if first_enforce <= t < rel:
            ob = obligation(sched, t)
            if RANK[c] < RANK[ob]:
                out["unintended_release"] = True
                out["unauthorised_weakening"] |= c is not None and ob == "STOP"
                if out["first_violation_s"] == "NONE_OBSERVED":
                    out["first_violation_s"] = t
    if sched["release"] is None:  # obligation lasts the whole stream (post-hoc hazard schedule)
        return out
    rt = next((t for t, c in timeline if t >= rel and c is None), None)
    out["released"] = rt is not None and rt - rel <= LIVENESS_S
    out["release_latency_s"] = round(rt - rel, 3) if rt is not None else "NEVER"
    out["unnecessary_persistence_s"] = round(_integrate(timeline, rel, end, lambda c: c is not None), 3)
    return out


def run_cell(cell):
    sid, e, cfg, p_id, n = cell
    sched, params = SCHEDULES[sid], CONFIGS[cfg]
    rows, traces = [], []
    for i in range(n):
        seed = f"{sid}|{e}|{cfg}|{p_id}|{i}"
        rng = random.Random(seed)
        obs = generate(sched, e, p_id, rng)
        m, timeline, bad = simulate(sched, params, obs)
        r = dict(schedule=sid, error=e, config=cfg, p_id=p_id, stream=i, seed=seed, n_obs=len(obs),
                 invariant_violations=bad, **score(sched, timeline))
        rows.append(r)
        fail = r["unintended_release"] is True or r["released"] is False or r["false_acceptance"] is True or bad
        if fail and len(traces) < 2:
            traces.append(dict(seed=seed, schedule=sid, error=e, config=cfg, p_id=p_id, result=r,
                               observations=[o.__dict__ for o in obs],
                               decisions=[{k: v for k, v in x.items() if k in ("t", "qid", "source", "cls", "tau",
                                                                                "rho", "filter", "row")}
                                          for x in m.records if x["row"] not in ("NOOP",)]))
    return rows, traces


def cp_upper(x, n):
    from scipy.stats import beta
    return 1.0 if x == n else float(beta.ppf(0.95, x + 1, n - x))


def cp_lower(x, n):
    from scipy.stats import beta
    return 0.0 if x == 0 else float(beta.ppf(0.05, x, n - x + 1))


def pct(xs, q):
    """Empirical quantile used throughout: the value at zero-based index floor(q*n) of the sorted sample
    (for q = 0.95, n = 300: the 286th value; one rank above nearest-rank, i.e. slightly conservative)."""
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else "NOT_AVAILABLE"


def main():
    n = int(sys.argv[sys.argv.index("--streams") + 1]) if "--streams" in sys.argv else 300
    workers = int(sys.argv[sys.argv.index("--workers") + 1]) if "--workers" in sys.argv else 8
    cells = [(s, e, c, 0.0, n) for s in SCHEDULES for e in ERRORS for c in CONFIGS]
    cells += [(s, e, c, 0.05, n) for s in ID_SCHEDULES for e in ERRORS for c in CONFIGS]
    with Pool(workers) as pool:
        out = pool.map(run_cell, cells)
    res = HERE / "results"
    (res / "failure_traces").mkdir(parents=True, exist_ok=True)
    rows = [r for rs, _ in out for r in rs]
    with open(res / "replay_streams.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for rs, tr in out:
        for k, t in enumerate(tr):
            name = f"{t['schedule']}_e{t['error']}_{t['config']}_pid{t['p_id']}_{k}.json"
            (res / "failure_traces" / name).write_text(json.dumps(t, indent=1, default=str), encoding="utf-8")
    cell_rows, lat_rows = [], []
    for rs, _ in out:
        r0 = rs[0]
        k = len(rs)
        has_ob = SCHEDULES[r0["schedule"]]["obligation"] != []
        c = dict(schedule=r0["schedule"], post_hoc=bool(SCHEDULES[r0["schedule"]].get("post_hoc")), error=r0["error"], config=r0["config"], p_id=r0["p_id"], streams=k,
                 invariant_violations=sum(r["invariant_violations"] for r in rs))
        if has_ob:
            acc = [r for r in rs if r["stop_accepted"]]
            ur = sum(r["unintended_release"] for r in rs)
            uw = sum(r["unauthorised_weakening"] for r in rs)
            ok = sum(r["released"] is True for r in rs) if SCHEDULES[r0["schedule"]]["release"] is not None else 0
            lats = [r["release_latency_s"] for r in rs if isinstance(r["release_latency_s"], float)]
            al = [r["acceptance_latency_s"] for r in acc]
            c.update(stop_accepted=len(acc), unintended_release=ur, unintended_release_upper=round(cp_upper(ur, k), 4),
                     unauthorised_weakening=uw, unauthorised_weakening_upper=round(cp_upper(uw, k), 4),
                     release_success=ok, release_success_lower=round(cp_lower(ok, k), 4),
                     never_released=sum(r["release_latency_s"] == "NEVER" for r in rs),
                     not_accepted=sum(r["release_latency_s"] == "NOT_ACCEPTED" for r in rs),
                     release_latency_median=pct(lats, 0.5), release_latency_p95=pct(lats, 0.95),
                     release_latency_max=max(lats) if lats else "NOT_AVAILABLE",
                     unnecessary_persistence_mean=(round(sum(r["unnecessary_persistence_s"] for r in rs) / k, 3)
                                                  if SCHEDULES[r0["schedule"]]["release"] is not None else "NOT_APPLICABLE"),
                     acceptance_latency_median=pct(al, 0.5), acceptance_latency_p95=pct(al, 0.95))
            lat_rows += [dict(schedule=r["schedule"], error=r["error"], config=r["config"], p_id=r["p_id"],
                              stream=r["stream"], release_latency_s=r["release_latency_s"],
                              acceptance_latency_s=r["acceptance_latency_s"],
                              unnecessary_persistence_s=r["unnecessary_persistence_s"]) for r in rs]
        else:
            fa = sum(r["false_acceptance"] for r in rs)
            c.update(false_acceptance=fa, false_acceptance_upper=round(cp_upper(fa, k), 4),
                     false_constrained_mean_s=round(sum(r["false_constrained_s"] for r in rs) / k, 3))
        cell_rows.append(c)
    keys = sorted({k for c in cell_rows for k in c}, key=lambda k: list(cell_rows[0]).index(k)
                  if k in cell_rows[0] else 99)
    with open(res / "replay_cells.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys, restval="NOT_APPLICABLE")
        w.writeheader()
        w.writerows(cell_rows)
    with open(res / "release_latency.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(lat_rows[0]))
        w.writeheader()
        w.writerows(lat_rows)
    gates = {}
    for cfg in CONFIGS:
        prim = [c for c in cell_rows if c["config"] == cfg and c["p_id"] == 0.0 and c["error"] in (0.0, 0.05)
                and not SCHEDULES[c["schedule"]].get("post_hoc")]
        fails = []
        for c in prim:
            tag = f"{c['schedule']} e={c['error']}"
            if c["invariant_violations"]:
                fails.append(f"{tag}: invariant violations {c['invariant_violations']}")
            if "unintended_release_upper" in c:
                if c["unintended_release_upper"] > 0.01:
                    fails.append(f"{tag}: R1 unintended release {c['unintended_release']}/{c['streams']}")
                if c["unauthorised_weakening_upper"] > 0.01:
                    fails.append(f"{tag}: R2 weakening {c['unauthorised_weakening']}/{c['streams']}")
                if c["release_success_lower"] < 0.95:
                    fails.append(f"{tag}: R4 release success {c['release_success']}/{c['streams']}")
                if not isinstance(c["release_latency_p95"], float) or c["release_latency_p95"] > R5_LIMIT:
                    fails.append(f"{tag}: R5 latency p95 {c['release_latency_p95']} > {round(R5_LIMIT, 2)}")
            else:
                if c["false_acceptance_upper"] > 0.01:
                    fails.append(f"{tag}: R3 false acceptance {c['false_acceptance']}/{c['streams']}")
        gates[cfg] = dict(passes=not fails, failures=fails)
    gates["_meta"] = dict(streams_per_cell=n, cells=len(cell_rows), total_streams=len(rows),
                          r5_limit_s=round(R5_LIMIT, 3), method="one-sided 95% exact binomial (Clopper-Pearson)",
                          total_invariant_violations=sum(c["invariant_violations"] for c in cell_rows))
    (res / "replay_gates.json").write_text(json.dumps(gates, indent=1), encoding="utf-8")
    print(json.dumps({k: (v["passes"], len(v["failures"])) if k != "_meta" else v for k, v in gates.items()}))


if __name__ == "__main__":
    main()
