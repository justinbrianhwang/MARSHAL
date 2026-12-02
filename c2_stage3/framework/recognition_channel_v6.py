"""Stage-3 observed directive source: dash camera -> asynchronous recognition -> directive-state manager v3.

Non-privileged: inputs are the ego dash-camera frames (`image`, `image_sim_timestamp`) and the ego speed. The officer
reference the runner offers (`set_officer`) is ignored. Time base as fixed in stage-2 deviation D8 (camera world-time
offset by running maximum; deliveries at offer time + measured wall latency; never earlier).

Pipeline (the simulation never waits for inference):
  vision worker   latest camera frame (a queued, not yet started frame is REPLACED by a newer one) -> person detector
                  -> tracker v3 (time-based keeping, same-id re-acquisition, EXIT/OCCLUDED loss classification) ->
                  pose per track (3 largest) -> learned 1-s pose-window gesture (>= h_min px) -> per-track geometry.
  call workers    ONE structured hosted VLM call per request (role, signal, addressee, facing; compact enum reply)
                  on a strip of up to six detector-assisted crops of the track over the last 1.5 s. Scheduling: a new
                  track is requested at once; authority tracks every `call_period_auth_s`, other tracks every
                  `call_period_other_s`; at most one queued request per track (a newer request replaces an unstarted
                  one = cancellation of superseded requests); bounded queue (`queue_max` tracks); rate-limit replies are
                  retried after a short jittered pause (`retry_pause_s`), at most `retry_max` times; a reply that would
                  be due more than `call_deadline_s` after its frame is dropped (logged as expired).
  fusion          per track: role and addressee from the majority of the last `vote_k` replies (expiry
                  `role_max_age_s`); gesture from the pose model when the track is >= h_min px, else from the VLM
                  signal of a reply whose frame is <= `vlm_signal_max_age_s` old (each reply contributes ONE
                  observation, stamped with its frame time, so the manager's duplicate filter prevents re-counting).
                  Association: an authority whose body is turned away from the camera (median shoulder yaw over the
                  1-s pose window > `yaw_turned_deg`, poses >= h_min px only) is emitted as RETARGET(source) - a
                  source-bearing association change for manager v3. (The VLM addressee field is logged but not used:
                  on development frames it rarely flagged turned officers and often said "no" for far ego-addressed
                  STOPs.) Far range: see `_fuse`. Lost tracks are emitted once
                  as LOST_EXIT or LOST_OCCLUDED(source).
Every stage is timed; every output, call and timing record goes to <episode>/c2_intervention/recognition_log.jsonl.
"""
from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import os
import queue
import random
import sys
import threading
import time
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(WS / "c2_stage2" / "recog"), str(WS / "c2_stage2" / "framework")):
    if p not in sys.path:
        sys.path.insert(0, p)

AUTH = ("police", "flagger", "traffic_police_officer")
SC_SCHEMA = ('Reply with ONLY this JSON, no other text: {"role":"police|flagger|civilian|none|unsure",'
             '"signal":"stop|proceed|left|right|slow|none|unsure","to_this_car":"yes|no|unsure",'
             '"facing":"toward_car|sideways|away|unsure"}')
SC_RULES = ("Definitions. role: police = uniformed police officer; flagger = road worker with vest or sign; civilian = "
            "any other person. signal (compare the crops, left = oldest, right = now): stop = hand raised beside or "
            "above the head, palm toward the viewer, held STILL across the crops; proceed = arm at shoulder height that "
            "MOVES across the body between crops (waving traffic through); left/right = arm held straight out to that "
            "side (the side as seen in the image); slow = arm moving up and down; none = arms down or no traffic "
            "signal. to_this_car = yes only if the person faces this camera's lane and signals it. facing = the "
            "person's body orientation relative to this camera. Use unsure when the person is too small to tell.")
PROMPTS = {
    "SC1": ("Image 1: a strip of six enlarged crops of the same person from consecutive dashcam frames over the last "
            "1.5 s. Image 2: the current forward dashcam view of the car. " + SC_RULES + "\n" + SC_SCHEMA),
    "SC2": ("The image is a strip of six enlarged crops of the same person from consecutive dashcam frames over the "
            "last 1.5 s, seen from a car's forward dashcam. " + SC_RULES + "\n" + SC_SCHEMA),
}
SIGNAL_CLASS = {"stop": "STOP", "proceed": "PROCEED", "slow": "SLOW", "none": "NONE_SEEN"}


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def parse_sc(text):
    import re
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        j = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None
    norm = lambda v: str(v or "").strip().lower().replace(" ", "_")  # noqa: E731
    return {k: norm(j.get(k)) for k in ("role", "signal", "to_this_car", "facing", "arm_signal")}


