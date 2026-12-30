"""Traffic-light rendering probe: the same camera positions with the governing signal set to Green, Red, Yellow and Off.

    python scripts/gi_tl_probe.py capture --manifest <stage1 manifest.jsonl> --out <dir> [--port 2000] [--dists 45,35,25,15,8,3]
    python scripts/gi_tl_probe.py analyze <dir>

capture: for one scene per station, a parked ego (physics off) is placed `dist` metres before the station pose on its lane.
The cameras are the runner's ego camera and the two probe cameras with the model adapters' own specifications. For each
state the governing light is set and frozen, the world is ticked, and one frame per camera is saved with the simulator
frame number. Recorded per capture: light actor id, state read back, light transform, lamp boxes, group, camera
transforms, ray cast from the camera to each lamp box.

analyze: projects every lamp box into every image space (also after the adapters' crop and resize), and compares the
states inside the lamp boxes and over the whole image. Writes tl_boxes.csv, tl_state_diff.csv and crops.
"""
from __future__ import annotations

import json
import math
import os
import queue
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
STATES = ["Green", "Red", "Yellow", "Off"]
EGO_CAM = dict(w=1280, h=720, fov=90.0, x=1.4, z=1.4, attrs={})
SPACES = {"ego": "ego", "aim_rgb": "aim_input", "interfuser_rgb": "if_input"}      # camera -> preprocessed space of gi_frames


def _vec(v):
    return [round(v.x, 3), round(v.y, 3), round(v.z, 3)]


def _tf(t):
    return dict(loc=_vec(t.location), rot=[round(t.rotation.pitch, 3), round(t.rotation.yaw, 3), round(t.rotation.roll, 3)])


