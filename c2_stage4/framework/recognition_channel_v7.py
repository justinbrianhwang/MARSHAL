"""Stage-4 observed directive source v7 = the frozen Stage-3 v6 channel + long-range recognition.

Non-privileged, like v6: inputs are the ego dash-camera frames (`image`, `image_sim_timestamp`) and the ego speed; the
officer reference offered by the runner is ignored. Everything v6 does is inherited unchanged (asynchronous vision
worker with latest-frame scheduling, bounded hosted-call queue, near-range pose gesture >= h_min px, pose-based
association, manager v3, LOST handling, timing logs). Additions (each behind a config switch, all logged):

  ms_detect        the person detector also runs on the 2x-upscaled central image region (far persons sit there); its
                   boxes are merged with the full-frame boxes (IoU > 0.5 duplicates dropped).
  net_model        lightweight temporal classifier (c2_stage4/recog/gesture_net.py) on 4 native-resolution crops of the
                   SAME track at 0.25-s spacing (crop side = 2.2 x box height, resized to 64 px): gesture
                   {STOP, PROCEED, NONE, OTHER}, role {AUTH, NONAUTH}, orientation {FACING, TURNED}. Runs locally in the
                   vision worker for every track (all sizes); outputs are logged per frame (`net` records).
  far fusion       for a track whose pose gesture is not usable (below h_min px or inconsistent), over the net outputs
                   of the last `net_window_s`:
                     contested  = the hosted-call role majority is civilian -> precautionary SLOW only, never a
                                  directive (REV1-4: no override by the net role head). The hosted call is not used
                                  as positive addressee evidence either: on the facing officer it answers civilian in
                                  52/86 and to_this_car=no in 77/86 replies below 50 px (Stage-3 + Stage-4 gs_stop).
                     authority  = hosted-call role majority True, or mean p_AUTH >= th_auth; else NO_AUTHORITY
                     turned     = mean p_FACING <= 1 - th_face  -> no directive, no precaution (addressed elsewhere;
                                  RETARGET stays a near-range pose decision)
                     STOP       = mean p_FACING >= th_face, mean p_STOP >= th_gesture and STOP is the per-frame argmax
                                  in >= net_need of the last net_k outputs -> ONE STOP per emission period ("net"),
                                  ONLY with a hosted-call role majority True (REV2-3: below 80 px the role head passes
                                  15/67 validation civilians, 13/67 even at 0.9); with p_AUTH alone the same reading
                                  gives precautionary SLOW ("far_stop_authority_unconfirmed")
                     PROCEED    = the same test for PROCEED: NOT emitted (REV1-1: a far reading never releases or
                                  pre-empts a STOP); the track is only marked resolved, which ends its precaution
                     otherwise  (authority, gesture or orientation uncertain) -> precautionary SLOW (gesture_src
                                  "net_precaution"), never a STOP.
  identity         net crops and outputs are per track id and are cleared when the tracker reports the track lost or
                   re-acquired, and are NOT carried over on an alias (REV1-3): every far decision rests on >= net_need
                   outputs of the current, uninterrupted track. Tracker: TrackerV4 (tracker_v4.py).
  distance cue     monocular range of the authority track from its detector box height (assumed person height
                   `person_h_m`, focal 640 px), from TRUSTED boxes only (REV1-6): not clipped at the top / bottom image
                   edge and not shrunk by > 25 % against the track's previous box within 0.5 s; the state carries the
                   SMALLEST trusted range of the last 1.0 s as `authority_range_m`, or None (no trusted box) - the
                   feasibility adapter then falls back to the Stage-3 envelope (no simulator geometry).

    recognizer config: {"channel": "v7", ...v6 keys..., "ms_detect": true, "net_model": "c2_stage4/recog/models/...",
                        "net_window_s": 1.0, "net_k": 3, "net_need": 2, "th_auth": 0.5, "th_face": 0.55,
                        "th_gesture": 0.95, "far_net": true, "person_h_m": 1.75, "tracker": "v4"}
"""
from __future__ import annotations

import collections
import math
import sys
import time
from pathlib import Path

