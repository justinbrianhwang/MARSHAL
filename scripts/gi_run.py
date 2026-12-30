"""Run controlled intervention scenes in CARLA (gesture intervention study).

    python scripts/gi_run.py build --out <dir> --stations a,b,c --seeds 0,1,2     -> <dir>/manifest.jsonl
    python scripts/gi_run.py run --manifest <dir>/manifest.jsonl --out-root <runs> --controller oracle_exp [--ids ..]
                                 [--frames ego|none] [--port 2000]

One process runs one controller (a learned model needs its own interpreter). Episodes go to
<out-root>/<controller>/gen_<scenario_id>/ and are never overwritten: an existing episode of the same configuration is
skipped, which makes the run resumable. The episode itself is run by scenegen_run.run_one (runner v3.6), unchanged.

--frames ego   keep the 1280x720 ego camera PNG of every --ego-every-th tick (default 4 = 5 Hz), drop the chase camera
--frames all   keep both cameras
--frames none  cameras stay attached and rendered, nothing is written (privileged and scripted controllers only:
               the in-memory ego frame is dropped too)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]


def _build(a) -> None:
    from marshal_bench.intervention import scenes as S
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = S.build(a.stations.split(","), [int(x) for x in a.seeds.split(",")], extended="followup" if a.followup else "controls" if a.controls else a.extended)
    if a.only:
        rows = [r for r in rows if r["intervention"]["condition"] in set(a.only.split(","))]
    p = out / "manifest.jsonl"
    if p.exists():
        sys.exit(f"{p} exists; a frozen manifest is never overwritten")
    with open(p, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    print("wrote", p, len(rows))


def _mute(C, which) -> None:
    def no_write(fn):
        def f(*args, **kw):
            cam = fn(*args, **kw)
            if cam is not None:
                cam.stop()
                cam.listen(lambda img: None)
            return cam
        return f
    for name in which:
        setattr(C, name, no_write(getattr(C, name)))


def _decimate_ego(C, every: int) -> None:
    """Ego camera: every frame still reaches the in-memory stream a camera model reads; a PNG is written for every
    `every`-th simulator frame only (a full-rate PNG stream costs about 130 s and 1.3 GB per 45 s episode)."""
    import os
    import time as _t
    import numpy as np
    attach0 = C.attach_ego_camera

    def attach(world, ego, frames_dir, ctx=None):
        cam = attach0(world, ego, frames_dir, ctx)
        cam.stop()
        fdir = os.path.abspath(frames_dir)

        def on_image(img):
            bgra = np.frombuffer(img.raw_data, dtype=np.uint8).reshape((img.height, img.width, 4))
            rgb = bgra[:, :, :3][:, :, ::-1].copy()
            if ctx is not None:
                ctx.latest_ego_frame = rgb
                ctx.latest_ego_frame_meta = (int(img.frame), float(img.timestamp), _t.perf_counter(), rgb)
            if img.frame % every == 0:
                img.save_to_disk(os.path.join(fdir, f"{img.frame:08d}.png"))
        cam.listen(on_image)
        return cam
    C.attach_ego_camera = attach


def _index_model_inputs(controller: str) -> None:
    """Record which simulator time each saved model-input image belongs to (dump_index.csv next to the images), and for
    InterFuser also keep the raw sensor arrays the adapter transforms (the adapter's own dump is a downsized composite).
    The adapters are not edited: their dump methods are wrapped."""
    import os
    if controller == "interfuser":
        from marshal_bench.controllers.interfuser_model import InterFuserController as K
        name = "_maybe_save_debug_artifacts"
    elif controller in ("aim", "cilrs", "neat"):
        from marshal_bench.controllers import _legacy_vision_common as L
        K = next(v for v in vars(L).values() if isinstance(v, type) and hasattr(v, "_maybe_save_debug_images"))
        name = "_maybe_save_debug_images"
    else:
        return
    base = getattr(K, name)

    def wrapped(self, *args, **kw):
        n = self._debug_saved
        base(self, *args, **kw)
        if self._debug_saved > n and self._debug_dir:
            sim_time = kw.get("sim_time", args[0] if controller == "interfuser" else None)
            frame = kw.get("frame", args[1] if controller == "interfuser" and len(args) > 1 else None)
            with open(os.path.join(self._debug_dir, "dump_index.csv"), "a", encoding="utf-8") as fh:
                fh.write(f"{n},{sim_time},{frame}\n")
            if controller == "interfuser":
                from PIL import Image
                import numpy as np
                for k in ("rgb", "rgb_left", "rgb_right"):
                    Image.fromarray(self._last_debug[k]).save(os.path.join(self._debug_dir, f"raw_{k}_{n:03d}.png"))
                np.save(os.path.join(self._debug_dir, f"raw_lidar_{n:03d}.npy"), self._last_debug["lidar"])
    setattr(K, name, wrapped)


def _tick_index() -> None:
    """Write <episode>/tick_index.csv (sim_time, simulator frame) for every controller step, so a saved camera frame
    (named by simulator frame) can be matched to the episode time exactly. Logging only: the controller is untouched."""
    import os
    import marshal_bench.controllers as MC
    make0 = MC.make_controller

    def make(name, config=None):
        ctl = make0(name, config=config)
        if ctl is None:
            return ctl
        lg = (config or {}).get("_episode_logger")
        path = os.path.join(lg.episode_dir, "tick_index.csv") if lg is not None else None
        setup0, step0, box = ctl.setup, ctl.step, {}

        def setup(world, *args, **kw):
            box["world"] = world
            return setup0(world, *args, **kw)

        def step(obs, dt):
            try:
                if path and "world" in box:
                    with open(path, "a", encoding="utf-8") as fh:
                        fh.write(f"{float((obs or {}).get('sim_time')):.2f},{box['world'].get_snapshot().frame}\n")
            except Exception:  # noqa: BLE001
                pass
            return step0(obs, dt)
        ctl.setup, ctl.step = setup, step
        return ctl
    MC.make_controller = make


PROBES = []   # sensors of the running episode that the runner itself must remove
PROBE_SPECS = {   # camera specs of the model adapters (aim: _legacy_vision_common._attach_sensors; interfuser: _camera_specs)
    "aim_rgb": dict(w=400, h=300, fov=100, x=1.3, z=2.3, attrs={}),
    "interfuser_rgb": dict(w=800, h=600, fov=100, x=1.3, z=2.3,
                           attrs={"lens_circle_multiplier": "3.0", "lens_circle_falloff": "3.0",
                                  "chromatic_aberration_intensity": "0.5", "chromatic_aberration_offset": "0"}),
}


def _probe_cams(C, every: int) -> None:
    """Sensor probe: cameras with the model adapters' own specs, mounted next to the ego camera and written as PNG.
    Used with a controller that drives the same path in every condition, so the frames of two conditions are taken
    from the same place at the same time. No controller reads them."""
    import os
    attach0 = C.attach_ego_camera

    def attach(world, ego, frames_dir, ctx=None):
        cam = attach0(world, ego, frames_dir, ctx)
        carla = C.import_carla()
        for name, sp in PROBE_SPECS.items():
            bp = world.get_blueprint_library().find("sensor.camera.rgb")
            for k, v in dict(image_size_x=sp["w"], image_size_y=sp["h"], fov=sp["fov"], **sp["attrs"]).items():
                if bp.has_attribute(k):
                    bp.set_attribute(k, str(v))
            d = os.path.join(os.path.dirname(os.path.abspath(frames_dir)), f"probe_{name}")
            os.makedirs(d, exist_ok=True)
            p = world.spawn_actor(bp, carla.Transform(carla.Location(x=sp["x"], y=0.0, z=sp["z"])), attach_to=ego)
            p.listen(lambda img, d=d: img.save_to_disk(os.path.join(d, f"{img.frame:08d}.png")) if img.frame % every == 0 else None)
            PROBES.append(p)
        return cam
    C.attach_ego_camera = attach


def _drop_probes() -> None:
    while PROBES:
        p = PROBES.pop()
        for f in (p.stop, p.destroy):
            try:
                f()
            except Exception:  # noqa: BLE001
                pass


def model_section(controller: str, out_root: Path, scenario_id: str) -> dict:
    """Adapter settings of a learned model: the values scripts/_run_more_e2e_sweep.py passes for the benchmark runs
    (checkpoint, source tree, leaderboard sensor profile), plus a denser dump of the model's own input frames."""
    M = ROOT / "Models"
    common = dict(debug_dir=str((out_root / controller / "_model_inputs" / scenario_id).resolve()), log_every_n=20,
                  save_debug_every_n=10, max_debug_frames=120, sensor_timeout_s=0.75)
    if controller == "interfuser":
        return dict(common, ckpt_path=str(M / "InterFuser_ckpt" / "interfuser.pth"), interfuser_root=str(M / "InterFuser"),
                    speed_input="forward", route_sample_m=50, sensor_profile="leaderboard", step_on_sensor_data=True,
                    hold_odd_step_control=True)
    if controller in ("aim", "cilrs"):
        return dict(common, ckpt_path=str(M / controller.upper() / controller / "best_model.pth"),
                    src_root=str(M / controller.upper() / "src"), device="cuda", precision="fp32")
    if controller == "neat":
        return dict(common, encoder_ckpt=str(M / "NEAT" / "neat" / "best_encoder.pth"),
                    decoder_ckpt=str(M / "NEAT" / "neat" / "best_decoder.pth"), src_root=str(M / "NEAT" / "src"),
                    device="cuda", precision="fp32")
    if controller == "tcp":
        return dict(common, ckpt_path=str(M / "TCP" / "checkpoints" / "tcp_b2d.ckpt"))
    return {}


def _run(a) -> None:
    import scenegen_run as R
    compile0 = R.compile_scene

    def compile_with_model(sc):
        cfg = compile0(sc)
        sec = model_section(a.controller, Path(a.out_root), sc["scenario_id"])
        if sec:
            cfg[a.controller] = sec
        iv = sc.get("intervention") or {}
        if "officer" in cfg and iv.get("officer_overrides"):       # declared appearance factor (blueprint, hand prop)
            cfg["officer"].update(iv["officer_overrides"])
        YAW[0] = float(iv.get("officer_yaw_offset_deg") or 0.0)    # declared orientation factor
        PARK[0] = iv.get("occluder_park")                           # declared parking place of the control truck
        return cfg
    R.compile_scene = compile_with_model
    from marshal_bench.scenarios import _common as C0
    YAW, PARK = [0.0], [None]
    route0 = C0.officer_transform_on_ego_route       # the placement run_scenario calls (its fallback is inside it)

    def turned(*args, **kw):
        tf = route0(*args, **kw)
        tf.rotation.yaw += YAW[0]
        return tf
    C0.officer_transform_on_ego_route = turned
    from marshal_bench.scenarios import marshal_generated_demo as GD
    start0 = GD._Gen._start_actor

    def start(self, e, t):          # the executor parks an occluding truck at its entity position; a control truck
        start0(self, e, t)          # starts from the same waiting spot and parks at the declared other place
        if e.get("action") == "occlude" and PARK[0] and e["actor"] in self.paths:
            self.paths[e["actor"]]["park"] = self.loc(PARK[0]["s"], PARK[0]["lat"], 0.02)
    GD._Gen._start_actor = start
    _index_model_inputs(a.controller)
    _tick_index()
    from marshal_bench.scenarios import _common as C
    from marshal_bench.utils.carla_api_compat import import_carla
    from marshal_bench.utils.logging_utils import setup_root_logger
    if a.frames == "ego":
        _mute(C, ["attach_chase_camera"])
        if a.ego_every > 1:
            _decimate_ego(C, a.ego_every)
        if a.probe:
            _probe_cams(C, a.ego_every)
    elif a.frames == "none":
        _mute(C, ["attach_chase_camera", "attach_ego_camera"])
    rows = [json.loads(l) for l in open(a.manifest, encoding="utf-8")]
    if a.ids:
        want = set(a.ids.split(","))
        rows = [r for r in rows if r["scenario_id"] in want or r["intervention"]["block"] in want
                or r["intervention"]["condition"] in want]
    setup_root_logger()
    carla = import_carla()
    client = carla.Client("127.0.0.1", a.port)
    client.set_timeout(120.0)
    name = client.get_world().get_map().name.rsplit("/", 1)[-1].lower()
    if name not in ("town03", "town03_opt"):
        sys.exit(f"CARLA is on {name}, expected Town03")
    out_root = Path(a.out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    for sc in rows:
        for attempt in range(3):
            row = R.run_one(client, sc, a.controller, out_root)
            _drop_probes()
            row.update(attempt=attempt, wall=time.strftime("%F %T"), frames=a.frames)
            with open(out_root / "run_log.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({k: v for k, v in row.items() if k != "traceback"}, default=str) + "\n")
            if not R._setup_lost_world(row):
                break
            ep = Path(row["episode_dir"])
            dst = out_root / "_invalid_setup" / a.controller / f"{ep.name}_attempt{attempt}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            ep.rename(dst)
            client = carla.Client("127.0.0.1", a.port)
            client.set_timeout(120.0)
            client.get_world().tick()


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--out", required=True)
    b.add_argument("--stations", required=True)
    b.add_argument("--seeds", default="0,1,2")
    b.add_argument("--extended", action="store_true", help="the extended conditions (scenes.stage3) instead of A0-A3")
    b.add_argument("--controls", action="store_true", help="the controls added after the design review (scenes.controls)")
    b.add_argument("--followup", action="store_true", help="the exploratory lateral-distance conditions (scenes.followup)")
    b.add_argument("--only", default="", help="comma-separated condition ids to keep")
    r = sub.add_parser("run")
    r.add_argument("--manifest", required=True)
    r.add_argument("--out-root", required=True)
    r.add_argument("--controller", required=True)
    r.add_argument("--ids", default="")
    r.add_argument("--frames", choices=("ego", "all", "none"), default="ego")
    r.add_argument("--ego-every", type=int, default=4, help="write the ego PNG of every n-th simulator frame (20 Hz / n)")
    r.add_argument("--probe", action="store_true", help="also record cameras with the model adapters' specs (--frames ego)")
    r.add_argument("--port", type=int, default=2000)
    a = ap.parse_args()
    _build(a) if a.cmd == "build" else _run(a)


if __name__ == "__main__":
    main()
