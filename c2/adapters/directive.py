"""Controlled directive source + persistent directive state (E3).

PRIVILEGED CONTROLLED INPUT. The source reads the scene director's live state (gesture, onset, duration, target
relation, presence) from the simulator and turns it into perfect, zero-latency observations at a fixed period. It
stands in for a recogniser so that recognition accuracy cannot confound the Reactive-Control vs Plan-Patching
comparison. Every condition that uses it is labelled privileged.

The observations go through the frozen round-1 directive-state manager (configuration C2 by default), so acceptance,
STOP persistence and explicit release follow the specified rules (STOP is released only by PROCEED from every
member or by NONE_SEEN spanning T_rel, never by the gesture merely ending).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

E2 = Path(__file__).resolve().parents[3] / "MARSHAL_area_all" / "reports" / "c2_e1e2_implementation_20261127"


def _load_manager():
    if str(E2) not in sys.path:
        sys.path.insert(0, str(E2))
    if str(E2 / "replay") not in sys.path:
        sys.path.insert(0, str(E2 / "replay"))
    from directive_state.manager import DirectiveStateManager, Observation  # noqa: E402
    from run_replay import CONFIGS  # noqa: E402  (frozen C1, C2, C3)
    return DirectiveStateManager, Observation, CONFIGS


GESTURE_TO_CLASS = {"STOP": "STOP", "HOLD": "STOP", "PROCEED": "PROCEED", "SLOW": "SLOW",
                    "LEFT": "DETOUR_LEFT", "RIGHT": "DETOUR_RIGHT"}


def _load_manager_v2():
    """Round-2 manager (c2/e2_round2/manager_v2.py) with configuration C7: C4 thresholds (theta STOP = 2) and the
    period-independent NONE_SEEN release (duration coverage >= T_rel). Selected on development streams."""
    here = Path(__file__).resolve().parents[1] / "e2_round2"
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    import manager_v2 as mv2  # noqa: E402
    theta = (("STOP", 2.0), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0), ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))
    return mv2.DirectiveStateManager, mv2.Observation, {"C7": mv2.Params(theta=theta, duration_release=True)}


class ControlledDirectiveChannel:
    """Truth -> observation class every `period_s`; manager -> constraint every tick."""

    def __init__(self, config_id: str = "C2", period_s: float = 0.5, source_id: str = "director_1"):
        DSM, self._Obs, configs = _load_manager_v2() if config_id == "C7" else _load_manager()
        self.config_id = config_id
        self.params = configs[config_id]
        self.m = DSM(self.params)
        self.period_s = float(period_s)
        self.source_id = source_id
        self.officer = None
        self._next_t = None
        self._q = 0
        self.last_class = None
        self.last_truth = {}

    def set_officer(self, officer_ref):
        self.officer = officer_ref

    def truth(self, sim_time: float) -> dict:
        """Live director state. Privileged."""
        ref = self.officer
        if ref is None:
            return {"present": False}
        try:
            actor = ref.get_actor()
        except Exception:  # noqa: BLE001
            actor = None
        if actor is None or not bool(getattr(actor, "is_alive", True)):
            return {"present": False}
        try:
            meta = ref.get_metadata() or {}
        except Exception:  # noqa: BLE001
            meta = {}
        g = str(meta.get("gesture_id") or "IDLE").upper()
        onset, dur = meta.get("onset_time"), meta.get("duration")
        active = (g not in ("IDLE", "UNKNOWN", "NONE") and onset is not None and sim_time >= float(onset)
                  and (dur is None or sim_time <= float(onset) + float(dur)))
        return {"present": True, "gesture": g if active else "IDLE", "raw_gesture": g, "onset": onset,
                "duration": dur, "target": str(meta.get("target_relation") or "ego"),
                "authorized": bool(meta.get("authority_valid", True))}

    def classify(self, tr: dict) -> str:
        if not tr.get("present"):
            return "NO_AUTHORITY"
        if not tr.get("authorized", True):
            return "NO_AUTHORITY"
        if tr["gesture"] == "IDLE":
            return "NONE_SEEN"
        if tr.get("target", "ego") != "ego":
            return "OTHER_TARGET"
        return GESTURE_TO_CLASS.get(tr["gesture"], "NONE_SEEN")

    def step(self, sim_time: float, speed_mps: float, detour_done: bool = False) -> dict:
        arrivals = []
        if self._next_t is None:
            self._next_t = sim_time
        if sim_time + 1e-9 >= self._next_t:
            tr = self.truth(sim_time)
            cls = self.classify(tr)
            self._q += 1
            src = self.source_id if cls not in ("NO_AUTHORITY", "OTHER_TARGET", "UNOBSERVED") else None
            arrivals.append(self._Obs(self._q, src, cls, round(sim_time, 4), round(sim_time, 4)))
            self.last_class, self.last_truth = cls, tr
            self._next_t += self.period_s
        self.m.step(round(sim_time, 4), arrivals, float(speed_mps), detour_done=detour_done)
        snap = self.m.snapshot()
        return {"constraint": self.m.constraint(), "mode": snap["mode"], "obs_class": self.last_class,
                "new_obs": bool(arrivals), "truth_gesture": self.last_truth.get("gesture"),
                "truth_target": self.last_truth.get("target")}
