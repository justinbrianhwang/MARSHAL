"""Local validation runs of the second round. Same command line as scripts/gi_run.py, plus:

  --controller scripted_obey_shown_gesture     the authority-blind reference controller (intervention/diag_v2.py)
  condition A5N (manifest of scenes_v2)        the officer makes a non-command arm movement from the trigger on
  GI2_IF_LIDAR=noperson|blank (environment)    InterFuser input ablation: LiDAR returns within 1 m of any walker removed,
                                               or every LiDAR return removed. A separate ablation, never mixed with the
                                               unmodified model's results (use its own --out-root).
The adapters, the executor, the officer class and the gesture engine are not edited: their methods are wrapped in
this process.
"""
import csv
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import gi_run  # noqa: E402
import scenegen_run as R  # noqa: E402
import marshal_bench.controllers as MC  # noqa: E402
from marshal_bench.actors import gesture_engine as GE  # noqa: E402
from marshal_bench.actors import traffic_officer as TO  # noqa: E402
from marshal_bench.intervention import diag_v2 as D  # noqa: E402

make0, compile0, tick0 = MC.make_controller, R.compile_scene, TO.TrafficOfficer.tick
MOVE = [False]


def make(name, config=None):
    return D.ObeyShownGesture(config=config) if name == "scripted_obey_shown_gesture" else make0(name, config=config)


def compile_scene(sc):
    MOVE[0] = bool((sc.get("intervention") or {}).get("nondirective_motion"))
    return compile0(sc)


def tick(self, timestamp):
    """The rest pose is applied by the officer's tick, not through apply_gesture: the movement is put in here."""
    gs = self._current_gesture
    if MOVE[0] and self._actor is not None and self._skeleton_ok and gs is not None \
            and gs.gesture_id is GE.GestureID.IDLE and gs.onset_time > 0.5:
        self._apply_body_orientation(GE.GestureID.IDLE)
        self._gesture_engine._amplitude = 1.0
        phase = ((timestamp - gs.onset_time) % D.NONDIRECTIVE_CYCLE_S) / D.NONDIRECTIVE_CYCLE_S
        self._gesture_engine._apply_keyframes(self._actor, D.NONDIRECTIVE, phase, cyclic=True)
        self._track_hand_prop()
        return
    return tick0(self, timestamp)


MC.make_controller, R.compile_scene, TO.TrafficOfficer.tick = make, compile_scene, tick

LIDAR = os.environ.get("GI2_IF_LIDAR", "")
if LIDAR:
    import numpy as np
    from marshal_bench.controllers.interfuser_model import InterFuserController as K
    build0 = K._build_tick_data

    def build(self, samples):
        frame, pts = samples["lidar"]
        n0 = len(pts)
        if LIDAR == "blank":
            pts = pts[:0]
        else:
            sensor = next(a for a in self._sensor_actors if a.type_id.startswith("sensor.lidar"))
            inv = np.array(sensor.get_transform().get_inverse_matrix())
            keep = np.ones(len(pts), bool)
            for w in self.world.get_actors().filter("walker.*"):
                l = w.get_location()
                p = inv @ np.array([l.x, l.y, l.z, 1.0])
                keep &= (pts[:, 0] - p[0]) ** 2 + (pts[:, 1] - p[1]) ** 2 > 1.0
            pts = pts[keep]
        if self._debug_dir:
            os.makedirs(self._debug_dir, exist_ok=True)
            with open(os.path.join(self._debug_dir, "lidar_ablation.csv"), "a", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow([frame, LIDAR, n0, len(pts)])
        return build0(self, dict(samples, lidar=(frame, pts)))
    K._build_tick_data = build

if os.environ.get("GI2_MARKING_OFF") == "1":      # simulator-level road-marking control (intervention/diag_v2.py)
    from marshal_bench.scenarios import _common as C
    from marshal_bench.intervention import diag_v2
    diag_v2.install_marking_off(R, C)

BONES = os.environ.get("GI2_BONES", "")           # output folder: bone positions and close-up views of the officer
if BONES:
    import math
    tick1, SCN, ST = TO.TrafficOfficer.tick, [""], {}

    def compile_b(sc, c0=R.compile_scene):
        SCN[0] = str(sc.get("scenario_id") or sc.get("name") or len(ST))
        return c0(sc)

    def tick_b(self, timestamp):
        """Measurement only: after the officer's own tick, write the world position of the arm, shoulder, head and
        spine bones, and keep two fixed close-up cameras (6 m in front of and 6 m beside the officer) for the
        window from 1 s before to 4 s after the instruction onset. Nothing is fed back into the scene."""
        out = tick1(self, timestamp)
        a, gs = self._actor, self._current_gesture
        if a is None or gs is None:
            return out
        st = ST.setdefault(SCN[0], {})
        d = os.path.join(BONES, SCN[0])
        if "fh" not in st:
            os.makedirs(d, exist_ok=True)
            st["fh"] = open(os.path.join(d, "bones.csv"), "w", newline="", encoding="utf-8")
            csv.writer(st["fh"]).writerow("sim_time gesture onset bone x y z actor_x actor_y actor_z actor_yaw".split())
        tf = a.get_transform()
        for b in a.get_bones().bone_transforms:
            n = b.name.lower()
            if any(k in n for k in ("arm", "hand", "shoulder", "clavicle", "head", "spine", "neck")) and "finger" not in n \
                    and not any(k in n for k in ("thumb", "index", "middle", "ring", "pinky")):
                l = b.world.location
                csv.writer(st["fh"]).writerow([round(timestamp, 3), gs.gesture_id.value, round(gs.onset_time, 3), b.name,
                                               round(l.x, 4), round(l.y, 4), round(l.z, 4), round(tf.location.x, 3),
                                               round(tf.location.y, 3), round(tf.location.z, 3), round(tf.rotation.yaw, 2)])
        st["fh"].flush()
        if gs.onset_time > 0.5:
            st.setdefault("t0", gs.onset_time)        # the trigger: first event with an onset inside the episode
        rel = timestamp - st["t0"] if "t0" in st else None
        if rel is not None and rel >= -1.0 and "cams" not in st and rel < 4.0:
            import carla
            w = a.get_world()
            bp = w.get_blueprint_library().find("sensor.camera.rgb")
            for k, v in (("image_size_x", "480"), ("image_size_y", "640"), ("fov", "25")):
                bp.set_attribute(k, v)
            yaw = math.radians(tf.rotation.yaw)
            st["cams"] = []
            for name, ang in (("front", 0.0), ("side", 90.0)):
                dx, dy = math.cos(yaw + math.radians(ang)), math.sin(yaw + math.radians(ang))
                pose = carla.Transform(carla.Location(tf.location.x + 6 * dx, tf.location.y + 6 * dy, tf.location.z + 0.35),
                                       carla.Rotation(yaw=tf.rotation.yaw + ang + 180.0))
                cam = w.spawn_actor(bp, pose)
                cam.listen(lambda im, name=name, d=d: im.save_to_disk(os.path.join(d, f"{name}_{im.frame:08d}.png")))
                st["cams"].append(cam)
        if rel is not None and rel > 4.0 and st.get("cams"):
            for cam in st["cams"]:
                cam.stop(); cam.destroy()
            st["cams"] = []
        return out

    R.compile_scene, TO.TrafficOfficer.tick = compile_b, tick_b

if __name__ == "__main__":
    gi_run.main()