def capture(a):
    import carla
    import gi_run
    from marshal_bench.utils.traffic_light_utils import find_relevant_traffic_light, set_traffic_light_state
    specs = dict(ego=EGO_CAM, **gi_run.PROBE_SPECS)
    out = Path(a["out"]); out.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", int(a["port"])); client.set_timeout(120.0)
    world = client.get_world()
    if a.get("map"):                                   # another town, for the comparison with earlier footage
        if a["map"] not in world.get_map().name:
            world = client.load_world(a["map"])
    elif "Town03" not in world.get_map().name:
        world = client.load_world("Town03_Opt")      # this build ships Town03 as the layered Town03_Opt (same road network)
    st0 = world.get_settings()
    st = world.get_settings(); st.synchronous_mode = True; st.fixed_delta_seconds = 0.05; world.apply_settings(st)
    world.set_weather(carla.WeatherParameters.ClearNoon)
    m = world.get_map(); lib = world.get_blueprint_library()
    scenes, seen = [], set()
    for line in open(a["manifest"], encoding="utf-8"):
        s = json.loads(line)
        if s["layout"]["station"] not in seen and s["intervention"]["condition"] == "A0":
            seen.add(s["layout"]["station"]); scenes.append(s)
    rows, actors = [], []
    try:
        for s in scenes:
            lay = s["layout"]; p = lay["pose"]
            wp0 = m.get_waypoint(carla.Location(x=p["x"], y=p["y"], z=p["z"]))
            ego = world.spawn_actor(lib.find(s["ego"]["blueprint"]), carla.Transform(wp0.transform.location + carla.Location(z=0.5), wp0.transform.rotation))
            actors.append(ego); ego.set_simulate_physics(False)
            cams, qs = {}, {}
            for name, sp in specs.items():
                bp = lib.find("sensor.camera.rgb")
                for k, v in dict(image_size_x=sp["w"], image_size_y=sp["h"], fov=sp["fov"], **sp["attrs"]).items():
                    if bp.has_attribute(k):
                        bp.set_attribute(k, str(v))
                c = world.spawn_actor(bp, carla.Transform(carla.Location(x=sp["x"], y=0.0, z=sp["z"])), attach_to=ego)
                q = queue.Queue(); c.listen(q.put); cams[name], qs[name] = c, q; actors.append(c)
                if not rows:
                    json.dump({k: str(bp.get_attribute(k)).split("=")[-1].rstrip(")") for k in ("image_size_x", "image_size_y", "fov", "gamma", "exposure_mode", "exposure_compensation",
                               "shutter_speed", "iso", "fstop", "motion_blur_intensity", "bloom_intensity", "lens_flare_intensity", "sensor_tick",
                               "enable_postprocess_effects") if bp.has_attribute(k)}, open(out / f"camera_attributes_{name}.json", "w"), indent=1)
            for d in [float(x) for x in a["dists"].split(",")]:
                wp = wp0.previous(d)[0] if d > 0 else (wp0.next(-d)[0] if d < 0 else wp0)   # negative: ahead of the pose
                ego.set_transform(carla.Transform(wp.transform.location + carla.Location(z=0.05), wp.transform.rotation))
                for _ in range(6):
                    world.tick()
                light = find_relevant_traffic_light(world, ego, distance_threshold=120.0)
                if light is None:
                    rows.append(dict(station=lay["station"], dist=d, error="no governing light found")); continue
                try:
                    boxes = [dict(loc=_vec(b.location), ext=_vec(b.extent), rot=[b.rotation.pitch, b.rotation.yaw, b.rotation.roll]) for b in light.get_light_boxes()]
                except Exception as e:                      # not every build exposes the lamp boxes
                    boxes = []; print("get_light_boxes:", e)
                group = [g.id for g in light.get_group_traffic_lights()]
                stops = [_vec(w.transform.location) for w in light.get_stop_waypoints()]
                for state in STATES:
                    set_traffic_light_state(light, state, freeze=True)
                    for q in qs.values():
                        while not q.empty():
                            q.get()
                    for _ in range(8):
                        frame = world.tick()
                    files, frames, camtf = {}, {}, {}
                    for name, q in qs.items():
                        img = None
                        while img is None or img.frame < frame:
                            img = q.get(timeout=20.0)
                        f = f"{lay['station']}_d{int(d):02d}_{state}_{name}.png".replace("_d-", "_dm")
                        img.save_to_disk(str(out / "frames" / f)); files[name], frames[name] = f, img.frame
                        camtf[name] = _tf(cams[name].get_transform())
                    rays = []
                    cl = cams["ego"].get_transform().location
                    for b in boxes:
                        tgt = carla.Location(*b["loc"]); hit = world.cast_ray(cl, tgt)
                        h0 = min(hit, key=lambda h: h.location.distance(cl)) if hit else None
                        rays.append(dict(lamp_dist=round(cl.distance(tgt), 2), first_hit_dist=round(h0.location.distance(cl), 2) if h0 else None,
                                         first_hit_label=str(h0.label) if h0 else None))
                    rows.append(dict(station=lay["station"], junction=lay["junction"], dist=d, state_set=state, state_read=str(light.get_state()),
                                     world_frame=frame, image_frames=frames, files=files, light_id=light.id, light_type=light.type_id,
                                     light_tf=_tf(light.get_transform()), light_boxes=boxes, group=group, group_states={g.id: str(g.get_state()) for g in light.get_group_traffic_lights()},
                                     stop_waypoints=stops, ego_tf=_tf(ego.get_transform()), cam_tf=camtf, rays=rays, frozen=bool(light.is_frozen())))
                    print(lay["station"], d, state, str(light.get_state()), len(boxes), flush=True)
                set_traffic_light_state(light, "Green", freeze=True)
                light.freeze(False)
            for x in list(cams.values()) + [ego]:
                x.destroy(); actors.remove(x)
    finally:
        for x in actors:
            try:
                x.destroy()
            except Exception:
                pass
        world.apply_settings(st0)
        json.dump(dict(specs=specs, map=m.name, weather="ClearNoon", fixed_delta_seconds=0.05, server_version=client.get_server_version(), rows=rows),
                  open(out / "capture.json", "w"), indent=1)
    print("captures", len(rows))


