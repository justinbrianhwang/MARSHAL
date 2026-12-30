"""Locked, resumable batch execution of generated scenes (both oracles per scene, same compiled configuration).

    python scripts/scenegen_batch_v3.py lock --manifest <manifest.jsonl> --ids @<ids.txt> --out-root <dir> \
        --controller oracle --controller oracle_exp
    python scripts/scenegen_batch_v3.py run --out-root <dir> [--port 2000] [--no-frames]

`lock` writes <dir>/run_lock.json: the manifest sha256, every scene's config_hash, the controllers and the sha256 of
every file the execution and the grading depend on. `run` refuses to start, and stops before the next episode, when the
manifest, a scene's config_hash or any locked file differs from the lock (exit 3). Each scene is run with every locked
controller back to back from the same manifest row. Finished episodes (result.json with the scene's config_hash and the
lock id) are skipped, so an interrupted run resumes; a partial episode folder is moved to <dir>/_incomplete/.

Stops (exit code): 3 lock mismatch, 4 simulator unreachable / repeated simulator errors, 5 repeated render failures,
6 repeated invalid scenes, 7 low disk space. A controller's driving failure is never a stop.
Progress: <dir>/progress.json after every episode; episode rows: <dir>/run_log.jsonl.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

LOCKED_FILES = [
    "marshal_bench/controllers/oracle.py", "marshal_bench/controllers/oracle_exp.py",
    "marshal_bench/evaluation/phase_eval.py", "scripts/area_eval_v073.py",
    "reports/marshal_comprehensive_validation/scripts/gs_eval.py", "scripts/scenegen_eval.py",
    "scripts/scenegen_run.py", "scripts/scenegen_batch_v3.py",
    "marshal_bench/scenarios/_common.py", "marshal_bench/actors/scene_actors.py",
    "marshal_bench/scenarios/marshal_generated_demo.py", "marshal_bench/scenegen/compile.py",
    "marshal_bench/controllers/lane_route.py", "marshal_bench/controllers/base.py",
    "marshal_bench/actors/traffic_officer.py", "marshal_bench/scenarios/scene_trace.py",
    "marshal_bench/scenegen/observation.py",
]
STOP_REPEAT = 5          # consecutive identical system failures before a stop
MIN_FREE_GB = 50.0


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def file_hashes() -> dict:
    return {f: sha256(ROOT / f) for f in LOCKED_FILES}


def load_manifest(path: str) -> dict:
    return {r["scenario_id"]: r for r in map(json.loads, open(path, encoding="utf-8"))}


def cmd_lock(a) -> None:
    out = Path(a.out_root)
    out.mkdir(parents=True, exist_ok=True)
    lock_path = out / "run_lock.json"
    if lock_path.exists():
        sys.exit(f"{lock_path} exists; a lock is never replaced (use a new out-root)")
    ids = [x.strip() for x in (open(a.ids[1:]).read().split() if a.ids.startswith("@") else a.ids.split(",")) if x.strip()]
    rows = load_manifest(a.manifest)
    missing = [i for i in ids if i not in rows]
    bad = [i for i in ids if i in rows and rows[i]["status"] != "VALID"]
    if missing or bad or len(set(ids)) != len(ids):
        sys.exit(f"ids not usable: missing={missing[:5]} not_valid={bad[:5]} duplicates={len(ids) - len(set(ids))}")
    lock = dict(created=time.strftime("%F %T"), manifest=str(Path(a.manifest).as_posix()),
                manifest_sha256=sha256(Path(a.manifest)), controllers=a.controller,
                scenes=[dict(scenario_id=i, config_hash=rows[i]["config_hash"]) for i in ids], files=file_hashes())
    lock["lock_id"] = hashlib.sha256(json.dumps(lock, sort_keys=True).encode()).hexdigest()[:16]
    lock_path.write_text(json.dumps(lock, indent=1), encoding="utf-8")
    print("locked", lock["lock_id"], len(ids), "scenes x", len(a.controller), "controllers ->", lock_path)


def verify(lock: dict, rows: dict | None = None) -> list:
    """Every difference between the lock and the current files / manifest."""
    errs = []
    if sha256(ROOT / lock["manifest"]) != lock["manifest_sha256"]:
        errs.append("manifest sha256 differs from the lock")
    for f, h in lock["files"].items():
        if not (ROOT / f).exists() or sha256(ROOT / f) != h:
            errs.append(f"locked file changed: {f}")
    if rows is not None:
        for s in lock["scenes"]:
            r = rows.get(s["scenario_id"])
            if r is None or r["config_hash"] != s["config_hash"] or r["status"] != "VALID":
                errs.append(f"scene differs from the lock: {s['scenario_id']}")
    return errs


def episode_done(ep: Path, config_hash: str, lock_id: str) -> bool:
    """A finished episode of this lock. A simulator exception is run once more (its folder kept aside first)."""
    rj = ep / "result.json"
    if not rj.exists():
        return False
    d = json.loads(rj.read_text(encoding="utf-8"))
    prov = d.get("run_provenance", {})
    if d.get("scene", {}).get("config_hash") != config_hash or prov.get("lock_id") != lock_id:
        return False
    return not d.get("row", {}).get("exception") or bool(prov.get("retry_of"))


def free_gb(p: Path) -> float:
    return shutil.disk_usage(p).free / 1e9


def cmd_run(a) -> int:
    import scenegen_run as SR
    out = Path(a.out_root)
    lock = json.loads((out / "run_lock.json").read_text(encoding="utf-8"))
    rows = load_manifest(str(ROOT / lock["manifest"]))
    errs = verify(lock, rows)
    if errs:
        print("LOCK_MISMATCH", errs, flush=True)
        return 3
    if a.no_frames:
        from marshal_bench.scenarios import _common as C

        def _no_write(fn):
            def f(*args, **kw):
                cam = fn(*args, **kw)
                if cam is not None:
                    cam.stop()
                    cam.listen(lambda img: None)
                return cam
            return f
        C.attach_chase_camera, C.attach_ego_camera = _no_write(C.attach_chase_camera), _no_write(C.attach_ego_camera)
    from marshal_bench.utils.carla_api_compat import import_carla
    from marshal_bench.utils.logging_utils import setup_root_logger
    setup_root_logger()
    carla = import_carla()

    def connect():
        c = carla.Client("127.0.0.1", a.port)
        c.set_timeout(120.0)
        name = c.get_world().get_map().name.rsplit("/", 1)[-1].lower()
        if name not in ("town03", "town03_opt"):
            raise RuntimeError(f"CARLA is on {name}, expected Town03")
        return c

    try:
        client = connect()
    except Exception as e:  # noqa: BLE001
        print("SIM_UNREACHABLE", repr(e), flush=True)
        return 4
    total = len(lock["scenes"]) * len(lock["controllers"])
    log_path, prog_path = out / "run_log.jsonl", out / "progress.json"
    streak = {"exception": 0, "render": 0, "invalid": 0}
    t_start, n_new, rt_sum = time.time(), 0, 0.0
    for s in lock["scenes"]:
        for ctl in lock["controllers"]:
            ep = out / ctl / f"gen_{s['scenario_id']}"
            if episode_done(ep, s["config_hash"], lock["lock_id"]):
                continue
            errs = verify(lock)
            if errs:
                print("LOCK_MISMATCH", errs, flush=True)
                return 3
            if free_gb(out) < MIN_FREE_GB:
                print("LOW_DISK", round(free_gb(out), 1), flush=True)
                return 7
            retry_of = None
            if ep.exists():     # interrupted or simulator-error episode: keep it aside, never overwrite
                dst = out / "_incomplete" / ctl / f"{ep.name}_{time.strftime('%Y%m%d_%H%M%S')}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                ep.rename(dst)
                retry_of = str(dst.relative_to(out).as_posix())
            for attempt in range(3):
                row = SR.run_one(client, rows[s["scenario_id"]], ctl, out)
                row.update(attempt=attempt, lock_id=lock["lock_id"])
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({k: v for k, v in row.items() if k != "traceback"}, default=str) + "\n")
                if not SR._setup_lost_world(row):
                    break
                epd = Path(row["episode_dir"])
                dst = out / "_invalid_setup" / ctl / f"{epd.name}_attempt{attempt}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                epd.rename(dst)
                client = connect()
                client.get_world().tick()
            rj = ep / "result.json"
            if rj.exists():
                d = json.loads(rj.read_text(encoding="utf-8"))
                d["run_provenance"] = dict(lock_id=lock["lock_id"], manifest_sha256=lock["manifest_sha256"],
                                           files=lock["files"], attempt=row["attempt"], finished=time.strftime("%F %T"),
                                           retry_of=retry_of)
                rj.write_text(json.dumps(d, indent=1, default=str), encoding="utf-8")
            n_new += 1
            rt_sum += float(row.get("runtime_s") or 0.0)
            errs_txt = " ".join(row.get("scene_errors") or [])
            streak["exception"] = streak["exception"] + 1 if row.get("exception") else 0
            streak["render"] = streak["render"] + 1 if "render" in errs_txt.lower() else 0
            streak["invalid"] = streak["invalid"] + 1 if row.get("scene_valid") is False else 0
            done = sum(1 for s2 in lock["scenes"] for c2 in lock["controllers"]
                       if (out / c2 / f"gen_{s2['scenario_id']}" / "result.json").exists())
            el = time.time() - t_start
            prog = dict(updated=time.strftime("%F %T"), lock_id=lock["lock_id"], done=done, total=total,
                        new_this_session=n_new, mean_runtime_s=round(rt_sum / n_new, 2),
                        mean_wall_per_episode_s=round(el / n_new, 2),
                        eta_h=round((total - done) * el / n_new / 3600, 2), free_gb=round(free_gb(out), 1),
                        streak=streak)
            prog_path.write_text(json.dumps(prog, indent=1), encoding="utf-8")
            if streak["exception"] >= STOP_REPEAT:
                print("REPEATED_SIM_ERRORS", row.get("exception"), flush=True)
                return 4
            if row.get("exception"):
                try:
                    client = connect()
                except Exception as e:  # noqa: BLE001
                    print("SIM_UNREACHABLE", repr(e), flush=True)
                    return 4
            if streak["render"] >= STOP_REPEAT:
                print("REPEATED_RENDER_FAILURES", errs_txt[:300], flush=True)
                return 5
            if streak["invalid"] >= STOP_REPEAT:
                print("REPEATED_INVALID", errs_txt[:300], flush=True)
                return 6
    print("BATCH_DONE", lock["lock_id"], flush=True)
    return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("lock")
    lk.add_argument("--manifest", required=True)
    lk.add_argument("--ids", required=True)
    lk.add_argument("--out-root", required=True)
    lk.add_argument("--controller", action="append", required=True, choices=("oracle", "oracle_exp"))
    rn = sub.add_parser("run")
    rn.add_argument("--out-root", required=True)
    rn.add_argument("--port", type=int, default=2000)
    rn.add_argument("--no-frames", action="store_true")
    a = ap.parse_args()
    if a.cmd == "lock":
        cmd_lock(a)
    else:
        sys.exit(cmd_run(a))


if __name__ == "__main__":
    main()
