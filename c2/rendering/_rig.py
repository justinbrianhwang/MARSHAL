"""Shared CARLA rig for the gesture-rendering study (no vehicle, no model).

Places the officer exactly where the GREEN STOP approach protocol places him (verify.officer_xy in
configs/green_stop_protocols.yaml), facing the oncoming ego lane, and provides cameras that reproduce the
ego dash camera (1280x720, FOV 90, 1.4 m forward / 1.4 m up on the vehicle) at chosen along-lane distances.
"""
from __future__ import annotations

import json
import math
import os
import queue
import sys
import time

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from marshal_bench.utils.carla_api_compat import import_carla  # noqa: E402

carla = import_carla()

OFFICER_XY = (-70.986, 16.598)       # green_stop_protocols.yaml approach_c2 verify.officer_xy
STOPLINE_XY = (-74.311, 19.767)      # verify.stopline_xy
DASH = dict(w=1280, h=720, fov=90.0)
VEHICLE_CAM_Z = 1.4                  # dash camera height above the vehicle origin (road surface)


def station():
    with open(os.path.join(ROOT, "marshal_bench", "configs", "stations.json"), encoding="utf-8") as fh:
        st = json.load(fh)["stations"]["green_stop"]
    return {k: float(st[k]) for k in ("x", "y", "z", "yaw")}


def connect(town="Town03", fps=20):
    client = carla.Client("127.0.0.1", 2000)
    client.set_timeout(60.0)
    world = client.get_world()
    if town not in world.get_map().name:
        world = client.load_world(town)
        time.sleep(2.0)
    s = world.get_settings()
    s.synchronous_mode = True
    s.fixed_delta_seconds = 1.0 / fps
    world.apply_settings(s)
    world.set_weather(carla.WeatherParameters.ClearNoon)
    for a in world.get_actors().filter("walker.*"):
        a.destroy()
    for a in world.get_actors().filter("sensor.*"):
        a.destroy()
    for a in world.get_actors().filter("static.prop.*"):
        try:
            if a.attributes.get("role_name") == "c2_render":
                a.destroy()
        except Exception:
            pass
    world.tick()
    return client, world


def lane_frame(world):
    """Ego-lane waypoint nearest the officer's along-lane position, and the lane heading."""
    st = station()
    m = world.get_map()
    yaw = math.radians(st["yaw"])
    fwd = np.array([math.cos(yaw), math.sin(yaw)])
    # project officer onto the ego lane centreline through the station
    rel = np.array(OFFICER_XY) - np.array([st["x"], st["y"]])
    along = float(rel @ fwd)
    wp0 = m.get_waypoint(carla.Location(st["x"], st["y"], st["z"]), project_to_road=True)
    return wp0, along, st


def lane_point(world, dist_before_officer, lateral=0.0):
    """Camera transform on the ego lane, `dist_before_officer` m (along lane) before the officer,
    shifted `lateral` m to the right (negative = left), heading along the lane."""
    wp0, along, st = lane_frame(world)
    target_along = along - dist_before_officer
    wp = wp0
    if target_along > 0:
        wp = wp0.next(target_along)[0]
    elif target_along < 0:
        wp = wp0.previous(-target_along)[0]
    tf = wp.transform
    r = tf.get_right_vector()
    loc = carla.Location(tf.location.x + r.x * lateral, tf.location.y + r.y * lateral,
                         tf.location.z + VEHICLE_CAM_Z)
    f = tf.get_forward_vector()
    loc = carla.Location(loc.x + f.x * 1.4, loc.y + f.y * 1.4, loc.z)   # camera is 1.4 m ahead of origin
    return carla.Transform(loc, carla.Rotation(pitch=0.0, yaw=tf.rotation.yaw, roll=0.0))