def _rot(pitch, yaw, roll):
    cp, sp, cy, sy, cr, sr = (f(math.radians(x)) for x in (pitch, yaw, roll) for f in (math.cos, math.sin))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cr, sr = math.cos(math.radians(roll)), math.sin(math.radians(roll))
    # columns: forward, right, up of the Unreal frame (x forward, y right, z up)
    fwd = (cp * cy, cp * sy, sp)
    right = (cy * sp * sr - sy * cr, sy * sp * sr + cy * cr, -cp * sr)
    up = (-cy * sp * cr - sy * sr, -sy * sp * cr + cy * sr, cp * cr)
    return fwd, right, up


def project(pt, tf, w, h, fov):
    """World point -> (u, v, depth) for a camera with transform tf; None behind the camera."""
    fwd, right, up = _rot(*tf["rot"])
    d = [pt[i] - tf["loc"][i] for i in range(3)]
    x, y, z = (sum(d[i] * ax[i] for i in range(3)) for ax in (fwd, right, up))
    if x <= 0.1:
        return None
    f = w / (2.0 * math.tan(math.radians(fov) / 2.0))
    return w / 2.0 + f * y / x, h / 2.0 - f * z / x, x


def box_corners(b):
    fwd, right, up = _rot(*b["rot"])
    for sx in (-1, 1):
        for sy in (-1, 1):
            for sz in (-1, 1):
                yield [b["loc"][i] + sx * b["ext"][0] * fwd[i] + sy * b["ext"][1] * right[i] + sz * b["ext"][2] * up[i] for i in range(3)]


