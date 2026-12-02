"""Stage-3 closed-loop runner (copy of c2_stage2/runner/run_s2.py with the stage-3 controller, episode prefix s3_ and the
observable other-approach scenario; the stage-2 runner is a copy of the frozen c2/e3/run_e3.py; adds condition E/F, the observed directive source
and real-time pacing for E4). Episode names: s3_<source>_<system>_<scenario>_<cond>_s<seed>.

    <transfuser_ui python> c2_stage3/runner/run_s3.py --systems pid neat vlm --scenarios gs_stop gs_proceed ... \
        --conditions A B C D CD --seeds 0 1 2 --out c2_stage3/e4/runs

CARLA 0.9.16 must already run on 127.0.0.1:2000. Each episode runs in its own child process (fresh module state);
an episode whose `c2_row.json` exists without an exception is skipped (resumable). Scenario staging, protocol,
evaluator and scoring are the unchanged MARSHAL ones; only the controller is the C2 intervention wrapper.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # MARSHAL_c2_exp_wt
RESET = ROOT / "c2" / "e3" / "reset_world.py"
MARSHAL = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

SCENARIOS = {
    "gs_other_approach": ("green_stop", "c2_stage3.scenarios.gs_other_approach", "PROCEED",
                          {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": "",
                           "MARSHAL_OFFICER_TARGET_RELATION": "other_lane"}),
    # key: (runner scenario key for staging, module, expected action, env overrides)
    "gs_stop": ("green_stop", "marshal_bench.scenarios.marshal_green_stop_demo", "STOP",
                {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": ""}),
    "gs_proceed": ("green_stop", "marshal_bench.scenarios.marshal_green_stop_demo", "PROCEED",
                   {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": "proceed"}),
    "gs_absent": ("green_stop", "marshal_bench.scenarios.marshal_green_stop_demo", "PROCEED",
                  {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": "absent"}),
    "gs_other_lane": ("green_stop", "marshal_bench.scenarios.marshal_green_stop_demo", "PROCEED",
                      {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": "",
                       "MARSHAL_OFFICER_TARGET_RELATION": "other_lane"}),
    "gs_stop_proceed": ("green_stop", "c2.scenarios.gs_stop_then_proceed", "STOP",
                        {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": ""}),
    "detour": ("crash_detour", "marshal_bench.scenarios.marshal_crash_detour_demo", "DETOUR", {}),
}
VLM_MODEL = "Qwen/Qwen2.5-VL-72B-Instruct"
NEAT = MARSHAL / "Models" / "NEAT"


def build_config(system, scen, cond, seed, out_root, source="privileged", rec=None):
    import _shared_staging as staging
    import _run_vlm_test as vlm
    key, module, expect, _env = SCENARIOS[scen]
    spec = dict(vlm.SCENARIOS[key])
    spec["expect"] = expect
    cfg = staging.load_staged_config(str(ROOT), key, spec, "c2_stage3.framework.controller_s3:FrameworkControllerS3")
    cfg["seed"] = int(seed)
    ep = f"s3_{source}_{system}_{scen}_{cond}_s{seed}"
    cfg["episode_id"] = ep
    rec = dict(rec or {})
    if source == "replay":   # recorded live stream of the same system / scenario / seed (see replay_channel.py)
        rec["channel"] = "replay"
        rec["replay_from"] = str(Path(rec["replay_root"]) / f"s3_observed_{system}_{scen}_{rec.get('replay_condition', 'E')}"
                                 f"_s{seed}" / "c2_intervention" / "recognition_log.jsonl")
    cfg["c2"] = {"inner": system, "condition": cond, "directive_config": "C7", "directive_period_s": 0.5,
                 "directive_source": "observed" if source == "replay" else source, "recognizer": rec,
                 "replay": source == "replay"}
    dbg = str(out_root / ep / "model_debug")
    if system == "vlm":
        cfg["vlm"] = {"backend": "hf", "model": VLM_MODEL, "query_period_s": 1.5, "max_queries": None,
                      "ablation": "none"}
    elif system == "pid":
        c = {"debug_dir": dbg, "target_speed_kmh": 25.0, "log_every_n": 20, "save_debug_every_n": 25,
             "max_debug_frames": 4}
        cfg["classical"] = dict(c)
        cfg["pid"] = dict(c)
    elif system == "neat":
        cfg["neat"] = {"encoder_ckpt": str(NEAT / "neat" / "best_encoder.pth"),
                       "decoder_ckpt": str(NEAT / "neat" / "best_decoder.pth"), "src_root": str(NEAT / "src"),
                       "debug_dir": dbg, "device": "cuda", "precision": "fp32", "log_every_n": 20,
                       "save_debug_every_n": 25, "max_debug_frames": 4, "sensor_timeout_s": 0.75}
    return cfg, module


def child(a):
    import carla
    from marshal_bench.utils.logging_utils import EpisodeLogger, setup_root_logger
    import _shared_staging as staging
    setup_root_logger()
    out_root = Path(a.out).resolve()
    rec = _recognizer_cfg(a)
    cfg, module = build_config(a.system, a.scenario, a.condition, a.seed, out_root, a.source, rec)
    logger = EpisodeLogger(cfg["episode_id"], output_root=str(out_root))
    logger.save_metadata({"episode_id": cfg["episode_id"], "system": a.system, "scenario": a.scenario,
                          "condition": a.condition, "seed": a.seed, "directive_source": a.source,
                          "privileged_directive": a.condition != "A" and a.source == "privileged",
                          "runtime_manifest_sha256": os.environ.get("S3_MANIFEST_SHA256"),
                          "gesture_set": os.environ.get("MARSHAL_C2_GESTURE_SET"),
                          "config": {k: v for k, v in cfg.items() if not k.startswith("_")}})
    cfg["_episode_logger"] = logger
    client = carla.Client("127.0.0.1", 2000)
    client.set_timeout(60.0)
    mod = importlib.import_module(module)
    key = SCENARIOS[a.scenario][0]
    restore = staging.apply_runner_local_patches(key, mod, cfg)
    t0 = time.perf_counter()
    err, result = None, {}
    try:
        result = mod.run(client, cfg, logger)
    except Exception as exc:  # noqa: BLE001
        err = repr(exc)
        logger.log_event("episode_error", error=err, traceback=traceback.format_exc())
    finally:
        restore()
        logger.close()
    row = {"system": a.system, "scenario": a.scenario, "condition": a.condition, "seed": a.seed, "source": a.source,
           "episode_dir": logger.episode_dir, "exception": err, "runtime_s": round(time.perf_counter() - t0, 1),
           "terminated_reason": result.get("terminated_reason"),
           "compliance": result.get("compliance"), "strict_scoring": result.get("strict_scoring"),
           "marshal_metrics": result.get("marshal_metrics"),
           "privileged_ground_truth_provided": result.get("privileged_ground_truth_provided")}
    with open(os.path.join(logger.episode_dir, "c2_row.json"), "w", encoding="utf-8") as fh:
        json.dump(row, fh, default=str, indent=1)
    print("ROW", json.dumps({k: row[k] for k in ("system", "scenario", "condition", "seed", "exception",
                                                  "terminated_reason", "runtime_s")}), flush=True)


def _recognizer_cfg(a):
    """--recognizer: a JSON file path or an inline JSON object. Required for the observed source (no silent default)."""
    if not a.recognizer:
        if a.source in ("observed", "replay"):
            raise SystemExit("observed / replay source requires --recognizer (a config JSON; replay: {\"replay_root\": ...})")
        return {}
    p = Path(a.recognizer)
    if p.exists():
        import hashlib
        rec = json.loads(p.read_text(encoding="utf-8"))
        rec["_config_path"], rec["_config_sha256"] = str(p), hashlib.sha256(p.read_bytes()).hexdigest()
        return rec
    return json.loads(a.recognizer)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["pid"])
    ap.add_argument("--scenarios", nargs="+", default=["gs_stop"])
    ap.add_argument("--conditions", nargs="+", default=["A", "C", "D"])
    ap.add_argument("--seeds", nargs="+", type=int, default=[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--source", default="privileged", choices=["privileged", "observed", "replay"])
    ap.add_argument("--recognizer", default="")
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--system")
    ap.add_argument("--scenario")
    ap.add_argument("--condition")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--gesture-set", default="c2v1", choices=["c2v1", "legacy"],
                    help="officer gesture rendering: corrected (c2v1, default) or the original benchmark poses (legacy)")
    a = ap.parse_args()
    if a.child:
        return child(a)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for seed in a.seeds:
        for scen in a.scenarios:
            for system in a.systems:
                for cond in a.conditions:
                    if cond == "B" and system != "vlm":   # B: existing directive input interface = VLM prompt only
                        continue
                    ep = out / f"s3_{a.source}_{system}_{scen}_{cond}_s{seed}"
                    rowf = ep / "c2_row.json"
                    if rowf.exists() and not json.load(open(rowf, encoding="utf-8")).get("exception"):
                        continue
                    env = dict(os.environ)
                    for k in ("MARSHAL_OFFICER_TARGET_RELATION", "MARSHAL_C2_PADDLE"):
                        env.pop(k, None)
                    env.update(SCENARIOS[scen][3])
                    env["MARSHAL_SEED"] = str(seed)
                    env["MARSHAL_C2_GESTURE_SET"] = a.gesture_set
                    env.setdefault("CARLA_ROOT", str(MARSHAL / "CARLA_0.9.16"))
                    env["MARSHAL_VLM_SAVE_INPUTS"] = "1"
                    env["PYTHONPATH"] = str(ROOT) + os.pathsep + str(ROOT / "scripts")
                    cmd = [sys.executable, __file__, "--child", "--system", system, "--scenario", scen,
                           "--condition", cond, "--seed", str(seed), "--out", str(out), "--source", a.source]
                    if a.recognizer:
                        cmd += ["--recognizer", a.recognizer]
                    t0 = time.time()
                    subprocess.run([sys.executable, str(RESET)],
                                   capture_output=True, timeout=120)   # leftovers from a failed run block spawns
                    try:
                        p = subprocess.run(cmd, env=env, cwd=str(ROOT), timeout=a.timeout,
                                           capture_output=True, text=True, encoding="utf-8", errors="replace")
                        tail = [ln for ln in p.stdout.splitlines() if ln.startswith("ROW")]
                        print(tail[-1] if tail else f"NO ROW {ep.name} rc={p.returncode} {p.stderr[-400:]}",
                              f"wall={time.time() - t0:.0f}s", flush=True)
                        ep.mkdir(parents=True, exist_ok=True)
                        (ep / "child_stderr.txt").write_text(p.stderr[-200000:], encoding="utf-8")
                    except subprocess.TimeoutExpired:
                        print(f"TIMEOUT {ep.name}", flush=True)


if __name__ == "__main__":
    main()
