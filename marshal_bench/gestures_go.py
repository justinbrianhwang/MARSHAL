"""Versioned proceed gestures for the directing person (candidates; the original engine is not edited).

GO-original   the existing gesture, unchanged: forearm beckon in front of the chest, 1.6 s cycle.
GO-revised-A  person faces the approaching car. The right arm is raised to the side to about shoulder height, then
              the forearm is lifted at the elbow so the hand travels up towards the head, and returns; repeated.
              After the written police descriptions (arm extended to the side, hand swung up towards the chin or over
              the shoulder, bending only at the elbow).
GO-revised-B  the same arm movement with the body turned a quarter turn, so the person stands side-on to the
              approaching car with the extended right arm pointing towards it, and the lift of the hand is seen in profile (one description: stand to the side of the traffic
              to be started).
The keyframe angles are set from measured joint positions (scripts/icml_go_probe.py), not from any recogniser's
answers. Which version is used is decided by the human readability study.
"""
from marshal_bench.actors.gesture_engine import GestureEngine, GestureID, PoseKeyframe

_ENGINE = GestureEngine()
# Measured (scripts/icml_go_probe.py, right shoulder as origin): extended = hand 0.52 m to the side, 0.13 m above the
# shoulder; lifted = hand 0.2-0.3 m above the shoulder beside the head (head joint +0.16 m).
# The hand keeps the roll of the original proceed gesture (58 degrees): the run-time render check of the officer
# class measures that bone, so a candidate without it would be recorded as "gesture not rendered".
_EXT = {"r_upper_arm": (0.0, 95.0, 0.0), "r_forearm": (0.0, 0.0, 0.0), "r_hand": (0.0, 0.0, 58.0)}
_LIFT = {"r_upper_arm": (0.0, 95.0, 0.0), "r_forearm": (0.0, 110.0, 0.0), "r_hand": (0.0, 0.0, 58.0)}
_A = [PoseKeyframe(t=0.0, bones=_EXT), PoseKeyframe(t=0.25, bones=_EXT), PoseKeyframe(t=0.6, bones=_LIFT),
      PoseKeyframe(t=0.75, bones=_LIFT), PoseKeyframe(t=1.0, bones=_EXT)]
RAMP_S = 0.6        # the arm rises from the rest pose over this time at the onset

GESTURES = {
    "STOP": dict(keyframes=_ENGINE.build_pose_sequence(GestureID.STOP), cycle_s=1.6, cyclic=False, body_yaw=0.0),
    "IDLE": dict(keyframes=[], cycle_s=1.6, cyclic=False, body_yaw=0.0),
    "GO-original": dict(keyframes=_ENGINE.build_pose_sequence(GestureID.PROCEED), cycle_s=GestureEngine.PROCEED_CYCLE_S,
                        cyclic=True, body_yaw=0.0),
    "GO-revised-A": dict(keyframes=_A, cycle_s=2.0, cyclic=True, body_yaw=0.0),
    "GO-revised-B": dict(keyframes=_A, cycle_s=2.0, cyclic=True, body_yaw=-90.0),
}


def apply(engine, actor, base_transform, name, t):
    """Apply gesture `name` at time t (s) after its onset. base_transform gives the person's resting yaw."""
    g = GESTURES[name]
    if g["body_yaw"]:
        tf = actor.get_transform()
        tf.rotation.yaw = base_transform.rotation.yaw + g["body_yaw"]
        actor.set_transform(tf)
    if not g["keyframes"]:
        engine.apply_idle(actor)
        return
    phase = (t % g["cycle_s"]) / g["cycle_s"] if g["cyclic"] else min(t / 1.0, 1.0)
    kf = g["keyframes"]
    if name.startswith("GO-revised") and t < RAMP_S:      # the arm rises from the rest pose; the hand roll is immediate
        a = max(t, 0.0) / RAMP_S
        kf = [PoseKeyframe(t=k.t, bones={b: v if b == "r_hand" else tuple(x * a for x in v) for b, v in k.bones.items()})
              for k in kf]
    engine._apply_keyframes(actor, kf, phase, cyclic=g["cyclic"])


def install(name):
    """Show gesture `name` wherever a scene asks for PROCEED, in this process only. The officer class and the engine
    are not edited: the officer's tick is wrapped, and the candidate pose is written after the original one."""
    from marshal_bench.actors import traffic_officer as TO
    tick0 = TO.TrafficOfficer.tick

    def tick(self, timestamp):
        out = tick0(self, timestamp)
        gs = self._current_gesture
        if (self._actor is not None and self._skeleton_ok and gs is not None and gs.gesture_id is GestureID.PROCEED
                and timestamp >= gs.onset_time and (gs.duration is None or timestamp <= gs.onset_time + gs.duration)):
            apply(self._gesture_engine, self._actor, self._base_transform or self.transform, name, timestamp - gs.onset_time)
            self._track_hand_prop()
        return out

    TO.TrafficOfficer.tick = tick
