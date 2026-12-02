"""Recorded-stream directive source: replays the recognition-output stream of a live observed episode into the same
directive-state manager v3, so that different intervention mechanisms (conditions C, D, E, F) can be compared on an
IDENTICAL recognition stream (isolates the mechanism from recognition variability).

Input: `<source episode>/c2_intervention/recognition_log.jsonl` of a live v6 episode (same system, scenario, seed).
Every `obs` record (class, source track, capture time tau) is delivered at the tick at which it was delivered in the
live run (its recorded `rho`); every accepted tracker alias is re-applied at its recorded time. Nothing else is read
(no image, no simulator state). The manager parameters are the ones recorded in the source episode's config record.

Limit (stated in every log): the replayed stream is what the recogniser saw along the LIVE episode's trajectory; when a
mechanism changes the trajectory, the camera would have seen something else. Replay runs are therefore a controlled
mechanism comparison, reported separately from live runs; they are never pooled with them.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


class ReplayDirectiveChannel:
    def __init__(self, config_id="C7", rcfg=None):
        import manager_v3 as mv3
        rcfg = dict(rcfg or {})
        self.rcfg = rcfg
        self.src_log = Path(rcfg["replay_from"])
        recs = [json.loads(line) for line in open(self.src_log, encoding="utf-8")]
        cfg = next(r for r in recs if r.get("kind") == "config")
        mp = dict(cfg["manager_params"])
        mp["theta"] = tuple(tuple(x) for x in mp["theta"])
        self.params = mv3.Params(**mp)
        self.m = mv3.DirectiveStateManager(self.params)
        self._Obs = mv3.Observation
        self.config_id = config_id
        self.period_s = 0.5
        self.stream = sorted((r for r in recs if r.get("kind") == "obs"), key=lambda r: (r["rho"], r["q"]))
        self.aliases = sorted((r for r in recs if r.get("kind") == "alias_apply" and r.get("accepted")),
                              key=lambda r: r["t"])
        self._i = self._ia = 0
        self._precaution_src, self._gesture_slow = set(), set()
        self.last_class = None
        self._log_fh = None
        self._src_sha = hashlib.sha256(self.src_log.read_bytes()).hexdigest()
        self.pace = bool(rcfg.get("pace_realtime", True))   # same wall-clock regime as the live runs (VLM timing)
        self._t_wall0 = self._t_sim0 = None

    def set_officer(self, officer_ref):
        return None

    def setup(self, world, ego, carla, episode_dir):
        d = os.path.join(episode_dir, "c2_intervention")
        os.makedirs(d, exist_ok=True)
        self._log_fh = open(os.path.join(d, "recognition_log.jsonl"), "w", encoding="utf-8")
        self._log({"kind": "config", "channel": "replay", "replay_from": str(self.src_log),
                   "replay_from_sha256": self._src_sha, "n_obs": len(self.stream),
                   "channel_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest(),
                   "manager_sha256": hashlib.sha256((HERE / "manager_v3.py").read_bytes()).hexdigest(),
                   "manager_params": {k: (list(v) if isinstance(v, tuple) else v) for k, v in self.params.__dict__.items()},
                   "limit": "stream recorded along the live trajectory; mechanism comparison only"})

    def _log(self, rec):
        if self._log_fh is not None:
            self._log_fh.write(json.dumps(rec, default=str) + "\n")

    def close(self):
        self._log({"kind": "summary", "replayed_obs": self._i, "n_obs": len(self.stream)})
        if self._log_fh is not None:
            self._log_fh.close()
            self._log_fh = None

    def step(self, sim_time, speed_mps, observation, detour_done=False):
        if self._t_wall0 is None:
            self._t_wall0, self._t_sim0 = time.perf_counter(), sim_time
        if self.pace:
            ahead = (sim_time - self._t_sim0) - (time.perf_counter() - self._t_wall0)
            if ahead > 0:
                time.sleep(min(ahead, 0.25))
        t = round(sim_time, 4)
        while self._ia < len(self.aliases) and self.aliases[self._ia]["t"] <= t + 1e-9:
            a = self.aliases[self._ia]
            self.m.alias(a["old"], a["new"], a["confidence"])
            self._ia += 1
        arrivals = []
        while self._i < len(self.stream) and self.stream[self._i]["rho"] <= t + 1e-9:
            r = self.stream[self._i]
            arrivals.append(self._Obs(r["q"], r["source"], r["cls"], r["tau"], max(t, r["tau"])))
            if r["cls"] == "SLOW":
                (self._precaution_src if r.get("gesture_src") == "vlm_precaution" else self._gesture_slow).add(
                    r["source"])
            self._log({"kind": "obs", "replayed": True, **{k: r.get(k) for k in ("q", "cls", "source", "tau", "rho",
                                                                                   "gesture_src", "track")},
                       "rho_replay": t, "replay_delay_s": round(t - r["rho"], 4)})
            self.last_class = r["cls"]
            self._i += 1
        before = self.m.constraint()
        self.m.step(t, arrivals, float(speed_mps), detour_done=detour_done)
        con = self.m.constraint()
        snap = self.m.snapshot()
        if con != before:
            self._log({"kind": "state", "t": t, "from": before, "to": con, "mode": snap["mode"]})
        srcs = set(snap.get("sources") or ())
        precaution = (con == "SLOW" and bool(srcs) and srcs <= self._precaution_src
                      and not (srcs & self._gesture_slow))
        return {"constraint": con, "mode": snap["mode"], "obs_class": self.last_class, "new_obs": bool(arrivals),
                "n_arrivals": len(arrivals), "precaution": precaution}
