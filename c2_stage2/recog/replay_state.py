"""Replay recognised observations (hybrid recogniser) through the C7 directive-state manager with measured latencies.

    python c2_stage2/recog/replay_state.py --set DEV-2 --hyb <dir with SET_HYBA_qwen25.jsonl> \
        --cap <capture root> --det <dense det dir> --pose <pose dir> --out <dir> [--arm HYBA]

Stream (recogniser side only): one observation per tracked person per 0.5-s sample.
  tau  = frame sensor time (frame_manifest sim_time of the sampled frame)
  gesture available at tau + L_vision (measured detector latency of that frame + MediaPipe latency of that box)
  role/target: the live design queries the VLM once per track every 3 s; the replay uses the reply of the query
  issued at the first sample of the track and every >= 3 s afterwards, available at tau_query + measured latency.
  Before a role is available the observation is UNOBSERVED.
  class: authority & target != no: STOP / PROCEED / DETOUR_* / NONE_SEEN (gesture NONE); target == no: OTHER_TARGET;
  non-authority: NO_AUTHORITY; unreliable gesture: UNOBSERVED. Source = track id.
Managers: C7 (frozen round-2 selection) and C7I (C7 + identity-aware tracking with tracker alias events).

Scoring (truth from the scoring-only manifests): per episode, STOP acceptance time, release time, and
  incorrect acceptance (STOP accepted while no ego-directed STOP is given, or a non-STOP directive first accepted
  without an ego-directed turn gesture), unintended release (STOP released before the last sample at which an
  ego-directed authorised STOP is given + 0.5 s; primary or secondary director, so handover is covered), valid
  release (released within 6 s after the first ego-directed authorised PROCEED that follows a STOP while no ego STOP
  is given any more), unnecessary
  persistence (held > 6 s after that PROCEED), release_after_idle_s (STOP -> idle cells: descriptive only; release
  on idle is not counted as valid or invalid). Truth = the full 0.5-s scoring manifest of the episode.
"""
from __future__ import annotations

import argparse
import csv
import math
import json
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WS / "c2" / "e2_round2"))
import manager_v2 as mv2  # noqa: E402

AUTH = {"traffic_police_officer", "flagger"}
THETA = (("STOP", 2.0), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0), ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))
CONFIGS = {"C7": mv2.Params(theta=THETA, duration_release=True),
           "C7I": mv2.Params(theta=THETA, duration_release=True, identity_aware=True)}


def obs_class(r, role, tgt):
    g = r.get("gesture_pred")
    if role is None:
        return "UNOBSERVED"
    if role not in AUTH:
        return "NO_AUTHORITY"
    if tgt == "no":
        return "OTHER_TARGET"
    if g in ("STOP", "PROCEED", "DETOUR_LEFT", "DETOUR_RIGHT"):
        return g
    if g == "NONE":
        return "NONE_SEEN"
    return "UNOBSERVED"