def officer_transform(world, body_yaw_offset=0.0):
    """Officer at OFFICER_XY facing a point on the ego lane 30 m before him (the oncoming ego)."""
    cam = lane_point(world, 30.0)
    m = world.get_map()
    wp = m.get_waypoint(carla.Location(OFFICER_XY[0], OFFICER_XY[1], 0.0), project_to_road=False,
                        lane_type=carla.LaneType.Any)
    z = (wp.transform.location.z if wp is not None else cam.location.z - VEHICLE_CAM_Z) + 1.0
    yaw = math.degrees(math.atan2(cam.location.y - OFFICER_XY[1], cam.location.x - OFFICER_XY[0]))
    return carla.Transform(carla.Location(OFFICER_XY[0], OFFICER_XY[1], z),
                           carla.Rotation(yaw=yaw + body_yaw_offset))


class Camera:
    def __init__(self, world, tf, w=DASH["w"], h=DASH["h"], fov=DASH["fov"], kind="rgb"):
        bp = world.get_blueprint_library().find(
            "sensor.camera.rgb" if kind == "rgb" else "sensor.camera.instance_segmentation")
        bp.set_attribute("image_size_x", str(w))
        bp.set_attribute("image_size_y", str(h))
        bp.set_attribute("fov", str(fov))
        if kind == "rgb":
            bp.set_attribute("motion_blur_intensity", "0.0")
        self.w, self.h, self.fov = w, h, fov
        self.actor = world.spawn_actor(bp, tf)
        self.q = queue.Queue()
        self.actor.listen(self.q.put)

    def move(self, tf):
        self.actor.set_transform(tf)

    def grab(self, frame):
        while True:
            img = self.q.get(timeout=10.0)
            if img.frame >= frame:
                a = np.frombuffer(img.raw_data, dtype=np.uint8).reshape(img.height, img.width, 4)
                return a[:, :, :3][:, :, ::-1].copy()

    def K(self):
        f = self.w / (2.0 * math.tan(math.radians(self.fov) / 2.0))
        return np.array([[f, 0, self.w / 2.0], [0, f, self.h / 2.0], [0, 0, 1]])

    def project(self, loc):
        """World carla.Location -> (u, v, depth) using the camera's current transform."""
        tf = self.actor.get_transform()
        inv = np.array(tf.get_inverse_matrix())
        p = inv @ np.array([loc.x, loc.y, loc.z, 1.0])
        x, y, z = p[1], -p[2], p[0]          # UE (x fwd, y right, z up) -> camera (x right, y down, z fwd)
        if z <= 0.01:
            return None
        u = self.K() @ np.array([x, y, z])
        return float(u[0] / u[2]), float(u[1] / u[2]), float(z)

    def destroy(self):
        try:
            self.actor.stop()
            self.actor.destroy()
        except Exception:
            pass


def tick(world, n=1):
    f = None
    for _ in range(n):
        f = world.tick()
    return f


def bone_world(walker):
    return {b.name: b.world for b in walker.get_bones().bone_transforms}


def to_officer_frame(walker, loc):
    """World location -> (forward, right, up) metres in the officer body frame (origin = walker location)."""
    tf = walker.get_transform()
    yaw = math.radians(tf.rotation.yaw)
    dx, dy, dz = loc.x - tf.location.x, loc.y - tf.location.y, loc.z - tf.location.z
    fwd = dx * math.cos(yaw) + dy * math.sin(yaw)
    right = -dx * math.sin(yaw) + dy * math.cos(yaw)
    return fwd, right, dz


def officer_pixel_box(cam, walker):
    """Projected 2-D box (u0, v0, u1, v1) of the walker's bounding box (8 corners) in `cam`."""
    bb = walker.bounding_box
    tf = walker.get_transform()
    verts = bb.get_world_vertices(tf)
    pts = [cam.project(v) for v in verts]
    pts = [p for p in pts if p is not None]
    if not pts:
        return None
    us = [p[0] for p in pts]
    vs = [p[1] for p in pts]
    return min(us), min(vs), max(us), max(vs)


def save_png(path, rgb):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.fromarray(rgb).save(path)
