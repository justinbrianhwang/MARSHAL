"""Full live-channel replay (vision queue + role scheduler + failure policy) on saved development / pilot data.

    <python with sklearn> c2_stage2/recog/live_replay.py --set DEV-3 --cap <capture root> --truth <frame manifest> \
        --pose <pose dir> --det <dense det dir> --vlm-raw c2_stage2/recog/raw --s8m-raw <dir> [<dir>] \
        --model c2_stage2/recog/frozen/gesture_model.pkl --out <dir>

Reproduces recognition_channel.py (stage 2, version-3 live design) on recorded frames, in simulated time:
  vision  one worker, one-slot frame queue: the step loop offers the current frame (20 Hz) only when the slot is
          empty; the worker takes it as soon as it is free and is busy for the frame's measured detector time plus
          the pose time of the (at most three largest) tracked persons. Frames offered while the slot is full are
          dropped. Gesture histories (1 s), track first-seen times and role-query triggers use processed frames
          only; results are usable at completion time.
  role    per track: a query when first processed and every >= P s; queued to W workers; the single-frame (S8) and
          temporal-crop (TC6) replies of the nearest recorded sample of that track (<= 0.5 s earlier, IoU >= 0.5) are
          (nearest recorded sample within +-0.5 s) used with their measured latencies, run in parallel (service = slower) or in sequence (sum).
  failure a query whose two replies are not both status ok adds no vote (it still occupies its worker for the
          measured time); a track's role expires when its last successful query completed > ROLE_MAX_AGE s ago.
  vote    strict majority over all (K=0) or the last K successful queries; authority if > half of the role
          replies are authority, target "no" if > half say no.
  emit    every 0.5 s (the recorded sample grid), one observation per track whose latest processed frame is <= 1 s
          old: gesture of that frame, role as delivered now; record carries obs_tau / vision_done (capture time of the
          processed frame and its completion) for the state replay.
          If no person has been processed yet (live `_latest` empty) one NO_AUTHORITY observation without source.
  missing a query without a recorded reply pair is charged the median service time over all recorded pairs of the
          set (per call mode) and gives no votes.
Approximations (reported): live re-runs the tracker on processed frames only, the replay uses the dense track ids;
live queries at processed frames, the replay uses the recorded replies (content only; timing from the query) of
the nearest recorded 0.5-s sample within +-0.5 s (or earlier only, --lookup-backward-only);
processing times are the offline measurements.
Output per configuration: <SET>_HYBV_<cfg>_qwen25.jsonl (stage-1 record format) + <SET>_HYBV_ROLE_QUERIES.csv +
<SET>_HYBV_VISION.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import pickle
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gesture_temporal as g  # noqa: E402

AUTH = {"traffic_police_officer", "flagger"}
KEYS = ["h", "valid", "sdx", "sdy", "ext", "ext_sd", "ext_y", "rise", "fwd"]
DT, EMIT, WINDOW, STALE, ROLE_MAX_AGE = 0.05, 0.5, 1.0, 1.0, 9.0
LOOKUP_FORWARD = "--lookup-backward-only" not in sys.argv   # reply content of the nearest sample within +-0.5 s
GRID = [(p, w, k, par) for p in (3.0, 1.5, 0.5) for w in (1, 2, 4, 8) for k in (0, 2, 1) for par in (False, True)]


def tick(t):
    return math.ceil(t / DT - 1e-9) * DT


def cfg_name(c):
    p, w, k, par = c
    return f"P{p:g}_W{w}_K{k}_{'PAR' if par else 'SEQ'}"


def top3(tracks):
    return sorted(tracks, key=lambda t: -(t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]))[:3]


def load_vlm(dirs, set_name, arm):
    out = defaultdict(list)
    for d in dirs:
        f = Path(d) / f"{set_name}_{arm}_qwen25.jsonl"
        if f.exists():
            for line in open(f, encoding="utf-8"):
                r = json.loads(line)
                out[r["frame_path"]].append(r)
    return out


def best(recs, box):
    """recorded reply for this person box: the successful record (re-run after a failure) if one exists, plus the
    failed attempts recorded for the same box (they cost service time as live retries do)."""
    if not recs:
        return None, []
    near = [r for r in recs if g._iou(r.get("det_box") or [0, 0, 0, 0], box) >= 0.5]
    if not near:
        return None, []
    ok = [r for r in near if r.get("status") == "ok"]
    pick = max(ok or near, key=lambda r: g._iou(r.get("det_box") or [0, 0, 0, 0], box))
    fails = [r for r in near if r.get("status") != "ok"
             and g._iou(r.get("det_box") or [0, 0, 0, 0], pick.get("det_box") or [0, 0, 0, 0]) >= 0.9]
    return pick, fails


def service_s8(rec, fails):
    """live single-frame call: failed attempts (measured) with backoff 2**k s, then the successful call."""
    return sum(float(f.get("latency_s") or 0) + 2 ** k for k, f in enumerate(fails[:3])) + float(rec.get("latency_s") or 0)


def service_tc6(rec):
    """live temporal call (call_retry): attempts-1 failed attempts (duration taken as the final call's) with backoff
    4*(k+1) s, then the final call."""
    n = int(rec.get("attempts") or 1)
    lat = float(rec.get("latency_s") or 0)
    return lat * n + sum(4 * (k + 1) for k in range(n - 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    ap.add_argument("--cap", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--pose", required=True)
    ap.add_argument("--det", required=True)
    ap.add_argument("--vlm-raw", required=True)
    ap.add_argument("--s8m-raw", nargs="+", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--configs", nargs="*", default=None, help="subset of config names (default: full grid)")
    ap.add_argument("--lookup-backward-only", action="store_true", help="replies only from samples <= query time")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    gm = pickle.load(open(a.model, "rb"))
    model, h_min = gm["model"], float(gm["h_min"])
    grid = [c for c in GRID if a.configs is None or cfg_name(c) in a.configs]
    tc6 = load_vlm([a.vlm_raw], a.set, "TC6")
    s8m = load_vlm(a.s8m_raw, a.set, "S8M")
    truth = defaultdict(list)
    for r in csv.DictReader(open(a.truth, encoding="utf-8")):
        truth[r["episode_id"]].append(r)
    recs = defaultdict(list)
    qlog, vlog = [], []
    def prep(ep, samples):
        pj = Path(a.pose) / f"{ep}.jsonl"
        if not pj.exists():
            return None
        samples.sort(key=lambda r: float(r["sim_time"]))
        det_lat = {r["frame_file"]: float(r["det_latency_s"] or 0) for r in
                   csv.DictReader(open(Path(a.det) / f"{ep}.csv", encoding="utf-8"))}
        frames = [json.loads(l) for l in open(pj, encoding="utf-8")]
        f0 = int(Path(frames[0]["frame_file"]).stem)
        s0 = samples[0]
        off = float(s0["sim_time"]) - (int(Path(s0["frame_path"]).stem) - f0) * DT   # relative -> sim time
        by_file = {fr["frame_file"]: fr for fr in frames}
        # ---------------- vision worker (one slot)
        slot, busy_until, processed = None, -1.0, []
        def start(t_now):
            nonlocal slot, busy_until
            st = max(busy_until, slot[0])
            trk = top3(slot[1]["tracks"])
            proc = det_lat.get(slot[1]["frame_file"], 0.03) + sum(float(x.get("pose_latency_s") or 0) for x in trk)
            busy_until = st + proc
            processed.append((slot[0], busy_until, slot[1], trk))
            slot = None
        for fr in frames:          # each 20-Hz frame is offered exactly once
            t = (int(Path(fr["frame_file"]).stem) - f0) * DT
            if slot is not None and busy_until <= t + 1e-9:     # worker became free since the last tick
                start(t)
            if slot is None:                                    # step(): offer the current frame if the slot is empty
                slot = (t, fr)
            if busy_until <= t + 1e-9:                          # an idle worker takes it at once
                start(t)
        vlog.append(dict(set=a.set, episode=ep, frames=len(frames), processed=len(processed),
                         processed_frac=round(len(processed) / max(1, len(frames)), 3)))
        # gesture per processed frame and track
        hist, gest = {}, []            # gest: (tau, done, tid, g, box)
        for tau, done, fr, trk in processed:
            for t_ in trk:
                h = hist.setdefault(t_["track_id"], [])
                h.append((tau, t_["pose"], t_["box"]))
                while h and h[0][0] < tau - WINDOW - 1e-9:
                    h.pop(0)
                f = g.window_features([(i, p, b) for i, p, b in h])
                gg = "UNRELIABLE" if f.get("h", 0) < h_min or "sdx" not in f else str(
                    model.predict(np.array([[f.get(k, np.nan) for k in KEYS]], float))[0])
                gest.append((tau, done, t_["track_id"], gg, t_["box"], round(f.get("h", 0), 1)))
        sample_files = [(int(Path(s["frame_path"]).stem), s["frame_path"]) for s in samples]

        def reply_pair(tid, tau):
            """recorded S8 + TC6 replies of the nearest recorded sample <= 0.5 s before tau for this track."""
            fno = f0 + int(round(tau / DT))
            lo = fno - int(round(0.5 / DT))
            hi = fno + (int(round(0.5 / DT)) if LOOKUP_FORWARD else 0)
            cand = [(abs(n - fno), -n, fp) for n, fp in sample_files if lo <= n <= hi]
            if not cand:
                return None, None
            _, _, fp = min(cand)          # nearest recorded sample (earlier one on ties)
            tb = next((t_["box"] for t_ in by_file.get(Path(fp).name, {}).get("tracks", []) if t_["track_id"] == tid),
                      None)
            if tb is None:
                return None, None
            sr, sf = best(s8m.get(fp), tb)
            vr, _ = best(tc6.get(fp), tb)
            if sr is not None:
                sr = dict(sr, _service=service_s8(sr, sf))
            if vr is not None:
                vr = dict(vr, _service=service_tc6(vr))
            return sr, vr
        pairs = []
        for n_, fp_ in sample_files:
            for t_ in top3(by_file.get(Path(fp_).name, {}).get("tracks", [])):
                sr_, vr_ = reply_pair(t_["track_id"], (n_ - f0) * DT)
                if sr_ and vr_:
                    pairs.append((sr_["_service"], vr_["_service"]))
        return dict(samples=samples, f0=f0, off=off, by_file=by_file, gest=gest, reply_pair=reply_pair, pairs=pairs)

    preps = {ep: prep(ep, samples) for ep, samples in sorted(truth.items())}
    preps = {k: v for k, v in preps.items() if v is not None}
    # service time charged to a query without a recorded reply pair: median measured service over ALL recorded pairs
    # of this set (population: every top-3 track at every recorded sample with both replies), per call mode
    allp = [x for v in preps.values() for x in v["pairs"]]
    miss = {True: float(np.median([max(x) for x in allp])), False: float(np.median([sum(x) for x in allp]))}
    for ep, P in preps.items():
        samples, f0, off, by_file, gest, reply_pair = (P["samples"], P["f0"], P["off"], P["by_file"], P["gest"],
                                                       P["reply_pair"])
        for cfg in grid:
            per, nw, kq, par = cfg
            name = cfg_name(cfg)
            asked, free, done_q = {}, [0.0] * nw, defaultdict(list)    # tid -> [(t_done, ok, votes)]
            for tau, done, tid, gg, box, hh in gest:
                if tid not in asked or tau - asked[tid] >= per - 1e-9:
                    asked[tid] = tau
                    sr, vr = reply_pair(tid, tau)
                    j = min(range(nw), key=lambda i: free[i])
                    st = max(done, free[j])
                    if sr and vr:
                        l8, lt = sr["_service"], vr["_service"]
                        svc = max(l8, lt) if par else l8 + lt
                    else:   # no recorded reply pair: the live query still runs; median service, no votes
                        svc = miss[par]
                    fin = st + svc
                    free[j] = fin
                    ok = bool(sr and vr and sr.get("status") == "ok" and vr.get("status") == "ok"
                              and sr.get("p_role") and vr.get("p_role"))
                    votes = [(rr.get("p_role") in AUTH, rr.get("p_target") == "no") for rr in (sr, vr)] if ok else []
                    done_q[tid].append((fin, ok, votes))
                    qlog.append(dict(set=a.set, config=name, episode=ep, track=tid, tau_query=round(tau + off, 3),
                                     enqueue=round(done + off, 3), done=round(fin + off, 3),
                                     role_latency_incl_queue_s=round(fin - done, 3), queue_wait_s=round(st - done, 3),
                                     service_s=round(svc, 3), ok=ok, reply_available=bool(sr and vr)))
            # emissions on the sample grid
            g_by_tid = defaultdict(list)
            for row in gest:
                g_by_tid[row[2]].append(row)
            for s in samples:      # live: every track in _latest whose processed capture is <= 1 s old
                fp = s["frame_path"]
                ts = (int(Path(fp).stem) - f0) * DT
                emitted = []
                for tid, rows_ in g_by_tid.items():
                    lat = [x for x in rows_ if x[1] <= ts + 1e-9]
                    if lat and ts - lat[-1][0] <= STALE + 1e-9:
                        emitted.append((tid, lat[-1]))
                if not any(x[1] <= ts + 1e-9 for rows_ in g_by_tid.values() for x in rows_):
                    # live: _latest empty (no person processed yet) -> one NO_AUTHORITY observation, no source
                    recs[name].append(dict(model="qwen25", seed=0, arm=f"HYBV_{name}", frame_path=fp, box_index=0,
                                           n_boxes=0, track_id=None, det_box=None, det_score=None, status="ok",
                                           called=False, latency_s=None, p_role="none", p_target="", p_pose="NONE",
                                           p_meaning="none", p_directive="NONE", gesture_pred="NONE",
                                           obs_tau=round(ts + off, 3), vision_done=round(ts + off, 3), emitted=True,
                                           no_track=True, cv="live_replay"))
                    continue
                cur_box = {t_["track_id"]: t_["box"] for t_ in (by_file.get(Path(fp).name) or {}).get("tracks", [])}
                for bi, (tid, lat) in enumerate(emitted):
                    # usable at the first simulation tick after completion (live), expiry measured from that tick
                    succ = sorted((q for q in done_q.get(tid, []) if tick(q[0]) <= ts + 1e-9 and q[1]),
                                  key=lambda q: q[0])
                    alive = bool(succ) and ts - tick(succ[-1][0]) <= ROLE_MAX_AGE + 1e-9
                    if kq:
                        succ = succ[-kq:]
                    vv = [v for q in succ for v in q[2]] if alive else []
                    role = ("traffic_police_officer" if 2 * sum(v[0] for v in vv) > len(vv) else "civilian") if vv else ""
                    tgt = ("no" if 2 * sum(v[1] for v in vv) > len(vv) else "yes") if vv else ""
                    gg = lat[3]
                    if not vv:
                        d = "ABSTAIN"
                    elif role not in AUTH or tgt == "no":
                        d = "NONE"
                    elif gg == "UNRELIABLE":
                        d = "ABSTAIN"
                    else:
                        d = {"STOP": "STOP", "PROCEED": "PROCEED", "NONE": "NONE"}.get(gg, "OTHER")
                    recs[name].append(dict(model="qwen25", seed=0, arm=f"HYBV_{name}", frame_path=fp, box_index=bi,
                                           n_boxes=len(emitted), track_id=tid,
                                           # scoring association only: the same track's box at this sample
                                           det_box=cur_box.get(tid, lat[4]), box_is_current=tid in cur_box,
                                           det_score=None, status="ok", called=bool(vv),
                                           latency_s=None, p_role=role, p_target=tgt, p_pose=gg,
                                           p_meaning=gg.lower(), p_directive=d, gesture_pred=gg,
                                           obs_tau=round(lat[0] + off, 3), vision_done=round(lat[1] + off, 3),
                                           emitted=True, cv="live_replay"))
    for name, rr in recs.items():
        with open(out / f"{a.set}_HYBV_{name}_qwen25.jsonl", "w", encoding="utf-8") as fh:
            for r in rr:
                fh.write(json.dumps(r) + "\n")
    for fn, rows in ((f"{a.set}_HYBV_ROLE_QUERIES.csv", qlog), (f"{a.set}_HYBV_VISION.csv", vlog)):
        if rows:
            with open(out / fn, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
    print(a.set, len(recs), "configs", sum(len(v) for v in recs.values()), "records;",
          "processed frame fraction", round(sum(v["processed"] for v in vlog) / max(1, sum(v["frames"] for v in vlog)), 3))


if __name__ == "__main__":
    main()