def load_latency(det_dir, pose_dir, ep):
    det = {}
    f = Path(det_dir) / f"{ep}.csv"
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8")):
            det[r["frame_file"]] = float(r["det_latency_s"] or 0)
    pose, aliases = {}, []
    pj = Path(pose_dir) / f"{ep}.jsonl"
    if pj.exists():
        for line in open(pj, encoding="utf-8"):
            r = json.loads(line)
            # live processes every track of a frame in one worker pass: full-frame pose latency
            pose[r["frame_file"]] = sum(float(t.get("pose_latency_s") or 0.0) for t in r["tracks"])
            for e in r.get("alias_events") or []:
                aliases.append((int(Path(r["frame_file"]).stem), e))
    return det, pose, aliases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    ap.add_argument("--hyb", required=True)
    ap.add_argument("--arm", default="HYBA")
    ap.add_argument("--cap", required=True)
    ap.add_argument("--det", required=True)
    ap.add_argument("--pose", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--truth", default=None, help="frame manifest with truth (scoring only)")
    ap.add_argument("--tag", default="", help="suffix of the output file name")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    man = Path(a.truth) if a.truth else Path(a.cap) / f"frame_manifest_{a.set}.csv"
    truth = {r["frame_path"].replace("\\", "/"): r for r in csv.DictReader(open(man, encoding="utf-8"))}
    recs = defaultdict(list)
    for line in open(Path(a.hyb) / f"{a.set}_{a.arm}_qwen25.jsonl", encoding="utf-8"):
        r = json.loads(line)
        recs[Path(r["frame_path"]).parents[1].name].append(r)
    rows, trace_rows = [], []
    for ep, rs in sorted(recs.items()):
        det, pose, aliases = load_latency(a.det, a.pose, ep)
        rs.sort(key=lambda r: float(truth[r["frame_path"]]["sim_time"]))
        f0, t0 = int(Path(rs[0]["frame_path"]).stem), float(truth[rs[0]["frame_path"]]["sim_time"])
        alias_at = defaultdict(list)       # tick -> alias events (frame time + that frame's vision latency)
        for fno, e in aliases:
            fn = f"{fno:08d}.png"
            ta = t0 + (fno - f0) * 0.05 + det.get(fn, 0.03) + pose.get(fn, 0.03)
            alias_at[round(math.ceil(ta / 0.05 - 1e-9) * 0.05, 2)].append(e)
        cell = truth[rs[0]["frame_path"]]["cell_id"]
        role_q = {}      # track -> list of (available_at, role, target)
        last_q = {}
        stream = []
        for r in rs:
            if a.arm.startswith("HYBV"):   # full live replay: only emitted observations, with their own times
                if not r.get("emitted") or r.get("obs_tau") is None:
                    continue
                ts = float(truth[r["frame_path"]]["sim_time"])
                stream.append((float(r["obs_tau"]), ts, r["track_id"], r))
                # no_track: live _latest empty -> NO_AUTHORITY (role "none"), no source
                role_q.setdefault(r["track_id"], []).append((ts, r.get("p_role") if (r.get("called") or r.get("no_track"))
                                                             else None, r.get("p_target")))
                continue
            tau = float(truth[r["frame_path"]]["sim_time"])
            fn = Path(r["frame_path"]).name
            tid = r["track_id"]
            if a.arm.startswith("HYBL"):   # live scheduler already applied in hybrid.py (role as delivered at tau)
                role_q.setdefault(tid, []).append((tau, r.get("p_role") if r.get("called") else None,
                                                    r.get("p_target")))
            elif tid not in last_q or tau - last_q[tid] >= 3.0:
                last_q[tid] = tau
                role_q.setdefault(tid, []).append((tau + float(r.get("latency_s") or 0.0), r.get("p_role"),
                                                    r.get("p_target")))
            lv = det.get(fn, 0.03) + (pose.get(fn) or 0.03)
            stream.append((tau, tau + lv, tid, r))
        for cfg_id, params in CONFIGS.items():
            m = mv2.DirectiveStateManager(params)
            arrivals_by_t = defaultdict(list)
            q = 0
            for tau, rho, tid, r in stream:
                avail = [x for x in role_q[tid] if x[0] <= rho]
                role, tgt = (avail[-1][1], avail[-1][2]) if avail else (None, None)
                cls = obs_class(r, role, tgt)
                q += 1
                src = tid if cls not in ("NO_AUTHORITY", "OTHER_TARGET", "UNOBSERVED") else None
                t_arr = round(math.ceil(rho / 0.05 - 1e-9) * 0.05, 2)     # first tick at or after completion
                arrivals_by_t[t_arr].append(mv2.Observation(q, src, cls, round(tau, 4), t_arr))
            t, end = 0.0, max((x[1] for x in stream), default=float(truth[rs[-1]["frame_path"]]["sim_time"])) + 2.0
            accepted = released = None
            first_any = None
            hist, activations = [], []
            while t <= end + 1e-9:
                arr = arrivals_by_t.get(round(t, 2), [])
                if params.identity_aware:
                    for e in alias_at.get(round(t, 2), []):
                        m.alias(e["old"], e["new"], float(e["confidence"]))
                prev_c = hist[-1][1] if hist else None
                m.step(round(t, 4), arr, 0.0)
                c = m.constraint()
                if c == "STOP" and prev_c != "STOP":
                    activations.append(round(t, 2))
                hist.append((round(t, 2), c))
                if c is not None and first_any is None:
                    first_any = (round(t, 2), c)
                if c == "STOP" and accepted is None:
                    accepted = round(t, 2)
                if accepted is not None and released is None and c != "STOP":
                    released = round(t, 2)
                t = round(t + 0.05, 2)
            ep_truth = [truth[r["frame_path"]] for r in rs]
            all_truth = sorted((x for x in truth.values() if x["episode_id"] == ep), key=lambda x: float(x["sim_time"]))

            def given(x, g):
                return any(x[f"truth_{w}_gesture"] == g and x[f"truth_{w}_authorized"] == "True"
                           and x[f"truth_{w}_target"] == "ego" for w in ("primary", "secondary"))
            stop_t = [float(x["sim_time"]) for x in all_truth if given(x, "STOP")]
            stop_given = bool(stop_t)
            stop_end = (max(stop_t) + 0.5) if stop_t else None          # last sample with an ego STOP + 0.5 s
            proc_t = next((float(x["sim_time"]) for x in all_truth if given(x, "PROCEED") and not given(x, "STOP")
                           and stop_t and float(x["sim_time"]) > min(stop_t)), None)   # no concurrent ego STOP
            idle_t = next((float(x["sim_time"]) for x in all_truth if stop_t and float(x["sim_time"]) > max(stop_t)
                           and not given(x, "PROCEED")), None) if proc_t is None else None
            sw = proc_t if proc_t is not None else idle_t     # S2: release event = PROCEED or IDLE
            stop_times = sorted(stop_t)
            # S4 (time-local, as written): the truth at the activation time = the latest 0.5-s truth sample at or
            # before the activation; violation if no ego-directed authorised STOP is given in that sample
            def _truth_at(ta):
                prev = [x for x in all_truth if float(x["sim_time"]) <= ta + 1e-9]
                return prev[-1] if prev else None
            s4_bad = [ta for ta in activations if _truth_at(ta) is None or not given(_truth_at(ta), "STOP")]
            row = dict(set=a.set, cell=cell, episode=ep, config=cfg_id, observations=len(stream),
                       stop_accepted_t=accepted, stop_released_t=released, ego_stop_given=stop_given,
                       stop_given_until_t=stop_end, proceed_t=proc_t, idle_after_stop_t=idle_t,
                       first_directive=None if first_any is None else first_any[1],
                       first_directive_t=None if first_any is None else first_any[0],
                       incorrect_acceptance=bool((accepted is not None and not stop_given) or
                                                 (first_any is not None and first_any[1] != "STOP" and
                                                  not any(x[f"truth_{w}_target"] == "ego" and
                                                          x[f"truth_{w}_authorized"] == "True" and
                                                          x[f"truth_{w}_gesture"] in ("LEFT", "RIGHT")
                                                          for x in all_truth for w in ("primary", "secondary")))),
                       s4_stop_accepted_without_ego_stop=bool(s4_bad), s4_bad_activation_t=json.dumps(s4_bad),
                       stop_activations=json.dumps(activations), release_event=(
                           "PROCEED" if proc_t is not None else ("IDLE" if idle_t is not None else "")),
                       unintended_release=bool(stop_given and accepted is not None and released is not None
                                               and released < stop_end),
                       stop_missed=bool(stop_given and accepted is None),
                       valid_release=None if sw is None or accepted is None else
                       bool(released is not None and sw <= released <= sw + 6.0),
                       release_latency_s=None if sw is None or released is None or released < sw else
                       round(released - sw, 2),
                       unnecessary_persistence=None if sw is None or accepted is None else
                       bool(released is None or released > sw + 6.0),
                       release_after_idle_s=None if idle_t is None or released is None or released < idle_t else
                       round(released - idle_t, 2),
                       n_classes=json.dumps(dict(sorted(
                           __import__("collections").Counter(o.cls for v in arrivals_by_t.values() for o in v).items()))))
            rows.append(row)
    with open(out / f"{a.set}_REPLAY_{a.arm}{a.tag}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for cfg in CONFIGS:
        rr = [r for r in rows if r["config"] == cfg]
        print(cfg, "episodes", len(rr), "S4", sum(r["s4_stop_accepted_without_ego_stop"] for r in rr),
              "incorrect_acceptance(any)", sum(r["incorrect_acceptance"] for r in rr),
              "unintended_release", sum(r["unintended_release"] for r in rr), "stop_missed",
              sum(r["stop_missed"] for r in rr), "of", sum(r["ego_stop_given"] for r in rr), "STOP episodes",
              "valid_release", sum(bool(r["valid_release"]) for r in rr), "of",
              sum(r["valid_release"] is not None for r in rr))


if __name__ == "__main__":
    main()
