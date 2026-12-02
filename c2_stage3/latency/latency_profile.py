"""Real-time latency profile of the observed recognition pipeline: stage 2 (frozen v5 channel, 78 E4 episodes) vs
stage 3 (v6 channel, every episode under the given run folders).

Stage 3 records every stage separately (recognition_log.jsonl):
  timing (vision, per processed frame): acq_wait_s (frame offered -> picked up by the vision worker), detector_s,
      tracker_s, pose_s (all tracks), gesture_s (window features + classifier), crop_s, frame_total_s
      (offer -> frame done = observation age at readiness)
  call (per hosted request): queue_wait_s (enqueue -> a worker starts), prep_s (strip / JPEG encoding), service_s
      (request(s) incl. retries), wall_latency_s (enqueue -> reply), attempts, http_429, expired
  obs: rho - tau = observation age at delivery to the manager
  intervention_log directive.timing: manager_s (state-manager step), channel_main_s (main-loop channel work)
  decision latency: first accepted constraint tick minus the capture time (tau) of the first observation of the
      accepted class from the accepting source (from the channel's state records and obs records).
Stage 2 logged only role wall latency (enqueue -> both replies) and vision latency; its components cannot be
separated from its logs (reported as such).

All percentiles: lower order statistic, value at index floor(q * (n - 1)) of the sorted values.

    python c2_stage3/latency/latency_profile.py --s3 <run dir> [<run dir> ...] -> c2_stage3/latency/LATENCY_*.csv
"""
import argparse
import csv
import glob
import json
import os
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent


def q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    return round(xs[int(p * (len(xs) - 1))], 4) if xs else None


def stats(name, xs, src):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return dict(source=src, component=name, n=len(xs), median=q(xs, 0.5), p95=q(xs, 0.95), max=round(max(xs), 4) if xs else None)


def load(ep):
    p = Path(ep) / "c2_intervention" / "recognition_log.jsonl"
    return [json.loads(l) for l in open(p, encoding="utf-8")] if p.exists() else []


def decision_latency(obs, t, cls):
    """Acceptance time minus the capture time of the first observation of the consecutive run that triggered it:
    the accepting source is the source of the latest `cls` observation delivered at or before t; its observations
    delivered by t (ordered by capture time) are walked back while they are `cls` (REV17-1: not the earliest
    same-class observation of the whole episode)."""
    hit = [o for o in obs if o["cls"] == cls and o["rho"] <= t + 1e-6]
    if not hit:
        return None
    src = max(hit, key=lambda o: o["rho"]).get("source")
    mine = sorted((o for o in obs if o.get("source") == src and o["rho"] <= t + 1e-6
                   and not str(o["cls"]).startswith("LOST")), key=lambda o: o["tau"])
    first = None
    for o in reversed(mine):
        if o["cls"] != cls:
            break
        first = o
    return None if first is None else t - first["tau"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--s3", nargs="+", required=True)
    a = ap.parse_args()
    rows, per_ep = [], []
    # stage 2 (frozen v5)
    roles, vis = [], []
    for ep in sorted(glob.glob(str(WS / "c2_stage2/e4/runs/s2_observed_*"))):
        R = load(ep)
        roles += [r.get("wall_latency_s") for r in R if r.get("kind") == "role"]
        vis += [r.get("vision_latency_s") for r in R if r.get("kind") == "obs"]
    rows.append(stats("role_call_wall_latency (S8 + temporal, parallel; enqueue -> both replies)", roles, "stage2_v5"))
    rows.append(stats("vision_latency (offer -> frame processed)", vis, "stage2_v5"))
    # stage 3 (v6)
    comp = {}
    for d in a.s3:
        for ep in sorted(glob.glob(str(Path(d) / "s3_observed_*"))):
            R = load(ep)
            if not R or not any(r.get("kind") == "config" and r.get("channel") == "v6" for r in R):
                continue
            tim = [r for r in R if r.get("kind") == "timing"]
            calls = [r for r in R if r.get("kind") == "call"]
            obs = [r for r in R if r.get("kind") == "obs"]
            for k in ("acq_wait_s", "detector_s", "tracker_s", "pose_s", "gesture_s", "crop_s", "frame_total_s"):
                comp.setdefault("vision." + k, []).extend(r.get(k) for r in tim)
            for k in ("queue_wait_s", "prep_s", "service_s", "wall_latency_s", "attempts", "http_429"):
                comp.setdefault("call." + k, []).extend(r.get(k) for r in calls)
            comp.setdefault("obs.age_at_delivery_s", []).extend(r["rho"] - r["tau"] for r in obs)
            il = Path(ep) / "c2_intervention" / "intervention_log.jsonl"
            if il.exists():
                for line in open(il, encoding="utf-8"):
                    x = json.loads(line)
                    t = ((x.get("directive") or {}).get("timing") or {})
                    for k in ("manager_s", "channel_main_s"):
                        if k in t:
                            comp.setdefault("main." + k, []).append(t[k])
            # decision latency per accepted constraint
            for st in [r for r in R if r.get("kind") == "state" and r.get("to")]:
                lat = decision_latency(obs, st["t"], st["to"])
                if lat is not None:
                    comp.setdefault(f"decision.{st['to']}_accept_minus_first_capture_s", []).append(lat)
            s = next((r for r in R if r.get("kind") == "summary"), {})
            per_ep.append(dict(episode=Path(ep).name, run=Path(d).name, calls=len(calls),
                               call_wall_median=q([c.get("wall_latency_s") for c in calls], 0.5),
                               call_wall_p95=q([c.get("wall_latency_s") for c in calls], 0.95),
                               http_429=sum(c.get("http_429") or 0 for c in calls),
                               expired=sum(bool(c.get("expired")) for c in calls),
                               cancelled=sum(r.get("kind") == "call_cancelled" for r in R),
                               frames_offered=s.get("frames_offered"), frames_processed=s.get("frames_processed"),
                               frames_replaced=s.get("frames_replaced_unstarted"),
                               max_frame_age_s=s.get("max_frame_age_s"),
                               camera_offset_increase_after_5s_s=s.get("camera_offset_increase_after_5s_s")))
    for k, xs in comp.items():
        rows.append(stats(k, xs, "stage3_v6"))
    for name, rr in (("LATENCY_COMPONENTS.csv", rows), ("LATENCY_EPISODES.csv", per_ep)):
        if not rr:
            continue
        with open(OUT / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rr[0]))
            w.writeheader()
            w.writerows(rr)
    for r in rows:
        print(r)


if __name__ == "__main__":
    main()