import numpy as np

WS = Path(__file__).resolve().parents[2]
for p in (str(WS / "c2_stage3" / "framework"), str(WS / "c2_stage4" / "recog")):
    if p not in sys.path:
        sys.path.insert(0, p)
import recognition_channel_v6 as v6  # noqa: E402  (frozen Stage-3 channel, imported read-only)

MS_REGION = (320, 120, 960, 480)
FOCAL = 640.0
IMG_H = 720.0
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def _iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def native_crop(img, box, k=2.2, min_side=40, side=64):
    from PIL import Image
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = max(k * (y1 - y0), min_side) / 2
    c = img.crop((int(round(cx - s)), int(round(cy - s)), int(round(cx + s)), int(round(cy + s))))
    a = np.asarray(c.convert("RGB").resize((side, side), Image.BILINEAR), np.float32) / 255.0
    return ((a - MEAN) / STD).transpose(2, 0, 1)


class ObservedDirectiveChannelV7(v6.ObservedDirectiveChannelV6):
    def __init__(self, config_id, rcfg):
        super().__init__(config_id, rcfg)
        g = lambda k, d: type(d)(rcfg.get(k, d))  # noqa: E731
        self.ms_detect = bool(rcfg.get("ms_detect", False))
        self.net_path = rcfg.get("net_model")
        self.far_net = bool(rcfg.get("far_net", bool(self.net_path)))
        self.net_window, self.net_k, self.net_need = g("net_window_s", 1.0), g("net_k", 3), g("net_need", 2)
        self.th_auth, self.th_face, self.th_g = g("th_auth", 0.7), g("th_face", 0.7), g("th_gesture", 0.7)
        self.emit_net_precaution = bool(rcfg.get("emit_net_precaution", True))
        self.tracker_version = str(rcfg.get("tracker", "v4"))
        if "net_keep_on_reacquire" in rcfg or "th_auth_override" in rcfg:
            raise ValueError("net_keep_on_reacquire / th_auth_override were removed (REV1-3, REV1-4)")
        self.person_h = g("person_h_m", 1.75)
        self.proceed_k = g("proceed_confirm_k", 1)
        self.proceed_net_gate = bool(rcfg.get("proceed_net_gate", False))       # F1 (REV4-1)
        self.close_stop_none = bool(rcfg.get("close_stop_none", False))         # F2c (REV4-2)
        self.precaution_proceed_release = bool(rcfg.get("precaution_proceed_release", False))   # F3 (REV4-3)
        self.candidate_handover = bool(rcfg.get("candidate_handover", False))   # F5 (pilot 3)
        if self.precaution_proceed_release or self.candidate_handover:
            from manager_s4 import DirectiveStateManagerS4
            self._real_src = set()   # REV7-1: sources that ever gave a real STOP / SLOW / DETOUR (never cleared)
            self.m = DirectiveStateManagerS4(self.params, self._precaution_src, self._real_src,
                                             f3=self.precaution_proceed_release, f5=self.candidate_handover)
        self._emit_hist = {}         # track -> deque of the last emitted near-range pose classes
        self._net_crops = {}         # track -> [(tau, crop array)]
        self._net_out = {}           # track -> deque of (tau, p_gesture[4], p_auth, p_facing)
        self._range = {}             # track -> deque[(tau, monocular range m)] from trusted boxes only
        self._last_box = {}          # track -> (tau, box) of the previous processed frame
        self._net = None
        self._net_sha = v6._sha(str(WS / self.net_path)) if self.net_path else None

    def setup(self, world, ego, carla, episode_dir):
        super().setup(world, ego, carla, episode_dir)
        self._log({"kind": "config_v7", "ms_detect": self.ms_detect, "net_model": self.net_path,
                   "net_model_sha256": self._net_sha, "far_net": self.far_net, "net_window_s": self.net_window,
                   "net_k": self.net_k, "net_need": self.net_need, "th_auth": self.th_auth, "th_face": self.th_face,
                   "th_gesture": self.th_g, "emit_net_precaution": self.emit_net_precaution, "person_h_m": self.person_h,
                   "tracker": self.tracker_version, "proceed_confirm_k": self.proceed_k,
                   "proceed_net_gate": self.proceed_net_gate, "close_stop_none": self.close_stop_none,
                   "precaution_proceed_release": self.precaution_proceed_release,
                   "candidate_handover": self.candidate_handover,
                   "manager_class": type(self.m).__name__,
                   "manager_s4_sha256": v6._sha(str(Path(__file__).with_name("manager_s4.py")))
                   if (self.precaution_proceed_release or self.candidate_handover) else None,
                   "channel_v7_sha256": v6._sha(__file__)})

    # ------------------------------------------------------------------ net
    def _load_net(self):
        import torch
        import gesture_net as gn
        ck = torch.load(WS / self.net_path, map_location="cpu")
        net = gn.Net(pretrained=False)
        net.load_state_dict(ck["state"])
        self._torch = torch
        self._net = net.eval().to("cuda" if torch.cuda.is_available() else "cpu")
        self._net_dev = next(self._net.parameters()).device
        self._net_K, self._net_dt = int(ck["K"]), float(ck["dt"])

    def _net_infer(self, items):
        """items: [(tid, tau)] -> {tid: (pg, p_auth, p_facing)} from the track's crop history."""
        X, tids = [], []
        for tid, tau in items:
            hist = self._net_crops.get(tid) or []
            if not hist:
                continue
            ts = np.array([t for t, _ in hist])
            win = []
            for k in range(self._net_K - 1, -1, -1):
                j = int(np.argmin(np.abs(ts - (tau - k * self._net_dt))))
                win.append(hist[j][1] if abs(ts[j] - (tau - k * self._net_dt)) <= 0.13 else None)
            first = next(w for w in win if w is not None)
            X.append(np.stack([w if w is not None else first for w in win]))
            tids.append(tid)
        if not X:
            return {}
        torch = self._torch
        with torch.no_grad():
            og, orr, of = self._net(torch.from_numpy(np.stack(X)).to(self._net_dev))
            pg = torch.softmax(og, 1).cpu().numpy()
            pr = torch.softmax(orr, 1).cpu().numpy()
            pf = torch.softmax(of, 1).cpu().numpy()
        return {t: (pg[i], float(pr[i][0]), float(pf[i][0])) for i, t in enumerate(tids)}

    # ------------------------------------------------------------------ vision worker (v6 + ms detection + net)
    def _vision_loop(self):
        s8 = v6._load("s8_rt4", WS / "c2" / "recognition" / "s8.py")
        pose_mod = v6._load("pose_rt4", WS / "c2_stage2" / "recog" / "pose_tracks.py")
        self._rt = v6._load("run_temporal_rt4", WS / "c2_stage2" / "recog" / "run_temporal.py")
        import tracker_v3
        import tracker_v4
        from recognition_channel import _SidecarPose
        from PIL import Image
        det = s8.Detector()
        # v4 = v3 + ACTIVE-track priority over re-acquisition (tracker_v4.py: v3 id ping-pong at far range)
        tracker = tracker_v4.TrackerV4() if self.tracker_version == "v4" else tracker_v3.TrackerV3()
        pose = _SidecarPose(pose_mod, self.rcfg["pose_python"]) if self.rcfg.get("pose_python") else pose_mod.PoseRunner()
        self._pose_rt, self._s8 = pose, s8
        if self.net_path:
            self._load_net()
        while not self._stop.is_set():
            try:
                tau, t_offer, w_offer, arr = self._frame_q.get(timeout=0.2)
            except v6.queue.Empty:
                continue
            w0 = time.perf_counter()
            tm = {"acq_wait_s": w0 - w_offer}
            self.n_processed += 1
            img = Image.fromarray(arr[:, :, :3][:, :, ::-1]) if arr.shape[2] >= 3 else Image.fromarray(arr)
            a = time.perf_counter()
            persons, _ = det.persons(img, min_score=0.5)
            tm["detector_s"] = time.perf_counter() - a
            if self.ms_detect:
                a = time.perf_counter()
                x0, y0, x1, y1 = MS_REGION
                sub = img.crop(MS_REGION).resize(((x1 - x0) * 2, (y1 - y0) * 2), Image.BICUBIC)
                ms, _ = det.persons(sub, min_score=0.5)
                for s, b in ms:
                    bb = [b[0] / 2 + x0, b[1] / 2 + y0, b[2] / 2 + x0, b[3] / 2 + y0]
                    if all(_iou(bb, q) <= 0.5 for _, q in persons):
                        persons.append((s, bb))
                tm["detector_ms_s"] = time.perf_counter() - a
            a = time.perf_counter()
            tracks, events = tracker.update_t([b for _, b in persons], img, tau)
            for ev in events:
                if ev.get("event") in ("lost", "reacquire"):
                    self._pose_hist.pop(ev.get("track_id"), None)
                    with self._lock:                                  # REV5-1: shared with the fusion thread
                        self._emit_hist.pop(ev.get("track_id"), None)
                        self._net_out.pop(ev.get("track_id"), None)  # REV1-3: no net evidence across a gap
                    self._net_crops.pop(ev.get("track_id"), None)
            tm["tracker_s"] = time.perf_counter() - a
            tracks = sorted(tracks, key=lambda t: -(t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]))
            tracks = tracks[:self.max_tracks]
            out, jobs = [], []
            tm["pose_s"] = tm["gesture_s"] = tm["crop_s"] = tm["net_s"] = 0.0
            for t in tracks:
                tid, box = t["track_id"], t["box"]
                a = time.perf_counter()
                p, wl, _ = pose.run(img, box)
                tm["pose_s"] += time.perf_counter() - a
                a = time.perf_counter()
                h = self._hist.setdefault(tid, [])
                h.append((tau, p, box))
                while h and h[0][0] < tau - self.window_s - 1e-6:
                    h.pop(0)
                yw = self._yaw.setdefault(tid, [])
                if wl and wl.get("l_sh") and wl.get("r_sh") and (box[3] - box[1]) >= self.h_min:
                    dx, dz = wl["r_sh"][0] - wl["l_sh"][0], wl["r_sh"][2] - wl["l_sh"][2]
                    y = abs(math.degrees(math.atan2(dz, dx)))
                    sw2 = (abs(p["r_sh"][0] - p["l_sh"][0]) / max(box[3] - box[1], 1.0)
                           if p and p.get("l_sh") and p.get("r_sh") else None)
                    yw.append((tau, min(y, 180.0 - y), sw2))
                while yw and yw[0][0] < tau - self.window_s - 1e-6:
                    yw.pop(0)
                feats = self.gt.window_features(h)
                if feats.get("h", 0.0) < self.h_min or "sdx" not in feats:
                    g = "UNRELIABLE"
                else:
                    g = str(self.gmodel.predict(np.array([[feats.get(k, np.nan) for k in self.gkeys]], float))[0])
                ph = self._pose_hist.setdefault(tid, collections.deque(maxlen=self.pose_k))
                ph.append(g)
                if g != "UNRELIABLE" and sum(x == g for x in ph) < self.pose_need:
                    g = "INCONSISTENT"
                tm["gesture_s"] += time.perf_counter() - a
                a = time.perf_counter()
                cr = self._crops.setdefault(tid, [])
                cr.append((tau, self._rt.crop_box(img, box, h_out=160)))
                while cr and cr[0][0] < tau - 1.6:
                    cr.pop(0)
                if self.net_path:
                    nc = self._net_crops.setdefault(tid, [])
                    nc.append((tau, native_crop(img, box)))
                    while nc and nc[0][0] < tau - 1.2:
                        nc.pop(0)
                tm["crop_s"] += time.perf_counter() - a
                bh = box[3] - box[1]
                prev = self._last_box.get(tid)
                clipped = box[1] <= 2.0 or box[3] >= IMG_H - 2.0
                shrunk = prev is not None and tau - prev[0] <= 0.5 and bh < 0.75 * (prev[1][3] - prev[1][1])
                self._last_box[tid] = (tau, box)
                if not (clipped or shrunk):
                    with self._lock:
                        rq = self._range.setdefault(tid, collections.deque(maxlen=32))
                        rq.append((tau, FOCAL * self.person_h / max(bh, 1.0)))
                ys = sorted(y for _, y, _ in yw)
                sws = sorted(x for _, _, x in yw if x is not None)
                geo = {"h": round(bh, 1), "cx": round((box[0] + box[2]) / 2, 1),
                       "edge": bool(box[0] <= 10 or box[2] >= 1270),
                       "yaw_med": round(ys[len(ys) // 2], 1) if len(ys) >= self.yaw_min_n else None,
                       "sw_med": round(sws[len(sws) // 2], 3) if len(sws) >= self.yaw_min_n else None}
                out.append((tid, g, box, geo))
                jobs.append((tid, box, bh))
            if self.net_path and out:
                a = time.perf_counter()
                res = self._net_infer([(tid, tau) for tid, _, _, _ in out])
                tm["net_s"] = time.perf_counter() - a
                for tid, (pg, pa, pf) in res.items():
                    with self._lock:
                        self._net_out.setdefault(tid, collections.deque(maxlen=16)).append((tau, pg, pa, pf))
                    import gesture_net as gn
                    i = int(np.argmax(pg))                           # REV5-1: same-frame net opinion travels with
                    for t_, _, _, geo_ in out:                       # the pose reading (logged in the obs record)
                        if t_ == tid:
                            geo_["net_tau"] = round(tau, 3)
                            geo_["net_cls"] = gn.GEST[i] if float(pg[i]) >= self.th_g else "UNSURE"
                    self._log({"kind": "net", "tau": round(tau, 3), "track": tid,
                               "p": [round(float(x), 4) for x in pg], "p_auth": round(pa, 4), "p_facing": round(pf, 4),
                               "h": round(next(b for t_, _, b, _ in out if t_ == tid)[3]
                                          - next(b for t_, _, b, _ in out if t_ == tid)[1], 1)})
            lat = time.perf_counter() - w_offer
            ready = t_offer + lat
            tm.update(frame_total_s=lat, n_tracks=len(tracks))
            with self._lock:
                for tid, g, box, geo in out:
                    self._latest[tid] = (tau, g, box, geo, lat, ready)
                for ev in events:
                    if ev.get("event") == "lost" and self.emit_lost:
                        self._lost_events.append((ready, ev["track_id"], ev["kind"], ev, tau))
                    if ev.get("event") == "alias":
                        o, n = ev["old"], ev["new"]
                        for d in (self._votes, self._crops, self._yaw, self._last_req):   # net history not carried
                            if o in d and n not in d:
                                d[n] = d[o]
                        self._aliases.append((o, n, float(ev["confidence"])))
            self._log({"kind": "timing", "stage": "vision", "tau": round(tau, 3), "ready": round(ready, 4),
                       **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in tm.items()}})
            for ev in events:
                self._log({"kind": "track_event", "tau": round(tau, 3),
                           **{("loss_kind" if k == "kind" else k): v for k, v in ev.items()}})
            for tid, box, bh in jobs:
                last = self._last_req.get(tid)
                auth = self._is_auth(tid)
                if bh < self.call_min_h:
                    continue
                period = self.p_other if (auth is False and bh >= self.h_min) else self.p_auth
                if last is not None and tau - last < period - 1e-6:
                    continue
                cr = self._crops.get(tid, [])
                picks, lt = [], None
                for ct, c in cr:
                    if lt is None or ct - lt >= 0.25:
                        picks.append(c)
                        lt = ct
                self._last_req[tid] = tau
                self._enqueue(tid, {"tau": tau, "ready": ready, "crops": picks[-6:], "box": box, "h": bh,
                                    "img": img, "w_enq": time.perf_counter()})

    # ------------------------------------------------------------------ fusion
    def _net_summary(self, tid, now):
        with self._lock:
            N = [x for x in (self._net_out.get(tid) or ()) if now - x[0] <= self.net_window + 1e-6]
        if not N:
            return None
        pg = np.mean([x[1] for x in N], 0)
        last = [int(np.argmax(x[1])) for x in N][-self.net_k:]
        return dict(n=len(N), pg=pg, p_auth=float(np.mean([x[2] for x in N])),
                    p_face=float(np.mean([x[3] for x in N])), last=last, tau=N[-1][0])

    def _near(self, tid, g, geo, now):
        """v6 near-range decision + PROCEED confirmation (persistence, pilot 1): a pose PROCEED observation is passed on
        only when the previous `proceed_confirm_k - 1` processed near-range readings of this track were PROCEED too, so
        the manager's two-observation release needs >= proceed_confirm_k + 1 consecutive PROCEED readings. 1 = v6.
        Consecutive = every processed reading of the track counts: any other near outcome (STOP, SLOW, NONE_SEEN,
        RETARGET, UNOBSERVED, NO_AUTHORITY ...) enters the history, and a far / unreliable / inconsistent reading or a
        lost / re-acquired track clears it (REV3-1)."""
        out = super()._fuse(tid, g, geo, now)
        if out and (self.proceed_net_gate or self.close_stop_none) and out[0][0] in ("PROCEED", "STOP")                 and (out[0][3] or {}).get("gesture_src") == "pose":
            out = self._cross_check(tid, geo, out)
        if self.proceed_k <= 1:
            return out
        with self._lock:
            ph = self._emit_hist.setdefault(tid, collections.deque(maxlen=self.proceed_k))
            ph.append(out[0][0] if out else "NO_OUTPUT")
            unconfirmed = out[0][0] == "PROCEED" and (len(ph) < self.proceed_k or any(x != "PROCEED" for x in ph))
        if unconfirmed:
            return [("UNOBSERVED", None, None, {"why": "proceed_unconfirmed"})]
        return out

    def _cross_check(self, tid, geo, out):
        """F1: a near pose PROCEED passes only if the dev-net reading of the SAME frame (attached to the reading by the
        vision worker, REV5-1) is PROCEED with p >= th_gesture. F2c: at >= 100 px a pose STOP becomes NONE_SEEN when
        that net reading is PROCEED and the newest-captured delivered hosted-call reply captured <= 2 s before the
        frame says signal none (arms-down officer read as STOP; both independent opinions oppose it)."""
        nc, ltau = geo.get("net_cls"), geo.get("net_tau")
        cls = out[0][0]
        if cls == "PROCEED" and self.proceed_net_gate and nc != "PROCEED":
            return [("UNOBSERVED", None, None, {"why": "proceed_net_disagrees"})]
        if cls == "STOP" and self.close_stop_none and (geo.get("h") or 0) >= 100 and nc == "PROCEED":
            with self._lock:
                V = list(self._votes.get(tid) or ())
            c = [(ft, r) for _, ft, r in V if ltau - 2.0 - 1e-9 <= ft <= ltau + 1e-9]
            if c:
                ft, r = max(c, key=lambda x: x[0])             # REV5-2: newest capture, not last delivered
                if (r.get("signal") or "none") == "none":
                    return [("NONE_SEEN", tid, None, {"gesture_src": "pose_cross", "why": "close_stop_opposed",
                                                      "call_tau": round(ft, 3)})]
        return out

    def _fuse(self, tid, g, geo, now):
        out = self._fuse_v7(tid, g, geo, now)
        if self.precaution_proceed_release and out and out[0][1] is not None                 and out[0][0] in ("STOP", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT")                 and (out[0][3] or {}).get("gesture_src") not in ("net_precaution", "vlm_precaution"):
            self._real_src.add(out[0][1])                # REV7-1: F3 never applies to a source with real provenance
        return out

    def _fuse_v7(self, tid, g, geo, now):
        if g not in ("UNRELIABLE", "INCONSISTENT"):
            return self._near(tid, g, geo, now)
        with self._lock:
            self._emit_hist.pop(tid, None)               # REV3-1: a non-near reading breaks PROCEED consecutiveness
        if not (self.far_net and self.net_path):
            return super()._fuse(tid, g, geo, now)
        S = self._net_summary(tid, now)
        if S is None or S["n"] < self.net_need:
            return super()._fuse(tid, g, geo, now)
        v = [x for x in self._votes.get(tid, ()) if now - x[0] <= self.role_max_age]
        st = self._role_status([r for _, _, r in v]) if v else None
        info = {"p_auth": round(S["p_auth"], 3), "p_facing": round(S["p_face"], 3), "vlm_role": st,
                "p": [round(float(x), 3) for x in S["pg"]], "net_n": S["n"]}
        if st is False:                                  # REV1-4: contested authority -> precaution at most
            if tid in self._resolved or not self.emit_net_precaution:
                return [("UNOBSERVED", None, None, dict(info, why="far_contested_authority"))]
            self._precaution_src.add(tid)
            return [("SLOW", tid, None, dict(info, gesture_src="net_precaution", why="far_contested_authority"))]
        if not (st is True or S["p_auth"] >= self.th_auth):
            return [("NO_AUTHORITY", None, None, dict(info, why="net_non_authority"))]
        if S["p_face"] <= 1.0 - self.th_face:
            return [("UNOBSERVED", None, None, dict(info, why="far_turned_addressed_elsewhere"))]
        import gesture_net as gn
        if S["p_face"] >= self.th_face:
            for c in ("STOP", "PROCEED"):
                i = gn.GEST.index(c)
                if S["pg"][i] >= self.th_g and sum(x == i for x in S["last"]) >= self.net_need:
                    if c == "STOP" and st is not True:   # REV2-3: role head alone never authorises a far STOP
                        why = "far_stop_authority_unconfirmed"
                        if tid in self._resolved or not self.emit_net_precaution:
                            return [("UNOBSERVED", None, None, dict(info, why=why))]
                        self._precaution_src.add(tid)
                        return [("SLOW", tid, None, dict(info, gesture_src="net_precaution", why=why))]
                    self._resolved.add(tid)
                    if c == "PROCEED":                   # REV1-1: never emitted from far range
                        return [("UNOBSERVED", None, None, dict(info, why="far_proceed_not_emitted"))]
                    return [(c, tid, None, dict(info, gesture_src="net"))]
        if tid in self._resolved:
            return [("UNOBSERVED", None, None, dict(info, why="far_resolved_inconclusive"))]
        if not self.emit_net_precaution:
            return [("UNOBSERVED", None, None, dict(info, why="far_unresolved_no_precaution_policy"))]
        self._precaution_src.add(tid)
        return [("SLOW", tid, None, dict(info, gesture_src="net_precaution"))]

    def step(self, sim_time, speed_mps, observation, detour_done=False):
        state = super().step(sim_time, speed_mps, observation, detour_done)
        if getattr(self.m, "shadow", None) is not None:         # REV9-7: F5 attribution, one record per manager row
            rp, rs = self.m.last_rows
            if rp or rs:
                m, sh = self.m, self.m.shadow
                self._log({"kind": "mgr", "t": round(sim_time, 3), "rows_primary": list(rp), "rows_shadow": list(rs),
                           "c_primary": m.s.directive if m.s.mode in ("ACTIVE", "HOLDING") else None, "c_shadow": sh.constraint(),
                           "governed_by": m.snapshot().get("governed_by"),
                           "mode_primary": m.s.mode, "cand_primary": m.s.candidate, "mode_shadow": sh.s.mode,
                           "cand_shadow": sh.s.candidate, "members_primary": sorted(map(str, m.s.members)),
                           "members_shadow": sorted(map(str, sh.s.members)),
                           "lost_occ_primary": sorted(map(str, m._lost_occ)),
                           "exited_primary": sorted(map(str, m.exited)), "exited_shadow": sorted(map(str, sh.exited)),
                           "precaution_src": sorted(map(str, self._precaution_src)),
                           "real_src": sorted(map(str, self._real_src)), "speed": round(float(speed_mps), 3)})
        srcs = set(self.m.snapshot().get("sources") or ())
        with self._lock:
            rng = [r for s in srcs for t, r in list(self._range.get(s) or ()) if sim_time - t <= 1.0]
        state["authority_range_m"] = round(min(rng), 2) if rng else None
        return state
