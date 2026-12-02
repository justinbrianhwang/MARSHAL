"""Hybrid recogniser HYB: learned pose-temporal gesture (local) + authority role and target from the temporal-crop VLM.

    <python with sklearn> c2_stage2/recog/hybrid.py --dev DEV-2[:capture_root:pose_dir] ... --eval SET:capture_root:pose_dir \
        --vlm-raw c2_stage2/recog/raw --out c2_stage2/recog/hyb

Gesture model: gradient-boosted trees on the 1-s pose-window features of gesture_temporal.window_features, trained on
the development sets (labels = configured physical gesture of the matched director, from the scoring-only
projections; 'NONE' before onset / idle). Development-set predictions are OUT-OF-FOLD (4 folds by episode index), the
evaluation sets use the model trained on all development data. Scoring labels are never used at prediction time.

Fusion per (sampled frame, tracked person), using only recogniser outputs:
  role  = TC6 person_role of the same box (IoU >= 0.5), target = TC6 directed_at_this_car
  if role not authority -> NONE ; if target == "no" -> NONE (OTHER_TARGET)
  gesture STOP / PROCEED -> STOP / PROCEED ; DETOUR_* -> OTHER (turn) ; NONE -> NONE
  box height < h_min (pose unreliable) -> ABSTAIN (no gesture claim from a distant person)
Arms: HYB (TC6 role), HYBS (S8 role), HYBA (both must say authority; target "no" if either says no), HYBF (HYBA +
far fallback to the TC6 directive below h_min), HYBT (causal TRACK-level majority over every S8/TC6 role+target reply
of the same track up to the current frame), HYBTF (HYBT + far fallback), HYBL (the LIVE schedule of
recognition_channel track_majority: role queries per track when first seen and every >= 3 s, S8 and TC6 run
sequentially on one serial worker per episode, votes usable only after measured completion incl. queue wait).
Records are written in the stage-1 record format so the unchanged stage-1 scorer can score them (arm "HYB").
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gesture_temporal as g  # noqa: E402

KEYS = ["h", "valid", "sdx", "sdy", "ext", "ext_sd", "ext_y", "rise", "fwd"]
AUTH = {"traffic_police_officer", "flagger"}
H_MIN = 60.0
FRAME_DT = 0.05          # dash camera at 20 Hz; frame file name = sensor frame number
ROLE_PERIOD = 3.0        # live role query period per track (recognition_channel role_period_s)
# live configurations replayed: (role query period s, parallel role workers, last-K queries in the vote; 0 = all)
# + parallel S8/TC6 calls (service time = slower reply)
LIVE_GRID = ([(p, w, k, False) for p in (3.0, 1.5) for w in (1, 2) for k in (0, 2, 1)] +
             [(p, w, k, True) for p in (3.0, 1.5, 0.5) for w in (4, 8) for k in (0, 2, 1)])


def X_of(f):
    return [f.get(k, np.nan) for k in KEYS]


def track_features(pose_jsonl, window_frames=20):
    """{frame_file: {track_id: (features, box)}} from the image-derived pose file."""
    out, hist = {}, {}
    for line in open(pose_jsonl, encoding="utf-8"):
        r = json.loads(line)
        cur = {}
        for t in r["tracks"]:
            h = hist.setdefault(t["track_id"], [])
            h.append((r["i"], t["pose"], t["box"]))
            while h and h[0][0] <= r["i"] - window_frames:
                h.pop(0)
            cur[t["track_id"]] = (g.window_features(h), t["box"], t["score"])
        out[r["frame_file"]] = cur
    return out


def train(samples_list):
    from sklearn.ensemble import HistGradientBoostingClassifier
    S = [s for s in samples_list if s[1] in ("STOP", "PROCEED", "DETOUR_RIGHT", "DETOUR_LEFT", "NONE")]
    X = np.array([X_of(s[0]) for s in S], float)
    y = np.array([s[1] for s in S])
    return HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, class_weight="balanced",
                                          random_state=0).fit(X, y)


def fold_of(ep):
    return int(ep.split("_")[-2]) % 4


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", nargs="+", required=True, help="SET:capture_root:pose_dir")
    ap.add_argument("--eval", nargs="*", default=[], help="SET:capture_root:pose_dir")
    ap.add_argument("--vlm-raw", required=True)
    ap.add_argument("--s8m-raw", nargs="*", default=[], help="folders holding <set>_S8M_qwen25.jsonl (role variants)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--h-min", type=float, default=H_MIN, help="pose-reliability height (px), chosen on dev sets")
    a = ap.parse_args()
    h_min = a.h_min
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    dev = [x.split("|") for x in a.dev]
    ev = [x.split("|") for x in a.eval]
    samples = {}
    for name, cap, pose in dev:
        samples[name] = g.samples(pose, Path(cap) / name)
    allS = [s for v in samples.values() for s in v]
    full = train(allS)
    pickle.dump({"model": full, "keys": KEYS, "h_min": h_min}, open(out / "gesture_model.pkl", "wb"))
    folds = {k: train([s for s in allS if fold_of(s[3]) != k]) for k in range(4)}
    for name, cap, pose, is_dev in [(n, c, p, True) for n, c, p in dev] + [(n, c, p, False) for n, c, p in ev]:
        vlm = defaultdict(list)
        for line in open(Path(a.vlm_raw) / f"{name}_TC6_qwen25.jsonl", encoding="utf-8"):
            r = json.loads(line)
            if r.get("status") == "ok":
                vlm[r["frame_path"]].append(r)
        s8m = defaultdict(list)
        for d in a.s8m_raw:
            f8 = Path(d) / f"{name}_S8M_qwen25.jsonl"
            if f8.exists():
                for line in open(f8, encoding="utf-8"):
                    r = json.loads(line)
                    if r.get("status") == "ok":
                        s8m[r["frame_path"]].append(r)
        feats_cache = {}
        ep_first = {}
        qlog = []
        recs = []
        votes = defaultdict(list)          # (episode, track) -> causal list of (authority?, target_no?) replies
        # HYBL (live schedule): per episode one serial role worker; per track a query when first seen and every
        # >= ROLE_PERIOD s; S8 then TC6 sequentially; votes usable only after the measured completion time.
        lq_last, lq_free, lq_done = {}, {}, defaultdict(list)   # (ep,tid)->tau ; ep->worker free ; (ep,tid)->[(t_done, votes)]
        for fp in sorted(vlm):
            ep = Path(fp).parents[1].name
            if ep not in feats_cache:
                feats_cache[ep] = track_features(Path(pose) / f"{ep}.jsonl")
            tf = feats_cache[ep].get(Path(fp).name, {})
            model = folds[fold_of(ep)] if is_dev else full
            cur = sorted([(tid, v) for tid, v in tf.items() if v[2] >= 0.5],
                         key=lambda kv: -(kv[1][1][2] - kv[1][1][0]) * (kv[1][1][3] - kv[1][1][1]))[:3]
            for bi, (tid, (f, box, score)) in enumerate(cur):
                vr = max(vlm[fp], key=lambda r: g._iou(r["det_box"] or [0, 0, 0, 0], box))
                if g._iou(vr["det_box"] or [0, 0, 0, 0], box) < 0.5:
                    vr = None
                if f.get("h", 0) < h_min or "sdx" not in f:
                    gest = "UNRELIABLE"
                else:
                    gest = str(model.predict(np.array([X_of(f)], float))[0])
                sr = None
                if s8m.get(fp):
                    sr = max(s8m[fp], key=lambda r: g._iou(r["det_box"] or [0, 0, 0, 0], box))
                    if g._iou(sr["det_box"] or [0, 0, 0, 0], box) < 0.5:
                        sr = None
                variants = [("HYB", vr, (vr or {}).get("p_role", ""), (vr or {}).get("p_target", ""))]
                if s8m:
                    variants.append(("HYBS", sr, (sr or {}).get("p_role", ""), (sr or {}).get("p_target", "")))
                    both = "traffic_police_officer" if ((vr or {}).get("p_role") in AUTH and (sr or {}).get("p_role") in AUTH)                         else ((sr or {}).get("p_role") if (sr or {}).get("p_role") not in AUTH else (vr or {}).get("p_role", ""))
                    tg = "no" if "no" in ((vr or {}).get("p_target"), (sr or {}).get("p_target")) else (vr or {}).get("p_target", "")
                    variants.append(("HYBA", vr if (vr and sr) else None, both, tg))
                    variants.append(("HYBF", vr if (vr and sr) else None, both, tg))
                if s8m:     # HYBL*: live scheduler replay (see above); one arm per live configuration
                    tau = (int(Path(fp).stem) - ep_first.setdefault(ep, int(Path(fp).stem))) * FRAME_DT
                    for cfg in LIVE_GRID:
                        per, nw, kq, par = cfg
                        key = (cfg, ep, tid)
                        if (key not in lq_last or tau - lq_last[key] >= per) and vr is not None and sr is not None:
                            lq_last[key] = tau
                            free = lq_free.setdefault((cfg, ep), [0.0] * nw)
                            j = min(range(nw), key=lambda i: free[i])
                            start = max(tau, free[j])
                            l8, lt = float(sr.get("latency_s") or 0.0), float(vr.get("latency_s") or 0.0)
                            done = start + (max(l8, lt) if par else l8 + lt)   # S8 and TC6 in parallel or in sequence
                            free[j] = done
                            qlog.append(dict(set=name, config=f"P{per:g}_W{nw}_K{kq}{'_PAR' if par else ''}", episode=ep,
                                             track=tid, tau_query=round(tau, 3), done=round(done, 3),
                                             role_latency_incl_queue_s=round(done - tau, 3),
                                             queue_wait_s=round(start - tau, 3)))
                            lq_done[key].append((done, [(rr.get("p_role") in AUTH, rr.get("p_target") == "no")
                                                        for rr in (sr, vr) if rr.get("p_role")]))
                        ready = sorted((d for d in lq_done[key] if d[0] <= tau + 1e-9), key=lambda d: d[0])
                        if kq:
                            ready = ready[-kq:]
                        lv = [x for _, vs in ready for x in vs]
                        l_role = ("traffic_police_officer" if 2 * sum(x[0] for x in lv) > len(lv) else "civilian") if lv else ""
                        l_tgt = ("no" if 2 * sum(x[1] for x in lv) > len(lv) else "yes") if lv else ""
                        arm_name = "HYBL" if cfg == (3.0, 1, 0, False) else f"HYBL_P{per:g}_W{nw}_K{kq}{'_PAR' if par else ''}"
                        variants.append((arm_name, (vr or sr) if lv else None, l_role, l_tgt))
                if s8m:     # HYBT / HYBTF: causal track-level majority over every role/target reply of this track so far
                    for rr in (vr, sr):
                        if rr is not None and rr.get("p_role"):
                            votes[(ep, tid)].append((rr.get("p_role") in AUTH, rr.get("p_target") == "no"))
                    v = votes[(ep, tid)]
                    t_role = ("traffic_police_officer" if sum(x[0] for x in v) * 2 > len(v) else "civilian") if v else ""
                    t_tgt = ("no" if sum(x[1] for x in v) * 2 > len(v) else "yes") if v else ""
                    t_src = (vr or sr) if v else None
                    variants.append(("HYBT", t_src, t_role, t_tgt))
                    variants.append(("HYBTF", t_src, t_role, t_tgt))
                for arm, src, role, tgt in variants:
                    far = arm in ("HYBF", "HYBTF") and gest == "UNRELIABLE" and src is not None
                    if far:   # distant person: the temporal-crop VLM's own STOP/PROCEED reading is used
                        gf = (vr or {}).get("p_directive") if vr else None
                    if src is None:
                        d = "ABSTAIN"
                    elif role not in AUTH:
                        d = "NONE"
                    elif tgt == "no":
                        d = "NONE"
                    elif far:
                        d = gf if gf in ("STOP", "PROCEED", "NONE") else "ABSTAIN"
                    elif gest == "UNRELIABLE":
                        d = "ABSTAIN"
                    else:
                        d = {"STOP": "STOP", "PROCEED": "PROCEED", "NONE": "NONE"}.get(gest, "OTHER")
                    recs.append(dict(model="qwen25", seed=0, arm=arm, frame_path=fp, box_index=bi, n_boxes=len(cur), track_id=tid,
                                     det_box=box, det_score=score, status="ok", called=src is not None,
                                     latency_s=(src or {}).get("latency_s"), p_role=role, p_target=tgt,
                                     p_pose=gest, p_meaning=gest.lower(), p_directive=d, gesture_pred=gest,
                                     pose_h=round(f.get("h", 0), 1), cv="out_of_fold" if is_dev else "trained_on_dev"))
        for arm in sorted({r["arm"] for r in recs}):
            with open(out / f"{name}_{arm}_qwen25.jsonl", "w", encoding="utf-8") as fh:
                for r in recs:
                    if r["arm"] == arm:
                        fh.write(json.dumps(r) + "\n")
        if qlog:
            import csv as _csv
            with open(out / f"{name}_LIVE_ROLE_QUERIES.csv", "w", newline="", encoding="utf-8") as fh:
                w = _csv.DictWriter(fh, fieldnames=list(qlog[0]))
                w.writeheader()
                w.writerows(qlog)
        print(name, len(recs), "records")


if __name__ == "__main__":
    main()