def analyze(d):
    import csv
    import numpy as np
    from PIL import Image
    import gi_frames
    d = Path(d); cap = json.load(open(d / "capture.json")); specs = cap["specs"]
    (d / "crops").mkdir(exist_ok=True)
    rows = [r for r in cap["rows"] if "error" not in r]
    key = lambda r: (r["station"], r["dist"])
    boxes_out, diff_out = [], []
    for k in sorted({key(r) for r in rows}):
        grp = {r["state_set"]: r for r in rows if key(r) == k}
        r0 = grp["Off"]
        for camname, space in SPACES.items():
            sp = specs[camname]
            imgs = {}
            for s, r in grp.items():
                raw = Image.open(d / "frames" / r["files"][camname]).convert("RGB")
                pre, (sx, sy, ox, oy) = gi_frames.to_space(raw, space)
                imgs[s] = (np.asarray(raw).astype(np.int16), np.asarray(pre).astype(np.int16))
            for stage, idx, (W, H) in (("raw", 0, (sp["w"], sp["h"])), ("model_input", 1, imgs["Off"][1].shape[1::-1])):
                mask = np.zeros((H, W), bool)
                for bi, b in enumerate(r0["light_boxes"]):
                    pts = [project(c, r0["cam_tf"][camname], sp["w"], sp["h"], sp["fov"]) for c in box_corners(b)]
                    if any(p is None for p in pts):
                        continue
                    us, vs = [p[0] for p in pts], [p[1] for p in pts]
                    if stage == "model_input":
                        us, vs = [u * sx + ox for u in us], [v * sy + oy for v in vs]
                    u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
                    inside = u1 > 0 and u0 < W and v1 > 0 and v0 < H
                    ray = r0["rays"][bi] if bi < len(r0["rays"]) else {}
                    row = dict(station=k[0], dist=k[1], camera=camname, stage=stage, light_id=r0["light_id"], box=bi, depth_m=round(pts[0][2], 2),
                               u0=round(u0, 1), v0=round(v0, 1), width_px=round(u1 - u0, 2), height_px=round(v1 - v0, 2), in_image=inside,
                               ray_first_hit_m=ray.get("first_hit_dist"), ray_lamp_m=ray.get("lamp_dist"), ray_label=ray.get("first_hit_label"))
                    if inside:
                        a0, a1, b0, b1 = max(0, int(math.floor(u0)) - 1), min(W, int(math.ceil(u1)) + 2), max(0, int(math.floor(v0)) - 1), min(H, int(math.ceil(v1)) + 2)
                        mask[b0:b1, a0:a1] = True
                        for s in STATES:
                            px = imgs[s][idx][b0:b1, a0:a1].reshape(-1, 3)
                            row[f"{s}_meanRGB"] = "/".join(str(int(x)) for x in px.mean(0))
                            row[f"{s}_maxRGB"] = "/".join(str(int(x)) for x in px[px.sum(1).argmax()])
                        if camname == "ego" and stage == "raw" or stage == "model_input":
                            z = 8 if stage == "raw" else 16
                            strip = Image.new("RGB", (len(STATES) * ((a1 - a0) * z + 4), (b1 - b0) * z))
                            for j, s in enumerate(STATES):
                                c = Image.fromarray(imgs[s][idx][b0:b1, a0:a1].astype("uint8")).resize(((a1 - a0) * z, (b1 - b0) * z), Image.NEAREST)
                                strip.paste(c, (j * ((a1 - a0) * z + 4), 0))
                            strip.save(d / "crops" / f"{k[0]}_d{int(k[1]):02d}_{camname}_{stage}_box{bi}.png")
                    boxes_out.append(row)
                for s1, s2 in (("Green", "Off"), ("Red", "Off"), ("Yellow", "Off"), ("Green", "Red"), ("Green", "Yellow"), ("Red", "Yellow")):
                    df = np.abs(imgs[s1][idx] - imgs[s2][idx]).max(2)
                    inm, outm = df[mask], df[~mask]
                    diff_out.append(dict(station=k[0], dist=k[1], camera=camname, stage=stage, pair=f"{s1}-{s2}", lamp_px=int(mask.sum()),
                                         lamp_changed_gt20=int((inm > 20).sum()) if inm.size else 0, lamp_max_diff=int(inm.max()) if inm.size else "",
                                         lamp_mean_diff=round(float(inm.mean()), 2) if inm.size else "",
                                         rest_changed_gt20=int((outm > 20).sum()), rest_max_diff=int(outm.max()), rest_mean_diff=round(float(outm.mean()), 3),
                                         rest_px=int(outm.size)))
    for name, data in (("tl_boxes.csv", boxes_out), ("tl_state_diff.csv", diff_out)):
        cols = []
        for r in data:
            cols += [c for c in r if c not in cols]
        w = csv.DictWriter(open(d / name, "w", newline="", encoding="utf-8"), fieldnames=cols); w.writeheader(); w.writerows(data)
    st = [dict(station=r["station"], dist=r["dist"], state_set=r["state_set"], state_read=r["state_read"], light_id=r["light_id"], frozen=r["frozen"],
               world_frame=r["world_frame"], frames_equal=len(set(r["image_frames"].values()) | {r["world_frame"]}) == 1, n_boxes=len(r["light_boxes"]),
               group=" ".join(map(str, r["group"])), light_yaw=r["light_tf"]["rot"][1], ego_yaw=r["ego_tf"]["rot"][1]) for r in rows]
    w = csv.DictWriter(open(d / "tl_states.csv", "w", newline="", encoding="utf-8"), fieldnames=list(st[0])); w.writeheader(); w.writerows(st)
    print("boxes", len(boxes_out), "diff rows", len(diff_out), "captures", len(st))


if __name__ == "__main__":
    if sys.argv[1] == "selfcheck":
        tf = dict(loc=[0, 0, 2], rot=[0, 0, 0])
        u, v, z = project([10, 0, 2], tf, 1280, 720, 90.0); assert abs(u - 640) < 1e-6 and abs(v - 360) < 1e-6 and z == 10
        u, v, _ = project([10, 1, 3], tf, 1280, 720, 90.0); assert u > 640 and v < 360          # right of and above the axis
        u, v, _ = project([0, 10, 2], dict(loc=[0, 0, 2], rot=[0, 90, 0]), 1280, 720, 90.0); assert abs(u - 640) < 1e-6
        u, v, _ = project([10, 0, 2], dict(loc=[0, 0, 2], rot=[10, 0, 0]), 1280, 720, 90.0); assert v > 360   # camera pitched up: point moves down
        assert project([-5, 0, 2], tf, 1280, 720, 90.0) is None
        print("ok")
    elif sys.argv[1] == "capture":
        a = dict(port=2000, dists="45,35,25,15,8,3")
        a.update({sys.argv[i][2:]: sys.argv[i + 1] for i in range(2, len(sys.argv), 2)})
        capture(a)
    else:
        analyze(sys.argv[2])
