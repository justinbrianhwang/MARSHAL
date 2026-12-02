"""Recorded-stream directive source with a selectable decision rule (P2 control replay).

Same delivery as the frozen replay channel (c2_stage3/framework/replay_channel.py): every recorded `obs` record is
delivered at its recorded tick (rho), accepted aliases at their recorded time. The directive state is computed by the
rule named in recognizer["decision_rule"] (c2_stage4/postaudit/p2/decision_replay.py: B0, B1:k_on,k_off, B2-B5,
ABL_*), so all rules see the identical stream and drive the identical adapter. Nothing else is read (no image, no
simulator state).

Precaution flag (selects the CAUTION envelope in the Stage-3 adapter), for every rule alike: the active constraint is
SLOW and every reading that supported it (since it was last activated) is a precaution reading (gesture_src
net_precaution / vlm_precaution).

Limit (as for the frozen replay): the stream is what the camera saw along the recorded live trajectory.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

WS = Path(__file__).resolve().parents[3]
P2 = WS / "c2_stage4" / "postaudit" / "p2"
if str(P2) not in sys.path:
    sys.path.insert(0, str(P2))


class ReplayRuleChannel:
    def __init__(self, rcfg):
        import decision_replay as dr
        self.rcfg = dict(rcfg)
        self.src_log = Path(self.rcfg["replay_from"])
        ep = self.src_log.parent.parent
        self.s = dr.load_stream(ep)
        self.rule_name = self.rcfg["decision_rule"]
        self.rule = dr.make(self.rule_name, self.s)
        self.stream, self.aliases = self.s["obs"], self.s["aliases"]
        self._i = self._ia = 0
        self.period_s = 0.5
        self.last_class = None
        self._support_pre = None          # None = no active constraint; True/False = only precaution readings so far
        self._prev = None
        self._log_fh = None
        self.pace = bool(self.rcfg.get("pace_realtime", True))
        self._t_wall0 = self._t_sim0 = None
        self._src_sha = hashlib.sha256(self.src_log.read_bytes()).hexdigest()

    def set_officer(self, officer_ref):
        return None

    def setup(self, world, ego, carla, episode_dir):
        d = os.path.join(episode_dir, "c2_intervention")
        os.makedirs(d, exist_ok=True)
        self._log_fh = open(os.path.join(d, "recognition_log.jsonl"), "w", encoding="utf-8")
        self._log({"kind": "config", "channel": "replay_rule", "decision_rule": self.rule_name,
                   "replay_from": str(self.src_log), "replay_from_sha256": self._src_sha, "n_obs": len(self.stream),
                   "channel_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest(),
                   "rules_sha256": hashlib.sha256((P2 / "decision_replay.py").read_bytes()).hexdigest(),
                   "limit": "stream recorded along the live trajectory; decision-rule comparison only"})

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
            self.rule.alias(self.aliases[self._ia])
            self._ia += 1
        arr = []
        while self._i < len(self.stream) and self.stream[self._i]["rho"] <= t + 1e-9:
            arr.append(self.stream[self._i])
            self._i += 1
        con = self.rule.step(t, arr, float(speed_mps))
        if con is None:
            self._support_pre = None
        else:
            sup = [r for r in arr if r["cls"] == con]
            if con != self._prev or self._support_pre is None:
                self._support_pre = all(r.get("gesture_src") in ("net_precaution", "vlm_precaution") for r in sup) \
                    if sup else False
            elif sup:
                self._support_pre = self._support_pre and all(
                    r.get("gesture_src") in ("net_precaution", "vlm_precaution") for r in sup)
        for r in arr:
            self.last_class = r["cls"]
            self._log({"kind": "obs", "replayed": True, **{k: r.get(k) for k in ("q", "cls", "source", "tau", "rho",
                                                                                   "gesture_src", "track")},
                       "rho_replay": t})
        if con != self._prev:
            self._log({"kind": "state", "t": t, "from": self._prev, "to": con, "rule": self.rule_name})
        self._prev = con
        return {"constraint": con, "mode": "ACTIVE" if con else "IDLE", "obs_class": self.last_class,
                "new_obs": bool(arr), "n_arrivals": len(arr),
                "precaution": bool(con == "SLOW" and self._support_pre)}