class ObservedDirectiveChannelV6:
    def __init__(self, config_id="C7", rcfg=None):
        rcfg = dict(rcfg or {})
        self.rcfg = rcfg
        import manager_v3 as mv3
        from dataclasses import replace
        sys.path.insert(0, str(WS / "c2" / "adapters"))
        from directive import _load_manager_v2  # frozen C7 thresholds
        _, _, configs = _load_manager_v2()
        base = configs[config_id]
        self.params = mv3.Params(**{k: getattr(base, k) for k in base.__dataclass_fields__})
        self.params = replace(self.params, identity_aware=True,
                              per_source_order=bool(rcfg.get("per_source_order", True)),
                              exit_release=bool(rcfg.get("exit_release", True)),
                              retarget_release=bool(rcfg.get("retarget_release", True)))
        self.m = mv3.DirectiveStateManager(self.params)
        self._Obs = mv3.Observation
        self.config_id = config_id
        g = lambda k, d: type(d)(rcfg.get(k, d))  # noqa: E731
        self.period_s, self.window_s = g("period_s", 0.5), g("window_s", 1.0)
        self.variant = rcfg.get("call_variant", "SC2")
        self.model = rcfg.get("role_model", "qwen25")
        self.n_workers = g("call_workers", 4)
        self.p_auth, self.p_other = g("call_period_auth_s", 0.75), g("call_period_other_s", 2.0)
        self.queue_max = g("queue_max", 4)
        self.call_min_h = g("call_min_h_px", 30.0)
        self.retry_max, self.retry_pause = g("retry_max", 3), g("retry_pause_s", 0.5)
        self.deadline = g("call_deadline_s", 6.0)
        self.max_tokens = g("call_max_tokens", 64)
        self.vote_k, self.role_max_age = g("vote_k", 3), g("role_max_age_s", 9.0)
        self.vlm_sig_age = g("vlm_signal_max_age_s", 2.0)
        self.assoc_rule = rcfg.get("assoc_rule", "pose")          # "none" | "pose"
        self.far_mode = rcfg.get("far_mode", "precaution")         # "precaution" | "signal" | "none"
        self.emit_lost = bool(rcfg.get("emit_lost", True))
        self.pace = bool(rcfg.get("pace_realtime", True))
        self.max_tracks = g("max_tracks", 3)
        self.gt = _load("gesture_temporal", WS / "c2_stage2" / "recog" / "gesture_temporal.py")
        import pickle
        self._gm_path = str(WS / rcfg.get("gesture_model", "c2_stage2/recog/frozen/gesture_model_runtime.pkl"))
        self._gm_sha = _sha(self._gm_path)
        gm = pickle.load(open(self._gm_path, "rb"))
        self.gmodel, self.gkeys, self.h_min = gm["model"], gm["keys"], float(gm["h_min"])
        self._lock = threading.Lock()
        self._frame_q = queue.Queue(maxsize=1)
        self._stop = threading.Event()
        self._pending_calls = collections.OrderedDict()   # track id -> job (unstarted); bounded
        self._call_cv = threading.Condition(self._lock)
        self._results = []           # (call id, track, due, reply dict)
        self._votes = {}             # track -> deque of (sim_time applied, frame tau, reply)
        self._last_req = {}          # track -> tau of the last request
        self._hist, self._crops, self._latest, self._yaw = {}, {}, {}, {}
        self._aliases = []           # (old, new, confidence) waiting to be passed to the manager
        self._resolved = set()       # tracks whose gesture / addressee the near-range model has read
        self._pose_hist = {}         # track -> last pose-model classes (temporal consistency filter)
        self.pose_k, self.pose_need = int(rcfg.get("pose_consistency_k", 3)), int(rcfg.get("pose_consistency_need", 2))
        self._speed_log = collections.deque(maxlen=2000)   # (sim_time, speed) for the ego-progress check of EXIT
        self.exit_min_progress = float(rcfg.get("exit_min_progress_m", 2.0))
        self._precaution_src = set() # tracks that produced precautionary SLOW observations
        self._gesture_slow = set()   # tracks that showed an actual SLOW gesture (near range)
        self.yaw_turned = float(rcfg.get("yaw_turned_deg", 45.0))     # body turned away: shoulder yaw median
        self.yaw_min_n = int(rcfg.get("yaw_min_poses", 4))
        self.sw_turned = float(rcfg.get("sw_turned", 0.11))           # shoulder width / box height below: turned
        self.need_facing = bool(rcfg.get("need_facing", True))
        self.emit_detour = bool(rcfg.get("emit_detour", False))
        self.precaution_any = bool(rcfg.get("precaution_any_authority", True))
        self._lost_events = []       # (ready, track, kind, info)
        self._pending = []           # (due, cls, src, tau, info)
        self._emitted_vlm = set()    # (track, frame tau) of VLM-derived gesture observations already emitted
        self._q = self._call_id = 0
        self._next_emit = None
        self._t_wall0 = self._t_sim0 = None
        self._ts_off = self._ts_off0 = self._ts_off_5s = None
        self._last_ts = self._last_fresh = None
        self.n_offered = self.n_replaced = self.n_processed = 0
        self.n_calls = self.n_calls_ok = self.n_calls_failed = self.n_calls_expired = self.n_cancelled = 0
        self.n_429 = 0
        self._ts_lag_frames, self._ts_lag_max, self._ts_off_changes = 0, 0.0, 0
        self.last_class = None
        self._log_fh = None

    def set_officer(self, officer_ref):          # the observed channel never uses simulator actors
        return None

    # ------------------------------------------------------------------ lifecycle
    def setup(self, world, ego, carla, episode_dir):
        d = os.path.join(episode_dir, "c2_intervention")
        os.makedirs(d, exist_ok=True)
        self._log_fh = open(os.path.join(d, "recognition_log.jsonl"), "w", encoding="utf-8")
        self._log({"kind": "config", "channel": "v6", "resolved": {k: (v if isinstance(v, (int, float, bool)) else str(v))
                                                                   for k, v in self.rcfg.items()},
                   "h_min": self.h_min, "gesture_model_sha256": self._gm_sha, "call_variant": self.variant,
                   "prompt_sha256": hashlib.sha256(PROMPTS[self.variant].encode()).hexdigest(),
                   "channel_sha256": _sha(__file__), "manager_sha256": _sha(HERE / "manager_v3.py"),
                   "tracker_sha256": _sha(HERE / "tracker_v3.py"),
                   "manager_params": {k: (list(v) if isinstance(v, tuple) else v)
                                      for k, v in self.params.__dict__.items()}})
        self._threads = [threading.Thread(target=self._vision_loop, daemon=True)]
        self._threads += [threading.Thread(target=self._call_loop, daemon=True) for _ in range(self.n_workers)]
        for t in self._threads:
            t.start()

    def close(self):
        self._stop.set()
        with self._call_cv:
            self._call_cv.notify_all()
        for th in getattr(self, "_threads", []):     # bounded: a call in flight finishes within its deadline
            th.join(timeout=self.deadline + 2.0)
        self._log({"kind": "teardown", "threads_alive": sum(th.is_alive() for th in getattr(self, "_threads", []))})
        if getattr(self, "_pose_rt", None) is not None and hasattr(self._pose_rt, "close"):
            self._pose_rt.close()
        self._log({"kind": "summary", "frames_offered": self.n_offered, "frames_replaced_unstarted": self.n_replaced,
                   "frames_processed": self.n_processed, "calls": self.n_calls, "calls_ok": self.n_calls_ok,
                   "calls_failed": self.n_calls_failed, "calls_expired": self.n_calls_expired,
                   "calls_cancelled_superseded": self.n_cancelled, "http_429": self.n_429,
                   "role_failure_fraction": round(self.n_calls_failed / self.n_calls, 3) if self.n_calls else None,
                   "camera_time_offset_s": self._ts_off,
                   "camera_offset_drift_s": None if self._ts_off is None else round(self._ts_off - self._ts_off0, 6),
                   "camera_offset_increase_after_5s_s": None if self._ts_off_5s is None
                   else round(self._ts_off - self._ts_off_5s, 6),
                   "camera_offset_increases": self._ts_off_changes,
                   "last_fresh_frame_tau_s": self._last_fresh, "frames_older_than_tick": self._ts_lag_frames,
                   "max_frame_age_s": round(self._ts_lag_max, 4)})
        with self._lock:
            if self._log_fh is not None:
                self._log_fh.flush()
                self._log_fh.close()
                self._log_fh = None

    def _log(self, rec):
        if self._log_fh is not None:
            with self._lock:
                self._log_fh.write(json.dumps(rec, default=str) + "\n")

    # ------------------------------------------------------------------ vision worker
    def _vision_loop(self):
        s8 = _load("s8_rt3", WS / "c2" / "recognition" / "s8.py")
        pose_mod = _load("pose_rt3", WS / "c2_stage2" / "recog" / "pose_tracks.py")
        self._rt = _load("run_temporal_rt3", WS / "c2_stage2" / "recog" / "run_temporal.py")
        import tracker_v3
        from recognition_channel import _SidecarPose
        det = s8.Detector()
        tracker = tracker_v3.TrackerV3()
        pose = _SidecarPose(pose_mod, self.rcfg["pose_python"]) if self.rcfg.get("pose_python") else pose_mod.PoseRunner()
        self._pose_rt, self._s8 = pose, s8
        import numpy as np
        from PIL import Image
        while not self._stop.is_set():
            try:
                tau, t_offer, w_offer, arr = self._frame_q.get(timeout=0.2)
            except queue.Empty:
                continue
            w0 = time.perf_counter()
            tm = {"acq_wait_s": w0 - w_offer}
            self.n_processed += 1
            img = Image.fromarray(arr[:, :, :3][:, :, ::-1]) if arr.shape[2] >= 3 else Image.fromarray(arr)
            a = time.perf_counter()
            persons, _ = det.persons(img, min_score=0.5)
            tm["detector_s"] = time.perf_counter() - a
            a = time.perf_counter()
            tracks, events = tracker.update_t([b for _, b in persons], img, tau)
            for ev in events:                       # pose consistency restarts after a loss or a re-acquisition
                if ev.get("event") in ("lost", "reacquire"):
                    self._pose_hist.pop(ev.get("track_id"), None)
            tm["tracker_s"] = time.perf_counter() - a
            tracks = sorted(tracks, key=lambda t: -(t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]))
            tracks = tracks[:self.max_tracks]
            out, jobs = [], []
            tm["pose_s"] = tm["gesture_s"] = tm["crop_s"] = 0.0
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
                    import math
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
                # temporal consistency over the last k PROCESSED frames of this track (unreliable frames included,
                # reset on loss / re-acquisition): a class is used only when it holds in >= need of them (REV16-6)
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
                tm["crop_s"] += time.perf_counter() - a
                bh = box[3] - box[1]
                ys = sorted(y for _, y, _ in yw)
                sws = sorted(x for _, _, x in yw if x is not None)
                geo = {"h": round(bh, 1), "cx": round((box[0] + box[2]) / 2, 1),
                       "edge": bool(box[0] <= 10 or box[2] >= 1270),
                       "yaw_med": round(ys[len(ys) // 2], 1) if len(ys) >= self.yaw_min_n else None,
                       "sw_med": round(sws[len(sws) // 2], 3) if len(sws) >= self.yaw_min_n else None}
                out.append((tid, g, box, geo))
                jobs.append((tid, box, bh))
            lat = time.perf_counter() - w_offer
            ready = t_offer + lat
            tm.update(frame_total_s=lat, n_tracks=len(tracks))
            with self._lock:
                for tid, g, box, geo in out:
                    self._latest[tid] = (tau, g, box, geo, lat, ready)
                for ev in events:
                    if ev.get("event") == "lost" and self.emit_lost:
                        self._lost_events.append((ready, ev["track_id"], ev["kind"], ev, tau))
                    if ev.get("event") == "alias":       # appearance re-ID under a new id: carry the track state over
                        o, n = ev["old"], ev["new"]
                        for d in (self._votes, self._crops, self._yaw, self._last_req):
                            if o in d and n not in d:
                                d[n] = d[o]
                        self._aliases.append((o, n, float(ev["confidence"])))
            self._log({"kind": "timing", "stage": "vision", "tau": round(tau, 3), "ready": round(ready, 4),
                       **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in tm.items()}})
            for ev in events:
                self._log({"kind": "track_event", "tau": round(tau, 3),
                           **{("loss_kind" if k == "kind" else k): v for k, v in ev.items()}})
            # call scheduling (detector-based): new tracks at once, authority tracks fast, others slow
            for tid, box, bh in jobs:
                last = self._last_req.get(tid)
                auth = self._is_auth(tid)
                if bh < self.call_min_h:          # too small to identify a person: no request (rate budget)
                    continue
                # fast for unknown / authority tracks; slow only for a person confirmed non-authority at near range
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

    def _role_status(self, replies):
        """True / False / None from the last vote_k DEFINITIVE role answers (police, flagger, civilian); replies that
        see no person or are unsure do not vote."""
        roles = [r["role"] for r in replies if r["role"] in AUTH + ("civilian",)][-self.vote_k:]
        if not roles:
            return None
        return 2 * sum(x in AUTH for x in roles) > len(roles)

    def _is_auth(self, tid):
        with self._lock:
            v = list(self._votes.get(tid) or ())
        return self._role_status([r for _, _, r in v])

    def _enqueue(self, tid, job):
        with self._call_cv:
            if tid in self._pending_calls:          # superseded, not yet started -> cancelled
                self.n_cancelled += 1
                old = self._pending_calls.pop(tid)
                self._log_nolock({"kind": "call_cancelled", "track": tid, "tau": round(old["tau"], 3),
                                  "superseded_by_tau": round(job["tau"], 3)})
            while len(self._pending_calls) >= self.queue_max:   # bounded: drop the oldest unstarted request
                otid, old = self._pending_calls.popitem(last=False)
                self.n_cancelled += 1
                self._log_nolock({"kind": "call_cancelled", "track": otid, "tau": round(old["tau"], 3),
                                  "reason": "queue_bound"})
            self._call_id += 1
            job["id"] = self._call_id
            self._pending_calls[tid] = job
            self._call_cv.notify()

    def _log_nolock(self, rec):
        if self._log_fh is not None:
            self._log_fh.write(json.dumps(rec, default=str) + "\n")

    # ------------------------------------------------------------------ call workers
    def _call_loop(self):
        while not self._stop.is_set():
            with self._call_cv:
                while not self._pending_calls and not self._stop.is_set():
                    self._call_cv.wait(timeout=0.2)
                if self._stop.is_set():
                    return
                tid, job = self._pending_calls.popitem(last=False)
            w_start = time.perf_counter()
            rec = {"status": "error"}
            attempts, n429 = 0, 0
            try:
                rt, s8 = self._rt, self._s8
                a = time.perf_counter()
                crops = job["crops"] or [rt.crop_box(job["img"], job["box"], h_out=160)]
                urls = [rt.url_of(rt.strip(crops), quality=85)]
                if self.variant == "SC1":
                    urls.append(s8.client.jpeg_data_url(job["img"], 512))
                prep = time.perf_counter() - a
                svc = 0.0
                for attempts in range(1, self.retry_max + 2):
                    a = time.perf_counter()
                    r = s8.client.call(self.model, PROMPTS[self.variant], urls, timeout=self.deadline,
                                       max_tokens=self.max_tokens)
                    svc += time.perf_counter() - a
                    if r.get("status") == "ok":
                        break
                    if r.get("http_status") == 429:
                        n429 += 1
                    if r.get("http_status") not in (429, 500, 502, 503) or attempts > self.retry_max:
                        break
                    if time.perf_counter() - job["w_enq"] + self.retry_pause > self.deadline:
                        break
                    time.sleep(self.retry_pause * (0.5 + random.random()))
                parsed = parse_sc(r.get("content")) if r.get("status") == "ok" else None
                rec = {"status": "ok" if parsed else "error", "reply": parsed, "content": r.get("content"),
                       "http_status": r.get("http_status"), "prep_s": round(prep, 4), "service_s": round(svc, 3)}
            except Exception as exc:  # noqa: BLE001
                rec = {"status": "error", "error": repr(exc)}
            w_end = time.perf_counter()
            lat = w_end - job["w_enq"]                      # enqueue -> reply (queue wait + prep + service + retries)
            due = job["ready"] + lat
            expired = (due - job["tau"]) > self.deadline     # frame capture -> result usable
            with self._lock:
                self.n_calls += 1
                self.n_429 += n429
                if rec["status"] == "ok" and not expired:
                    self.n_calls_ok += 1
                    self._results.append((job["id"], tid, due, job["tau"], rec["reply"]))
                elif expired and rec["status"] == "ok":
                    self.n_calls_expired += 1
                else:
                    self.n_calls_failed += 1
            self._log({"kind": "call", "id": job["id"], "track": tid, "tau": round(job["tau"], 4),
                       "ready": round(job["ready"], 4), "due": round(due, 4), "h": round(job["h"], 1),
                       "queue_wait_s": round(w_start - job["w_enq"], 4), "wall_latency_s": round(lat, 3),
                       "attempts": attempts, "http_429": n429, "expired": expired, **rec})

    # ------------------------------------------------------------------ main loop side
    def _fuse(self, tid, g, geo, now):
        """-> list of (cls, source, tau_override or None, info).

        near range (track >= h_min px): gesture from the learned pose-window model; addressee from body orientation
        far range: the pose model is unreliable and the hosted VLM does not separate STOP from PROCEED below ~80 px
            (development benchmark). With far_mode "precaution", a fresh reply of an authority making a
            traffic-directing signal adds ONE precautionary SLOW observation (stamped with the reply's frame time):
            Reactive Control then keeps the vehicle on the stopping envelope of the boundary (floor 10 km/h) until the
            near-range model resolves the gesture (STOP escalates; PROCEED / NONE / RETARGET / exit release).
            far_mode "presence": while a confirmed authority track is live and its gesture is not yet resolved by the
            near-range model, one precautionary SLOW per emission period, stamped with the current frame (presence is
            observed now; the role comes from earlier replies). The resulting SLOW is flagged `precaution` in the
            returned state; the stage-3 controller then applies the CAUTION envelope (caution.py).
            far_mode "signal" maps the VLM signal directly (stop -> STOP, proceed -> PROCEED); "none" abstains."""
        v = [x for x in self._votes.get(tid, ()) if now - x[0] <= self.role_max_age]
        if not v:
            return [("UNOBSERVED", None, None, {"why": "no_reply"})]
        st = self._role_status([r for _, _, r in v])
        if st is None:
            return [("UNOBSERVED", None, None, {"why": "role_unknown"})]
        if not st:
            # asymmetric rule: a precaution (approach envelope only, never a directive) needs just ONE authority answer
            # among the last vote_k definitive ones - far-range role answers are noisy (development benchmark:
            # authority recognised in 56-67 % of replies below 50 px); directives still need the majority
            defin = [r["role"] for _, _, r in v if r["role"] in AUTH + ("civilian",)][-self.vote_k:]
            if (self.far_mode == "presence" and self.precaution_any and tid not in self._resolved
                    and any(x in AUTH for x in defin) and g in ("UNRELIABLE", "INCONSISTENT")):
                self._precaution_src.add(tid)
                return [("SLOW", tid, None, {"gesture_src": "vlm_precaution", "role_rule": "any_of_last_k"})]
            return [("NO_AUTHORITY", None, None, {"roles": defin})]
        # orientation (REV16-2): world shoulder yaw and 2-D shoulder width must not contradict each other.
        # yaw > threshold -> turned; yaw front-facing but width narrow (back / three-quarter views fool the yaw) ->
        # conflict -> abstain (no directive, no RETARGET); width alone only when the yaw is unavailable.
        yaw, sw = geo.get("yaw_med"), geo.get("sw_med")
        yaw_turned = yaw is not None and yaw > self.yaw_turned
        sw_turned = sw is not None and sw < self.sw_turned
        if yaw is not None and not yaw_turned and sw_turned:
            return [("UNOBSERVED", None, None, {"why": "orientation_conflict", "yaw_med": yaw, "sw_med": sw,
                                                "gesture": g})]
        turned = yaw_turned or (yaw is None and sw_turned)
        if self.assoc_rule == "pose" and turned:
            self._resolved.add(tid)
            return [("RETARGET", tid, None, {"yaw_med": geo.get("yaw_med"), "sw_med": geo.get("sw_med"), "by": "pose"})]
        if self.need_facing and g in ("STOP", "PROCEED", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT", "NONE") \
                and geo.get("yaw_med") is None:
            # the addressee is not yet established (too few poses for the orientation estimate): no directive yet
            return [("UNOBSERVED", None, None, {"why": "addressee_unknown", "gesture": g})]
        if g in ("DETOUR_LEFT", "DETOUR_RIGHT") and not self.emit_detour:
            # the observed path has no obstacle perception, so a detour cannot be placed safely by Plan Patching
            # (two development collisions after false DETOUR readings, e4/dev5 and e4/dev6): not emitted
            return [("UNOBSERVED", None, None, {"why": "detour_not_executable_observed", "gesture": g})]
        if g in ("STOP", "PROCEED", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT"):
            self._resolved.add(tid)
            if g == "SLOW":
                self._gesture_slow.add(tid)
            return [(g, tid, None, {"gesture_src": "pose", "yaw_med": geo.get("yaw_med"), "sw_med": geo.get("sw_med")})]
        if g in ("NONE",):
            self._resolved.add(tid)
            return [("NONE_SEEN", tid, None, {"gesture_src": "pose"})]
        t_app, ftau, rep = v[-1]
        if self.far_mode == "presence" and tid not in self._resolved:
            # presence precaution: the authority is visible in the current frame (track live); stamped with that frame
            self._precaution_src.add(tid)
            return [("SLOW", tid, None, {"gesture_src": "vlm_precaution", "vlm_signal": rep["signal"]})]
        if self.far_mode != "none" and now - ftau <= self.vlm_sig_age and (tid, ftau) not in self._emitted_vlm:
            signalling = rep["signal"] in ("stop", "proceed", "left", "right", "slow") or rep.get("arm_signal") == "yes"
            if self.far_mode == "precaution" and signalling:
                self._precaution_src.add(tid)
                self._emitted_vlm.add((tid, ftau))
                return [("SLOW", tid, ftau, {"gesture_src": "vlm_precaution", "vlm_signal": rep["signal"]})]
            if self.far_mode == "signal" and SIGNAL_CLASS.get(rep["signal"]):
                self._emitted_vlm.add((tid, ftau))
                return [(SIGNAL_CLASS[rep["signal"]], tid, ftau, {"gesture_src": "vlm"})]
        return [("UNOBSERVED", None, None, {"why": "no_fresh_gesture"})]

    def step(self, sim_time, speed_mps, observation, detour_done=False):
        a0 = time.perf_counter()
        if self._t_wall0 is None:
            self._t_wall0, self._t_sim0 = time.perf_counter(), sim_time
        if self.pace:
            ahead = (sim_time - self._t_sim0) - (time.perf_counter() - self._t_wall0)
            if ahead > 0:
                time.sleep(min(ahead, 0.25))
        a1 = time.perf_counter()
        img = observation.get("image")
        ts = observation.get("image_sim_timestamp")
        tau = sim_time
        if img is not None and ts is not None:
            off = float(ts) - sim_time
            if self._ts_off is None:
                self._ts_off0 = off
            if self._ts_off is None or off > self._ts_off:
                self._ts_off_changes += self._ts_off is not None and off > self._ts_off + 1e-4
                self._ts_off = off
            lag = self._ts_off - off
            self._ts_lag_frames += lag > 1e-6
            self._ts_lag_max = max(self._ts_lag_max, lag)
            tau = min(sim_time, float(ts) - self._ts_off)
            if self._last_ts is None or float(ts) > self._last_ts:
                self._last_ts, self._last_fresh = float(ts), tau
            if sim_time > 5.0 and self._ts_off_5s is None:
                self._ts_off_5s = self._ts_off
        if img is not None:                       # latest-frame scheduling: replace an unstarted frame
            try:
                self._frame_q.get_nowait()
                self.n_replaced += 1
            except queue.Empty:
                pass
            try:
                self._frame_q.put_nowait((float(tau), float(sim_time), time.perf_counter(), img))
                self.n_offered += 1
            except queue.Full:
                pass
        self._speed_log.append((sim_time, float(speed_mps)))
        applied = []
        with self._lock:
            keep = []
            for cid, tid, due, ftau, rep in self._results:
                if sim_time + 1e-9 >= due:
                    self._votes.setdefault(tid, collections.deque(maxlen=12)).append((sim_time, ftau, rep))
                    applied.append((cid, due))
                else:
                    keep.append((cid, tid, due, ftau, rep))
            self._results = keep
            latest = dict(self._latest)
            lost, self._lost_events = self._lost_events, []
            aliases, self._aliases = self._aliases, []
        for o, n, conf in aliases:
            ok = self.m.alias(o, n, conf)
            self._log({"kind": "alias_apply", "old": o, "new": n, "confidence": conf, "accepted": bool(ok),
                       "t": round(sim_time, 3)})
        for cid, due in applied:
            self._log({"kind": "call_apply", "id": cid, "due": round(due, 4), "rho": round(sim_time, 4)})
        if self._next_emit is None:
            self._next_emit = sim_time
        if sim_time + 1e-9 >= self._next_emit:
            self._next_emit += self.period_s
            live = {tid: x for tid, x in latest.items() if sim_time - x[0] <= 1.0}
            if not live:
                self._pending.append((sim_time, "NO_AUTHORITY", None, sim_time, {"why": "no_live_track"}))
            for tid, (ltau, g, box, geo, lat, ready) in live.items():
                for cls, src, tau_o, info in self._fuse(tid, g, geo, sim_time):
                    t_obs = ltau if tau_o is None else tau_o
                    self._pending.append((max(ready, t_obs), cls, src, t_obs,
                                          {"track": tid, "gesture": g, "box": [round(x, 1) for x in box], **geo,
                                           "vision_latency_s": round(lat, 3), **info}))
        for ready, tid, kind, ev, ftau in lost:      # stamped with the frame at which the loss was classified
            if kind == "EXIT":
                t0 = ftau - float(ev.get("lost_for_s") or 0.0) - 1.0
                prog = sum(v * 0.05 for ts, v in self._speed_log if t0 <= ts <= ftau)
                if prog < self.exit_min_progress:          # the vehicle did not advance: not a pass
                    kind = "OCCLUDED"
                    ev = dict(ev, exit_downgraded=True, ego_progress_m=round(prog, 2))
                else:
                    ev = dict(ev, ego_progress_m=round(prog, 2))
            cls = "LOST_EXIT" if kind == "EXIT" else "LOST_OCCLUDED"
            self._pending.append((ready, cls, tid, ftau, {"track": tid, "last_box": ev.get("last_box"),
                                                          "lost_for_s": ev.get("lost_for_s"),
                                                          "ego_progress_m": ev.get("ego_progress_m"),
                                                          "exit_downgraded": ev.get("exit_downgraded", False)}))
        arrivals, keep = [], []
        for due, cls, src, t_obs, info in self._pending:
            if sim_time + 1e-9 >= due:
                self._q += 1
                arrivals.append(self._Obs(self._q, src, cls, round(t_obs, 4), round(max(sim_time, t_obs), 4)))
                self._log({"kind": "obs", "q": self._q, "cls": cls, "source": src, "tau": round(t_obs, 3),
                           "rho": round(sim_time, 3), "due": round(due, 4), **info})
                self.last_class = cls
            else:
                keep.append((due, cls, src, t_obs, info))
        self._pending = keep
        a2 = time.perf_counter()
        before = self.m.constraint()
        self.m.step(round(sim_time, 4), arrivals, float(speed_mps), detour_done=detour_done)
        a3 = time.perf_counter()
        snap = self.m.snapshot()
        con = self.m.constraint()
        if con != before:
            self._log({"kind": "state", "t": round(sim_time, 3), "from": before, "to": con, "mode": snap["mode"],
                       "rows": [r.get("row") for r in self.m.records[-len(arrivals) - 1:]]})
        self._tick_timing = {"pace_sleep_s": round(a1 - a0, 4), "channel_main_s": round(a2 - a1, 4),
                             "manager_s": round(a3 - a2, 5)}
        srcs = set(snap.get("sources") or ())
        precaution = (con == "SLOW" and bool(srcs) and srcs <= self._precaution_src
                      and not (srcs & self._gesture_slow))
        return {"constraint": con, "mode": snap["mode"], "obs_class": self.last_class, "new_obs": bool(arrivals),
                "n_arrivals": len(arrivals), "precaution": precaution, "timing": self._tick_timing}
