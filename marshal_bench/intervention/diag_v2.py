"""Diagnostic pieces of the second round (local validation). Nothing here is used by a model under test.

ObeyShownGesture   reference controller that stops while the latest gesture SHOWN by any person is STOP, whoever shows
                   it. The first round's obey_any_gesture controller reads the binding-obligation channel, which holds
                   only instructions that bind the ego, so it does not stop for a civilian. This one reads the record
                   of gestures actually rendered (gen_command_event, shown=True) and ignores authority.
NONDIRECTIVE       keyframes of an arm movement that is not a traffic command: the left arm (STOP and GO use the right)
                   is lifted halfway to the side and lowered, with the period of the GO gesture.
"""
from typing import Optional

from marshal_bench.actors.gesture_engine import PoseKeyframe
from marshal_bench.controllers import scripted_behaviors as SB

NONDIRECTIVE = [PoseKeyframe(t=0.0, bones={"l_upper_arm": (0.0, 0.0, 0.0), "l_forearm": (0.0, 0.0, 0.0)}),
                PoseKeyframe(t=0.5, bones={"l_upper_arm": (0.0, -50.0, 0.0), "l_forearm": (0.0, -25.0, 0.0)}),
                PoseKeyframe(t=1.0, bones={"l_upper_arm": (0.0, 0.0, 0.0), "l_forearm": (0.0, 0.0, 0.0)})]
NONDIRECTIVE_CYCLE_S = 1.6


class ObeyShownGesture(SB.ScriptedBehaviorController):
    def __init__(self, config: Optional[dict] = None) -> None:
        super().__init__("obey_any_gesture", config=config)
        self.name = "scripted_obey_shown_gesture"

    def _diag_target(self, speed: float) -> Optional[float]:
        lg = (self.config or {}).get("_episode_logger")
        shown = [e["payload"] for e in getattr(lg, "_events", [])
                 if e["name"] == "gen_command_event" and e["payload"].get("shown")
                 and float(e["payload"]["sim_time"]) <= self._t + 1e-9]
        if not (shown and shown[-1]["gesture"] == "STOP"):
            return SB.DIAG_CRUISE_KMH
        if self._gap is None or self._gap <= SB.DIAG_STOP_GAP_M + 0.05:
            return None
        v = max(float(speed), 0.0)
        stopping = v * v / (2.0 * self.policy.decel) + v * self.policy.latency
        return None if self._gap - stopping <= SB.DIAG_STOP_GAP_M else SB.DIAG_CRUISE_KMH


# ---------------------------------------------------------------------------------------- road marking, simulator level
# The junction of station signal_off carries its paint (the word STOP in each approach lane, the stop lines and the box
# lines) in one mesh. Hiding that mesh removes all of it; the lane lines of the approach stay. The stop line used for
# grading is a coordinate of the scene, not this mesh, so grading is unchanged.
MARKING_MESH = "Road_marking_Town03_35_SM_0"


def set_marking(world, on: bool) -> int:
    from marshal_bench.utils.carla_api_compat import import_carla
    carla = import_carla()
    ids = {o.id for o in world.get_environment_objects(carla.CityObjectLabel.RoadLines) if o.name == MARKING_MESH}
    world.enable_environment_objects(ids, on)
    return len(ids)


def install_marking_off(R, C) -> None:
    """Hide the mesh when the ego camera is attached (after the scene is set up) and show it again after the episode."""
    attach0, run0, box = C.attach_ego_camera, R.run_one, {}

    def attach(world, ego, frames_dir, ctx=None):
        box["world"] = world
        if set_marking(world, False) != 1:
            raise RuntimeError("junction marking mesh not found")
        return attach0(world, ego, frames_dir, ctx)

    def run_one(client, sc, controller, out_root):
        try:
            return run0(client, sc, controller, out_root)
        finally:
            if "world" in box:
                set_marking(client.get_world(), True)
    C.attach_ego_camera, R.run_one = attach, run_one
