"""Run generated scenes in CARLA (plan step 8, each launch approved): compile -> executor -> episode directory.

  python scripts/scenegen_run.py --manifest reports/scenario_generation/data/seed_0/manifest.jsonl \
      --ids sg0-..,sg0-.. --controller oracle --port 2000 --out-root tmp/_scenegen/runs

Controllers: oracle (privileged reference) and the scripted fixtures (scripted_always_stop, scripted_always_proceed,
scripted_obey_any_gesture, ...). No learned model and no paid API is reachable from here.
Episodes go to <out-root>/<controller>/<scenario_id>/ (never inside earlier result trees).
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from marshal_bench.scenegen.compile import compile_scene  # noqa: E402
from marshal_bench.utils.carla_api_compat import import_carla  # noqa: E402
from marshal_bench.utils.logging_utils import EpisodeLogger, setup_root_logger  # noqa: E402

ALLOWED = ("oracle", "oracle_exp", "oracle_diag", "baseline", "scripted_always_stop", "scripted_always_proceed", "scripted_obey_any_gesture",
           "scripted_normal_stop", "scripted_constant_go")


def _jsonable(o):
    if o is None or isinstance(o, (str, int, float, bool)):
        return o
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    return str(o)


def run_one(client, sc: dict, controller: str, out_root: Path) -> dict:
    if sc["status"] != "VALID":   # a rejected candidate is never executed; logged so the run record stays complete
        return dict(scenario_id=sc["scenario_id"], controller=controller, config_hash=sc["config_hash"], status=sc["status"],
                    exception=f"not executed: scene is {sc['status']}")
    cfg = compile_scene(sc)
    cfg["controller"] = controller
    cfg["protocol_version"] = "v2"          # standard telemetry and legacy scoring files; the official grade is the adapter
    cfg["generator"] = dict(name="scenegen", scenario_id=sc["scenario_id"], config_hash=sc["config_hash"])
    root = out_root / controller
    root.mkdir(parents=True, exist_ok=True)
    ep_dir = root / cfg["episode_id"]
    if ep_dir.exists():     # reuse only a run of the same scene configuration; never overwrite a different one
        rj = ep_dir / "result.json"
        same = rj.exists() and f'"config_hash": "{sc["config_hash"]}"' in rj.read_text(encoding="utf-8")
        return dict(scenario_id=sc["scenario_id"], controller=controller, episode_dir=str(ep_dir),
                    **(dict(skipped="exists") if same else dict(exception="episode folder exists with another configuration")))
    logger = EpisodeLogger(cfg["episode_id"], output_root=str(root))
    cfg["_episode_logger"] = logger
    mod = importlib.import_module("marshal_bench.scenarios.marshal_generated_demo")
    t0 = time.perf_counter()
    result, err, tb = {}, None, None
    try:
        result = mod.run(client, cfg, logger)
    except Exception as e:  # noqa: BLE001
        err, tb = repr(e), traceback.format_exc()
    finally:
        try:
            logger.close()
        except Exception:  # noqa: BLE001
            pass
    row = dict(scenario_id=sc["scenario_id"], controller=controller, config_hash=sc["config_hash"], cell=sc["cell"],
               motif_set=sc["motif_set"], levels=sc["levels"], station=sc["layout"]["station"],
               expected=[p["action"] for p in sc["expected"]["phases"]], family=sc["evaluator"]["family"],
               terminated_reason=result.get("terminated_reason", "error" if err else None),
               scene_valid=(result.get("scene_setup") or {}).get("valid"), scene_errors=(result.get("scene_setup") or {}).get("errors"),
               runtime_s=round(time.perf_counter() - t0, 2), exception=err, traceback=tb, episode_dir=logger.episode_dir)
    with open(os.path.join(logger.episode_dir, "result.json"), "w", encoding="utf-8") as fh:
        json.dump({"result": _jsonable(result), "row": row, "scene": sc}, fh, indent=1, default=str)
    print(f"{controller} {sc['scenario_id']} {row['terminated_reason']} {row['runtime_s']} s err={err}", flush=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--ids", required=True, help="comma-separated scenario ids, or @file with one id per line")
    ap.add_argument("--controller", action="append", required=True, choices=ALLOWED)
    ap.add_argument("--port", type=int, default=2000)
    ap.add_argument("--out-root", default=str(ROOT / "tmp/_scenegen/runs"))
    ap.add_argument("--no-frames", action="store_true",
                    help="cameras stay attached and rendered (gesture render check unchanged) but no PNG is written")
    a = ap.parse_args()
    if a.no_frames:
        from marshal_bench.scenarios import _common as C

        def _no_write(fn):
            def f(*args, **kw):
                cam = fn(*args, **kw)
                if cam is not None:
                    cam.stop(); cam.listen(lambda img: None)
                return cam
            return f
        C.attach_chase_camera, C.attach_ego_camera = _no_write(C.attach_chase_camera), _no_write(C.attach_ego_camera)
    ids = [x.strip() for x in (open(a.ids[1:]).read().split() if a.ids.startswith("@") else a.ids.split(",")) if x.strip()]
    rows = {r["scenario_id"]: r for r in map(json.loads, open(a.manifest, encoding="utf-8")) if r["scenario_id"] in set(ids)}
    missing = [i for i in ids if i not in rows]
    if missing:
        sys.exit(f"ids not in manifest: {missing}")
    setup_root_logger()
    carla = import_carla()
    client = carla.Client("127.0.0.1", a.port)
    client.set_timeout(120.0)
    name = client.get_world().get_map().name.rsplit("/", 1)[-1].lower()
    if name not in ("town03", "town03_opt"):
        sys.exit(f"CARLA is on {name}, expected Town03")
    out_root = Path(a.out_root)
    log_path = out_root / "run_log.jsonl"
    out_root.mkdir(parents=True, exist_ok=True)
    for ctl in a.controller:
        for i in ids:
            for attempt in range(3):
                row = run_one(client, rows[i], ctl, out_root)
                row["attempt"] = attempt
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({k: v for k, v in row.items() if k != "traceback"}, default=str) + "\n")
                if not _setup_lost_world(row):
                    break
                # The signal stimulus was not set up (no governing light in the client snapshot, or the pinned state not
                # yet visible): the scene was never set up as specified, so it is
                # not a result. Keep the episode under _invalid_setup/, reconnect, and run the scene again.
                ep = Path(row["episode_dir"])
                dst = out_root / "_invalid_setup" / ctl / f"{ep.name}_attempt{attempt}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                ep.rename(dst)
                client = carla.Client("127.0.0.1", a.port)
                client.set_timeout(120.0)
                client.get_world().tick()


def _setup_lost_world(row: dict) -> bool:
    errs = " ".join(row.get("scene_errors") or [])
    return row.get("scene_valid") is False and bool(row.get("episode_dir")) and \
        ("no governing light was found" in errs or "traffic light stimulus mismatch" in errs)


if __name__ == "__main__":
    main()
