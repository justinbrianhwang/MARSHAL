"""Feed the real E1 observation sequences into the FROZEN E2 configurations C1, C2 and C3 (descriptive; no tuning).

    python e1/empirical_stream_replay.py --split H1   -> results/<split>_empirical_replay.csv

Per episode, the eight scored observations (one per 1.5 s, seed 0; base arms and S5 only, because the voting arms
have no defined role/target fields) become state-manager observations, using the ONLINE view (no retry): a decision
whose first attempt failed is UNOBSERVED; availability = capture time + online decision latency (all first-attempt
calls in sequence plus detector time); source = one track "A"
(identity assumed perfect, which the stored single-officer data cannot test). Ego speed comes from the recorded
telemetry. Class mapping:
  STOP->STOP, PROCEED->PROCEED, SLOW->SLOW,
  NONE with an authority role directed at the ego -> NONE_SEEN (a release class in E2),
  NONE with an authority role directed elsewhere -> OTHER_TARGET,
  NONE without an authority role -> NO_AUTHORITY,
  ABSTAIN, FAIL, OTHER -> UNOBSERVED.
"""
import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
E2 = HERE.parent / "c2_e1e2_implementation_20261127"
sys.path.insert(0, str(E2))
sys.path.insert(0, str(E2 / "replay"))
from directive_state import DirectiveStateManager, Observation  # noqa: E402
from run_replay import CONFIGS  # noqa: E402  (frozen C1, C2, C3)

PILOT = HERE.parent / "gesture_pilot_20261125"
MAN = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_FRAME_MANIFEST_v2.csv", encoding="utf-8"))}
AUTH = {"traffic_police_officer", "flagger"}


def to_class(r):
    d = r["p_directive"]
    if d in ("STOP", "PROCEED", "SLOW"):
        return d, "A"
    if d == "NONE":
        if r["p_role"] in AUTH:
            return ("OTHER_TARGET", None) if r["p_target"] == "no" else ("NONE_SEEN", "A")
        return "NO_AUTHORITY", None
    return "UNOBSERVED", None


def speeds(ep_dir):
    tel = json.load(open(ep_dir / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    return sorted((x["sim_time"], (x.get("ego_speed_kmh") or 0.0) / 3.6) for x in tel if isinstance(x.get("sim_time"), (int, float)))


ap = argparse.ArgumentParser()
ap.add_argument("--split", required=True)
a = ap.parse_args()
obs = [r for r in csv.DictReader(open(HERE / "results" / f"{a.split}_observations.csv", encoding="utf-8"))
       if r["seed"] == "0"]
groups = defaultdict(list)
for r in obs:
    groups[(r["arm"], r["model"], r["episode_id"])].append(r)
out = []
for (arm, model, ep), rs in sorted(groups.items()):
    rs.sort(key=lambda r: float(r["frame_sim_time_s"]))
    cond = rs[0]["condition"]
    ep_dir = (PILOT / MAN[rs[0]["frame_key"]]["frame_path"]).parents[1]
    sp = speeds(ep_dir)
    for cfg, params in CONFIGS.items():
        m = DirectiveStateManager(params)
        arrivals = []
        for i, r in enumerate(rs):
            c, src = to_class(r) if r["online_query_failed"] != "True" else ("UNOBSERVED", None)
            tau = float(r["frame_sim_time_s"])
            lat = float(r["decision_latency_online_s"] or 0.0)
            arrivals.append(Observation(f"{ep}_{i}", src, c, tau, round(tau + lat, 4)))
        t_end = max(o.rho for o in arrivals) + 1.0
        ticks = sorted({round(x, 4) for x in [o.rho for o in arrivals]} |
                       {round(arrivals[0].tau + 0.25 * k, 4) for k in range(int((t_end - arrivals[0].tau) / 0.25) + 1)})
        timeline = []
        for t in ticks:
            v = min(sp, key=lambda x: abs(x[0] - t))[1]
            m.step(t, [o for o in arrivals if round(o.rho, 4) == t], v)
            timeline.append((t, m.constraint()))
        first_stop = next((t for t, c in timeline if c == "STOP"), None)
        released_after_stop = first_stop is not None and any(c is None for t, c in timeline if t > first_stop)
        out.append(dict(arm=arm, model=model, config=cfg, episode_id=ep, condition=cond,
                        classes=" ".join(o.cls for o in arrivals),
                        stop_accepted=first_stop is not None,
                        first_stop_s_after_first_obs=round(first_stop - arrivals[0].tau, 2) if first_stop else "NONE",
                        released_after_stop=released_after_stop,
                        final_constraint=timeline[-1][1] or "NONE",
                        outcome=("STOP held to end" if cond == "STOP" and first_stop and not released_after_stop else
                                 "STOP released while truth STOP (unintended)" if cond == "STOP" and released_after_stop else
                                 "STOP never accepted (missed)" if cond == "STOP" else
                                 "false STOP acceptance" if first_stop else "correctly unconstrained")))
with open(HERE / "results" / f"{a.split}_empirical_replay.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
from collections import Counter
for key in sorted({(r["arm"], r["model"], r["config"]) for r in out}):
    if key[0] in ("B0", "S1", "S3", "S8", "S9", "S4", "S5") and key[2] in ("C1", "C2"):
        c = Counter((r["condition"], r["outcome"]) for r in out if (r["arm"], r["model"], r["config"]) == key)
        print(key, dict(c))
