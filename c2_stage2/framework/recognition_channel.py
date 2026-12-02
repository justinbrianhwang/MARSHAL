"""Observed directive source for E4: dash camera -> asynchronous recognition -> C7 directive-state manager.

Non-privileged: the only inputs are the ego dash-camera frames in the observation (`image`, `image_sim_timestamp`)
and the ego speed. The officer reference the scenario runner offers (`set_officer`) is ignored.

Pipeline (one worker thread, never blocks the simulation loop):
  frame -> person detector (local) -> image-only tracker -> per-track pose (local) -> temporal gesture classifier
  over the last `window_s` of that track (recog/gesture_temporal.py, frozen parameters) -> fused with the track's
  authority role from a hosted VLM query (second worker thread, S8 schema, one query per track every
  `role_period_s`) -> observation class with source = track id.

Timing: an observation captured at sim time tau (the frame's sensor timestamp) whose processing took L seconds of
wall time is delivered to the manager at the first tick with sim_time >= tau + L (rho = that tick). The simulation is
never paused for inference; `pace_realtime` only keeps the simulation from running faster than wall-clock time,
so a delivered result is never earlier than it could exist on a real vehicle.

Every recogniser output is logged to <episode>/c2_intervention/recognition_log.jsonl.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(WS / "c2_stage2" / "recog"))


class _SidecarPose:
    """PoseRunner interface; MediaPipe runs in a sidecar process (recog/pose_server.py) under the interpreter that
    produced the development poses. Same crop (pose_tracks.crop_for_pose) and the same landmark conversion."""

    def __init__(self, pose_mod, python_exe):
        import subprocess
        self.m = pose_mod
        self.p = subprocess.Popen([python_exe, str(WS / "c2_stage2" / "recog" / "pose_server.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, bufsize=1)
        hello = json.loads(self.p.stdout.readline())
        self.version = hello.get("mediapipe")

    def run(self, img, box):
        import base64
        c, (X0, Y0, s) = self.m.crop_for_pose(img, box)
        c = c.convert("RGB")
        W, H = c.size
        self.p.stdin.write(json.dumps({"w": W, "h": H, "rgb": base64.b64encode(c.tobytes()).decode()}) + "\n")
        self.p.stdin.flush()
        r = json.loads(self.p.stdout.readline())
        if r["lm"] is None:
            return None, None, r["lat"]
        lm, wl = r["lm"], r["wl"]
        pose = {n: [round(X0 + lm[k][0] * W / s, 1), round(Y0 + lm[k][1] * H / s, 1), round(lm[k][2], 3)]
                for k, n in self.m.NAMES.items()}
        world = {n: [round(wl[k][0], 4), round(wl[k][1], 4), round(wl[k][2], 4)] for k, n in self.m.NAMES.items()}
        return pose, world, r["lat"]

    def close(self):
        try:
            self.p.stdin.close()
            self.p.terminate()
        except Exception:  # noqa: BLE001
            pass


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


class ObservedDirectiveChannel:
    def __init__(self, config_id="C7", rcfg=None):
        rcfg = dict(rcfg or {})
        here = WS / "c2" / "adapters"
        if str(here) not in sys.path:
            sys.path.insert(0, str(here))
        from directive import _load_manager_v2   # noqa: E402  (frozen C7 parameters)
        DSM, self._Obs, configs = _load_manager_v2()
        self.config_id = config_id
        self.params = configs[config_id]
        if rcfg.get("identity_aware", True):
            from dataclasses import replace
            self.params = replace(self.params, identity_aware=True)
        self.m = DSM(self.params)
        self.period_s = float(rcfg.get("period_s", 0.5))
        self.window_s = float(rcfg.get("window_s", 1.0))
        self.role_period_s = float(rcfg.get("role_period_s", 3.0))
        self.role_model = rcfg.get("role_model", "qwen25")
        self.n_role_workers = int(rcfg.get("role_workers", 1))          # parallel role queries (queue never grows)
        self.parallel_calls = bool(rcfg.get("parallel_role_calls", False))  # S8 and TC6 issued concurrently
        self.role_last_k = int(rcfg.get("role_last_k", 0))               # 0: majority over all successful queries
        self.role_max_age_s = float(rcfg.get("role_max_age_s", 9.0))     # role state expiry
        self.n_role_queries = self.n_role_failed = 0
        self.pace = bool(rcfg.get("pace_realtime", True))
        self.gt = _load("gesture_temporal", WS / "c2_stage2" / "recog" / "gesture_temporal.py")
        import pickle
        self.rcfg = dict(rcfg)
        self._gm_path = str(WS / rcfg["gesture_model"]) if "gesture_model" in rcfg else str(
            WS / "c2_stage2" / "recog" / "frozen" / "gesture_model_runtime.pkl")
        import hashlib
        self._gm_sha = hashlib.sha256(open(self._gm_path, "rb").read()).hexdigest()
        gm = pickle.load(open(self._gm_path, "rb"))
        self.gmodel, self.gkeys, self.h_min = gm["model"], gm["keys"], float(gm["h_min"])
        self.role_rule = rcfg.get("role_rule", "agree")      # "agree": authority only if S8 and TC6 both say so;
        # "track_majority": causal majority over every S8 and TC6 role/target reply received for this track so far
        self._votes = {}
        self._crops = {}             # track id -> list of (tau, crop image) for the temporal-crop role query
        self.last_class = None
        self._q = 0
        self._pending = []           # (deliver_at_sim, Observation, log record)
        self._lock = threading.Lock()
        self._frame_q = queue.Queue(maxsize=1)
        self._role_q = queue.Queue()
        self._roles = {}             # track id -> (role, target, t_result)
        self._role_asked = {}
        self._hist = {}              # track id -> list of (tau, pose, box)
        self._latest = {}            # track id -> (tau, class, features)
        self._next_emit = None
        self._stop = threading.Event()
        self._t_wall0 = self._t_sim0 = None
        self._ts_off = None          # camera timestamp (world time) minus episode sim_time
        self._ts_off0 = self._ts_off_5s = None
        self._last_ts = self._last_fresh = None
        self.n_frames_offered = self.n_frames_processed = self._role_id = 0
        self._ts_off_changes = self._ts_lag_frames = 0
        self._ts_lag_max = 0.0
        self._log_fh = None
        self.alias_events = []

    # the runner offers the officer actor to every channel; the observed channel must not use it
    def set_officer(self, officer_ref):
        return None

    def setup(self, world, ego, carla, episode_dir):
        d = os.path.join(episode_dir, "c2_intervention")
        os.makedirs(d, exist_ok=True)
        self._log_fh = open(os.path.join(d, "recognition_log.jsonl"), "w", encoding="utf-8")
        self._log({"kind": "config", "resolved": {k: (str(v) if not isinstance(v, (int, float, bool)) else v)
                                                  for k, v in self.rcfg.items()},
                   "role_rule": self.role_rule, "h_min": self.h_min, "gesture_model": self._gm_path,
                   "gesture_model_sha256": self._gm_sha,
                   "channel_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest()})
        self._worker = threading.Thread(target=self._vision_loop, daemon=True)
        self._role_workers = [threading.Thread(target=self._role_loop, daemon=True) for _ in range(self.n_role_workers)]
        self._worker.start()
        for w in self._role_workers:
            w.start()

    def close(self):
        self._stop.set()
        if getattr(self, "_pose_rt", None) is not None and hasattr(self._pose_rt, "close"):
            self._pose_rt.close()
        self._log({"kind": "summary", "role_queries_completed": self.n_role_queries,
                   "role_queries_failed": self.n_role_failed,
                   "role_failure_fraction": round(self.n_role_failed / self.n_role_queries, 3)
                   if self.n_role_queries else None,
                   "camera_time_offset_s": self._ts_off, "camera_offset_increases": self._ts_off_changes,
                   "camera_offset_drift_s": None if self._ts_off is None else round(self._ts_off - self._ts_off0, 6),
                   "camera_offset_increase_after_5s_s": None if self._ts_off_5s is None
                   else round(self._ts_off - self._ts_off_5s, 6),
                   "last_fresh_frame_tau_s": self._last_fresh,
                   "frames_offered": self.n_frames_offered, "frames_processed": self.n_frames_processed,
                   "frames_older_than_tick": self._ts_lag_frames, "max_frame_age_s": round(self._ts_lag_max, 4)})
        if self._log_fh is not None:
            self._log_fh.flush()
            self._log_fh.close()
            self._log_fh = None

    def _log(self, rec):
        if self._log_fh is not None:
            with self._lock:
                self._log_fh.write(json.dumps(rec, default=str) + "\n")

    # ------------------------------------------------------------ workers
    def _vision_loop(self):
        s8 = _load("s8_rt", WS / "c2" / "recognition" / "s8.py")
        trk_mod = _load("trk_rt", WS / "c2" / "e1_dev2" / "tracker.py")
        pose_mod = _load("pose_rt", WS / "c2_stage2" / "recog" / "pose_tracks.py")
        det = s8.Detector()
        self._rt = _load("run_temporal_rt", WS / "c2_stage2" / "recog" / "run_temporal.py")
        tracker = trk_mod.MultiPersonTracker()
        pose = _SidecarPose(pose_mod, self.rcfg["pose_python"]) if self.rcfg.get("pose_python") else pose_mod.PoseRunner()
        self._pose_rt = pose
        self._s8 = s8
        from PIL import Image
        while not self._stop.is_set():
            try:
                tau, t_enq, wq, arr = self._frame_q.get(timeout=0.2)   # t_enq: sim time offered, wq: wall time
            except queue.Empty:
                continue
            self.n_frames_processed += 1
            role_jobs = []
            img = Image.fromarray(arr[:, :, :3][:, :, ::-1]) if arr.shape[2] >= 3 else Image.fromarray(arr)
            persons, _ = det.persons(img, min_score=0.5)
            tracks, events = tracker.update([b for _, b in persons], img)
            for ev in events:
                self.alias_events.append((tau, ev))
            out = []
            # parity with the evaluated offline arm: the three largest tracked persons (detector score >= 0.5)
            tracks = sorted(tracks, key=lambda t: -(t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]))[:3]
            for t in tracks:
                tid = t["track_id"]
                p, wl, _ = pose.run(img, t["box"])
                h = self._hist.setdefault(tid, [])
                h.append((tau, p, t["box"]))
                while h and h[0][0] < tau - self.window_s - 1e-6:
                    h.pop(0)
                feats = self.gt.window_features(h)
                if feats.get("h", 0.0) < self.h_min or "sdx" not in feats:
                    g = "UNRELIABLE"
                else:
                    import numpy as np
                    g = str(self.gmodel.predict(np.array([[feats.get(k, np.nan) for k in self.gkeys]], float))[0])
                out.append((tid, g, feats, t["box"]))
                cr = self._crops.setdefault(tid, [])
                cr.append((tau, self._rt.crop_box(img, t["box"])))
                while cr and cr[0][0] < tau - 1.6:
                    cr.pop(0)
                if tid not in self._role_asked or tau - self._role_asked[tid] >= self.role_period_s:
                    self._role_asked[tid] = tau
                    picks, last = [], None
                    for ct, c in cr:          # six crops ~0.3 s apart over the last 1.5 s
                        if last is None or ct - last >= 0.25:
                            picks.append(c)
                            last = ct
                    role_jobs.append((tid, tau, img, t["box"], persons[t["box_index"]][0], picks[-6:]))
            lat = time.perf_counter() - wq        # offer -> whole frame processed (includes queue wait)
            ready = t_enq + lat                    # sim time at which this frame's vision result exists
            with self._lock:
                for tid, g, feats, box in out:
                    self._latest[tid] = (tau, g, feats, box, lat, ready)
                self._vision_lat = lat
            # role queries start when the whole frame has been processed (as in the replay: role start = vision done)
            for job in role_jobs:
                self._role_id += 1
                self._role_q.put((self._role_id, ready) + job + (time.perf_counter(),))

    def _role_loop(self):
        while not self._stop.is_set():
            try:
                rid, ready, tid, tau, img, box, score, crops, w0 = self._role_q.get(timeout=0.2)  # w0: enqueue wall
            except queue.Empty:
                continue
            try:
                rt = self._rt
                urls = [self._s8.client.jpeg_data_url(img, 512), rt.url_of(rt.strip(crops))] if crops else None

                def _s8():   # same failure policy as the temporal call: retry rate limits / server errors
                    for k in range(4):
                        r = self._s8.recognise(None, img, self.role_model, box=box, det_score=score, det_latency=0.0,
                                               timeout=30.0)
                        if r.get("status") == "ok" or r.get("http_status") not in (429, 502, 503):
                            break
                        time.sleep(2 ** k)
                    return r

                def _tc6():
                    return rt.fields({}, rt.call_retry(self.role_model, rt.PROMPT_TC6, urls, 0)) if urls else {
                        "status": "skip"}
                if self.parallel_calls:
                    t2 = {}
                    th = threading.Thread(target=lambda: t2.update(r=_tc6()), daemon=True)
                    th.start()
                    r1 = _s8()
                    th.join()
                    r2 = t2.get("r", {"status": "error"})
                else:
                    r1, r2 = _s8(), _tc6()
                auth = ("traffic_police_officer", "flagger")
                ok = r1.get("status") == "ok" and r2.get("status") == "ok"
                if self.role_rule == "agree":
                    role = "traffic_police_officer" if (r1.get("p_role") in auth and r2.get("p_role") in auth) else (
                        r1.get("p_role") if r1.get("p_role") not in auth else r2.get("p_role"))
                else:
                    role = r2.get("p_role")
                tgt = "no" if "no" in (r1.get("p_target"), r2.get("p_target")) else r2.get("p_target")
                rec = {"status": "ok" if ok else "error", "p_role": role, "p_target": tgt,
                       "s8_role": r1.get("p_role"), "tc6_role": r2.get("p_role"),
                       "s8_target": r1.get("p_target"), "tc6_target": r2.get("p_target"), "s8_content": r1.get("content"),
                       "content": r2.get("content"), "p_meaning": r2.get("p_meaning")}
            except Exception as exc:  # noqa: BLE001
                rec = {"status": "error", "error": repr(exc)}
            lat = time.perf_counter() - w0          # includes queue waiting (enqueue -> result)
            with self._lock:
                self._role_results = getattr(self, "_role_results", [])
                self._role_results.append((rid, tid, ready + lat, rec))
            self._log({"kind": "role", "id": rid, "track": tid, "tau": tau, "ready": round(ready, 4),
                       "due": round(ready + lat, 4), "wall_latency_s": round(lat, 3),
                       "status": rec.get("status"), "p_role": rec.get("p_role"), "p_target": rec.get("p_target"),
                       "s8_role": rec.get("s8_role"), "tc6_role": rec.get("tc6_role"),
                       "p_meaning": rec.get("p_meaning"), "content": rec.get("content"),
                       "s8_content": rec.get("s8_content"), "error": rec.get("error")})

    # ------------------------------------------------------------ main-loop side
    def _fuse(self, tid, g, now_tau):
        role = self._roles.get(tid)
        if role is None or now_tau - role[2] > self.role_max_age_s:   # role expires without a recent success
            return "UNOBSERVED", None
        r, tgt = role[0], role[1]
        if r not in ("traffic_police_officer", "flagger"):
            return "NO_AUTHORITY", None
        if tgt == "no":
            return "OTHER_TARGET", None
        if g in (None, "NONE"):
            return "NONE_SEEN", tid
        if g == "UNRELIABLE":
            return "UNOBSERVED", None
        if g in ("STOP", "PROCEED", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT"):
            return g, tid
        return "UNOBSERVED", None

    def step(self, sim_time, speed_mps, observation, detour_done=False):
        if self._t_wall0 is None:
            self._t_wall0, self._t_sim0 = time.perf_counter(), sim_time
        if self.pace:   # never faster than real time
            ahead = (sim_time - self._t_sim0) - (time.perf_counter() - self._t_wall0)
            if ahead > 0:
                time.sleep(min(ahead, 0.25))
        img = observation.get("image")
        ts = observation.get("image_sim_timestamp")
        tau = sim_time
        if img is not None and ts is not None:
            # The camera timestamp is absolute world time; sim_time counts from the episode start on the same tick
            # clock. Offset = running max of (ts - sim_time): a frame is never newer than the tick, so the max is the
            # tick offset, and an early under-estimate only makes tau later (later delivery), never earlier.
            off = float(ts) - sim_time
            if self._ts_off is None:
                self._ts_off0 = off
            if self._ts_off is None or off > self._ts_off:
                self._ts_off_changes += self._ts_off is not None and off > self._ts_off + 1e-4  # ignore float noise
                self._ts_off = off
            lag = self._ts_off - off
            self._ts_lag_frames += lag > 1e-6
            self._ts_lag_max = max(self._ts_lag_max, lag)
            tau = min(sim_time, float(ts) - self._ts_off)
            if self._last_ts is None or float(ts) > self._last_ts:     # a new camera frame (not a repeated one)
                self._last_ts, self._last_fresh = float(ts), tau
            if sim_time > 5.0 and self._ts_off_5s is None:
                self._ts_off_5s = self._ts_off
        if img is not None and self._frame_q.empty():
            try:
                self._frame_q.put_nowait((float(tau), float(sim_time), time.perf_counter(), img))
                self.n_frames_offered += 1
            except queue.Full:
                pass
        # role results become usable at tau + wall latency
        with self._lock:
            rr = getattr(self, "_role_results", [])
            keep = []
            applied = []
            for rid, tid, due, rec in rr:
                if sim_time + 1e-9 >= due:
                    applied.append((rid, due))
                    if self.role_rule == "track_majority":
                        # failure policy: only a query whose two replies both succeeded adds votes
                        if rec.get("status") == "ok" and rec.get("s8_role") and rec.get("tc6_role"):
                            q = self._votes.setdefault(tid, [])
                            q.append([(rl in ("traffic_police_officer", "flagger"), tg == "no") for rl, tg in
                                      ((rec.get("s8_role"), rec.get("s8_target")),
                                       (rec.get("tc6_role"), rec.get("tc6_target")))])
                            v = [x for qq in (q[-self.role_last_k:] if self.role_last_k else q) for x in qq]
                            self._roles[tid] = ("traffic_police_officer" if 2 * sum(x[0] for x in v) > len(v)
                                                else "civilian", "no" if 2 * sum(x[1] for x in v) > len(v) else "yes",
                                                sim_time)
                        self.n_role_queries += 1
                        # failed = the query added no vote (either call unsuccessful or a role field missing)
                        self.n_role_failed += not (rec.get("status") == "ok" and rec.get("s8_role")
                                                   and rec.get("tc6_role"))
                    elif rec.get("status") == "ok":
                        self._roles[tid] = (rec.get("p_role"), rec.get("p_target"), sim_time)
                else:
                    keep.append((rid, tid, due, rec))
            self._role_results = keep
            latest = dict(self._latest)
        for rid, due in applied:
            self._log({"kind": "role_apply", "id": rid, "due": round(due, 4), "rho": round(sim_time, 4)})
        # emit one observation per track every period, delivered at tau + vision latency
        arrivals = []
        if self._next_emit is None:
            self._next_emit = sim_time
        if sim_time + 1e-9 >= self._next_emit:
            self._next_emit += self.period_s
            if not latest:
                self._pending.append((sim_time, "NO_AUTHORITY", None, sim_time, {}))
            for tid, (ltau, g, feats, box, lat, ready) in latest.items():
                if sim_time - ltau > 1.0:      # stale track: not observed in the last second
                    continue
                cls, src = self._fuse(tid, g, sim_time)
                self._pending.append((ready, cls, src, ltau, {"track": tid, "gesture": g, "box": box,
                                                              "vision_latency_s": round(lat, 3),
                                                              "due": round(ready, 4)}))
        keep = []
        for due, cls, src, ltau, info in self._pending:
            if sim_time + 1e-9 >= due:
                self._q += 1
                arrivals.append(self._Obs(self._q, src, cls, round(ltau, 4), round(max(sim_time, ltau), 4)))
                self._log({"kind": "obs", "q": self._q, "cls": cls, "source": src, "tau": round(ltau, 3),
                           "rho": round(sim_time, 3), **info})
                self.last_class = cls
            else:
                keep.append((due, cls, src, ltau, info))
        self._pending = keep
        for tau_a, ev in self.alias_events:
            if hasattr(self.m, "alias"):
                self.m.alias(ev["old"], ev["new"], ev["confidence"])
        self.alias_events = []
        self.m.step(round(sim_time, 4), arrivals, float(speed_mps), detour_done=detour_done)
        snap = self.m.snapshot()
        return {"constraint": self.m.constraint(), "mode": snap["mode"], "obs_class": self.last_class,
                "new_obs": bool(arrivals), "n_arrivals": len(arrivals)}
