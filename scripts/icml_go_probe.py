"""Pose probe for the directing person: measure and render arm poses without running a scenario.

Spawns the officer at one station, applies bone keyframes through the existing gesture engine (not edited), and
  static <out> name=p,y,r/p,y,r/p,y,r ...   one held pose per item (right upper arm / forearm / hand, degrees):
                                            writes hand and elbow position relative to the right shoulder
  render <out> <gesture> [...]              gestures from marshal_bench/gestures_go.py (or STOP, IDLE): for 2 cycles
                                            writes joint positions every tick and frames from a close-up front camera,
                                            a close-up side camera and driver-view cameras at 25, 20, 15 and 10 m
Measurement only. The simulator is left in the mode it was found in.
"""
import csv
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import carla  # noqa: E402
from marshal_bench.actors import gesture_engine as GE  # noqa: E402
from marshal_bench.actors.traffic_officer import TrafficOfficer  # noqa: E402
from marshal_bench import gestures_go as GG  # noqa: E402

STATION = dict(x=17.06, y=127.85, z=1.0, yaw=2.49, lane_y=130.1)     # station signal_off, Town03
BP = os.environ.get("GO_PROBE_BP", "walker.pedestrian.0031")
DT = 0.05


def local(actor, yaw_deg):
    b = {x.name: x.world.location for x in actor.get_bones().bone_transforms}
    s = b["crl_arm__R"]
    yaw = math.radians(yaw_deg)
    out = {}
    for k, n in (("hand", "crl_hand__R"), ("elbow", "crl_foreArm__R"), ("head", "crl_Head__C")):
        p = b.get(n)
        if p is None:
            continue
        dx, dy = p.x - s.x, p.y - s.y
        out[k] = (round(dx * math.cos(yaw) + dy * math.sin(yaw), 3),       # forward (towards the approaching car)
                  round(-dx * math.sin(yaw) + dy * math.cos(yaw), 3),      # to the person's right (CARLA y is right-handed down-view)
                  round(p.z - s.z, 3))                                     # up
    return out


def main():
    mode, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", int(os.environ.get("CARLA_PORT", "2000")))
    client.set_timeout(60)
    world = client.get_world()
    s0 = world.get_settings()
    s = world.get_settings()
    s.synchronous_mode, s.fixed_delta_seconds = True, DT
    world.apply_settings(s)
    tf = carla.Transform(carla.Location(STATION["x"], STATION["y"], STATION["z"]), carla.Rotation(yaw=STATION["yaw"]))
    off = TrafficOfficer(world, tf, blueprint_id=BP)
    cams = []
    try:
        actor = off.spawn()
        eng = off._gesture_engine
        for _ in range(30):
            world.tick(); off.tick(world.get_snapshot().timestamp.elapsed_seconds)
        base = actor.get_transform()
        lib = world.get_blueprint_library()

        def cam(name, pose, w, h, fov):
            bp = lib.find("sensor.camera.rgb")
            for k, v in (("image_size_x", str(w)), ("image_size_y", str(h)), ("fov", str(fov))):
                bp.set_attribute(k, v)
            c = world.spawn_actor(bp, pose)
            c.listen(lambda im, name=name: im.save_to_disk(str(DIR[0] / f"{name}_{im.frame - F0[0]:04d}.png")) if REC[0] else None)
            cams.append(c)
        DIR, REC, F0 = [out], [False], [0]
        yaw = math.radians(base.rotation.yaw)
        for name, ang in (("front", 0.0), ("side", 90.0)):
            dx, dy = math.cos(yaw + math.radians(ang)), math.sin(yaw + math.radians(ang))
            cam(name, carla.Transform(carla.Location(base.location.x + 6 * dx, base.location.y + 6 * dy, base.location.z + 0.35),
                                      carla.Rotation(yaw=base.rotation.yaw + ang + 180.0)), 480, 640, 25)
        for d in (25, 20, 15, 10):
            cam(f"drv{d}", carla.Transform(carla.Location(STATION["x"] + d, STATION["lane_y"], base.location.z - 0.94 + 1.45),
                                           carla.Rotation(yaw=180.0)), 1280, 720, 90)
        if mode == "static":
            rows = []
            for item in sys.argv[3:]:
                name, spec = item.split("=")
                u, f, h = [tuple(float(v) for v in p.split(",")) for p in spec.split("/")]
                kf = [GE.PoseKeyframe(t=0.0, bones={"r_upper_arm": u, "r_forearm": f, "r_hand": h})]
                for _ in range(12):
                    world.tick(); eng._apply_keyframes(actor, kf, 0.0, cyclic=False)
                world.tick()
                rows.append(dict(name=name, spec=spec, **{f"{k}_{a}": v for k, p in local(actor, base.rotation.yaw).items()
                                                           for a, v in zip(("fwd", "right", "up"), p)}))
                print(rows[-1])
            with open(out / "static.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
            return
        for g in sys.argv[3:]:
            spec = GG.GESTURES[g]
            DIR[0] = out / g
            DIR[0].mkdir(exist_ok=True)
            rows = []
            for _ in range(10):                        # settle in the rest pose
                world.tick(); actor.set_transform(base); eng.apply_idle(actor)
            REC[0], t0 = True, None
            n = int(round(2 * spec["cycle_s"] / DT)) + 1
            for i in range(n):
                fr = world.tick()
                if t0 is None:
                    t0, F0[0] = world.get_snapshot().timestamp.elapsed_seconds, fr
                t = world.get_snapshot().timestamp.elapsed_seconds - t0
                GG.apply(eng, actor, base, g, t)
                rows.append(dict(t=round(t, 3), frame=fr - F0[0], **{f"{k}_{a}": v for k, p in
                                 local(actor, actor.get_transform().rotation.yaw).items() for a, v in zip(("fwd", "right", "up"), p)}))
            REC[0] = False
            for _ in range(3):
                world.tick()
            with open(DIR[0] / "joints.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
            hu = [r["hand_up"] for r in rows]; hr = [r["hand_right"] for r in rows]; hf = [r["hand_fwd"] for r in rows]
            print(g, "hand up", min(hu), max(hu), "right", min(hr), max(hr), "fwd", min(hf), max(hf), "head_up", rows[0].get("head_up"))
    finally:
        for c in cams:
            c.stop(); c.destroy()
        off.destroy()
        world.apply_settings(s0)


if __name__ == "__main__":
    main()
