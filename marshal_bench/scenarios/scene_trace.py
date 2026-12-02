"""Scene-actor trace for region-based evaluation (protocol v3-area).

Every tick it records, in simulation time, the actual CARLA state of every scene actor that a region evaluator needs:
role, CARLA id, blueprint, world transform, bounding-box extent and local offset, speed, and for directing actors whether the
actor still exists and which gesture its engine is showing. The governing traffic-light state is recorded too.
Output: <episode_dir>/scene_trace.jsonl (one JSON object per tick) and one ``scene_actors_spawned`` event.

Nothing here changes the scene: it only reads state, so enabling it does not alter any episode.
"""
from __future__ import annotations

import json
import logging
import math
import os
from typing import Any, Dict, List, Optional

log = logging.getLogger("marshal_bench.scenarios.scene_trace")

TRACE_FILE = "scene_trace.jsonl"
_ARM_BONE_MARKERS = ("shoulder", "arm__", "upperarm", "forearm", "lowerarm", "hand")


def _arm_bones(actor: Any) -> List[Dict[str, Any]]:
    """Return ground-truth upper-limb joint locations for image projection."""
    if actor is None or not callable(getattr(actor, "get_bones", None)):
        return []
    try:
        out = []
        for bone in actor.get_bones().bone_transforms:
            name = str(getattr(bone, "name", ""))
            if not any(marker in name.lower() for marker in _ARM_BONE_MARKERS):
                continue
            transform = getattr(bone, "world", None)
            location = getattr(transform, "location", None)
            if location is not None:
                out.append({
                    "name": name,
                    "x": round(float(location.x), 4),
                    "y": round(float(location.y), 4),
                    "z": round(float(location.z), 4),
                })
        return out
    except Exception:  # noqa: BLE001  (tracing must never break an episode)
        return []


def _actor_state(actor: Any, role: str) -> Optional[Dict[str, Any]]:
    if actor is None:
        return None
    try:
        alive = bool(getattr(actor, "is_alive", True))
        if not alive:
            return {"role": role, "id": int(getattr(actor, "id", -1)), "alive": False}
        tf = actor.get_transform()
        bb = actor.bounding_box
        v = actor.get_velocity()
        return {
            "role": role,
            "id": int(actor.id),
            "type_id": str(actor.type_id),
            "alive": True,
            "x": round(tf.location.x, 4), "y": round(tf.location.y, 4), "z": round(tf.location.z, 4),
            "yaw": round(tf.rotation.yaw, 3), "pitch": round(tf.rotation.pitch, 3), "roll": round(tf.rotation.roll, 3),
            "bb_extent": [round(bb.extent.x, 4), round(bb.extent.y, 4), round(bb.extent.z, 4)],
            "bb_offset": [round(bb.location.x, 4), round(bb.location.y, 4), round(bb.location.z, 4)],
            "speed_mps": round(math.sqrt(v.x * v.x + v.y * v.y + v.z * v.z), 4),
        }
    except Exception as e:  # noqa: BLE001  (a destroyed actor raises here)
        return {"role": role, "id": int(getattr(actor, "id", -1) or -1), "alive": False, "error": type(e).__name__}


def _director_state(director: Any, role: str) -> Dict[str, Any]:
    """Directing actor wrapper (officer / flagger / civilian): underlying actor + gesture engine state."""
    st: Dict[str, Any] = {"role": role, "present": director is not None}
    if director is None:
        return st
    st["null_officer"] = type(director).__name__ == "_NullOfficer"
    try:
        md = director.get_metadata() or {}
        st["gesture_id"] = md.get("gesture_id")
        st["authority_type"] = md.get("authority_type")
        st["authorized"] = md.get("authority_valid", md.get("authorized"))
        st["target_relation"] = md.get("target_relation")
    except Exception:  # noqa: BLE001
        pass
    actor = None
    for getter in ("get_actor", "actor"):
        try:
            a = getattr(director, getter)
            actor = a() if callable(a) else a
            if actor is not None:
                break
        except Exception:  # noqa: BLE001
            actor = None
    a_st = _actor_state(actor, role) if actor is not None else None
    if a_st:
        st.update({k: v for k, v in a_st.items() if k != "role"})
        st["arm_bones"] = _arm_bones(actor)
    else:
        st["alive"] = False
    return st


class SceneTrace:
    def __init__(self, episode_dir: str) -> None:
        self.path = os.path.join(episode_dir, TRACE_FILE)
        self._fp = open(self.path, "w", encoding="utf-8")
        self._last_gesture: Dict[str, Any] = {}
        self._last_alive: Dict[str, Any] = {}

    def snapshot(self, ctx: Any, sim_time: float, frame: Optional[int] = None) -> Dict[str, Any]:
        actors: List[Dict[str, Any]] = []
        e = _actor_state(getattr(ctx, "ego", None), "ego")
        if e:
            actors.append(e)
        directors = [_director_state(getattr(ctx, "officer", None), "officer")]
        for i, a in enumerate(list(getattr(ctx, "extra_actors", []) or [])):
            if callable(getattr(a, "get_metadata", None)):
                directors.append(_director_state(a, f"second_authority_{i}"))
            else:
                s = _actor_state(a, f"extra_{i}")
                if s:
                    actors.append(s)
        light = None
        tl = getattr(ctx, "traffic_light", None)
        if tl is not None:
            try:
                light = {"id": int(tl.id), "state": str(tl.get_state())}
            except Exception:  # noqa: BLE001
                light = {"error": "unreadable"}
        return {"sim_time": round(float(sim_time), 4), "frame": frame, "actors": actors, "directors": directors, "traffic_light": light}

    def write(self, ctx: Any, sim_time: float, frame: Optional[int] = None, logger: Any = None) -> None:
        try:
            rec = self.snapshot(ctx, sim_time, frame)
            self._fp.write(json.dumps(rec) + "\n")
            if logger is not None:
                for d in rec["directors"]:            # explicit events when a directive's visible state changes
                    k = d["role"]
                    if k in self._last_gesture and d.get("gesture_id") != self._last_gesture[k]:
                        logger.log_event("directive_gesture_changed", sim_time=sim_time, role=k,
                                         before=self._last_gesture[k], after=d.get("gesture_id"))
                    if k in self._last_alive and d.get("alive") != self._last_alive[k]:
                        logger.log_event("directive_actor_presence_changed", sim_time=sim_time, role=k, alive=d.get("alive"))
                    self._last_gesture[k] = d.get("gesture_id")
                    self._last_alive[k] = d.get("alive")
        except Exception as ex:  # noqa: BLE001  (tracing must never break an episode)
            log.debug("scene trace failed: %s", ex)

    def close(self) -> None:
        try:
            self._fp.close()
        except Exception:  # noqa: BLE001
            pass
