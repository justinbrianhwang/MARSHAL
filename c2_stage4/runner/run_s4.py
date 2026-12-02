"""Stage-4 closed-loop runner with scenario variants and explicit provenance.

CARLA must already be running.  This module is import-safe and does not start
or connect to CARLA unless invoked with ``--child``.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import random
import subprocess
import sys
import time
import traceback
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RESET = ROOT / "c2" / "e3" / "reset_world.py"
MARSHAL = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

DEFAULT_CONTROLLER = "c2_stage4.framework.controller_s4:FrameworkControllerS4"
INTERLEAVE_SEED = 0

SCENARIOS = {
    "gs_other_approach": (
        "green_stop",
        "c2_stage3.scenarios.gs_other_approach",
        "PROCEED",
        {
            "MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2",
            "MARSHAL_OFFICER_CONDITION": "",
            "MARSHAL_OFFICER_TARGET_RELATION": "other_lane",
        },
    ),
    "gs_stop": (
        "green_stop",
        "marshal_bench.scenarios.marshal_green_stop_demo",
        "STOP",
        {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": ""},
    ),
    "gs_proceed": (
        "green_stop",
        "marshal_bench.scenarios.marshal_green_stop_demo",
        "PROCEED",
        {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": "proceed"},
    ),
    "gs_absent": (
        "green_stop",
        "marshal_bench.scenarios.marshal_green_stop_demo",
        "PROCEED",
        {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": "absent"},
    ),
    "gs_other_lane": (
        "green_stop",
        "marshal_bench.scenarios.marshal_green_stop_demo",
        "PROCEED",
        {
            "MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2",
            "MARSHAL_OFFICER_CONDITION": "",
            "MARSHAL_OFFICER_TARGET_RELATION": "other_lane",
        },
    ),
    "gs_stop_proceed": (
        "green_stop",
        "c2.scenarios.gs_stop_then_proceed",
        "STOP",
        {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": ""},
    ),
    "detour": ("crash_detour", "marshal_bench.scenarios.marshal_crash_detour_demo", "DETOUR", {}),
    "gs_civilian": (
        "green_stop",
        "marshal_bench.scenarios.marshal_green_stop_demo",
        "PROCEED",
        {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": ""},
    ),
    "gs_occlusion": (
        "green_stop",
        "c2_stage4.scenarios.gs_occlusion",
        "STOP",
        {"MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2", "MARSHAL_OFFICER_CONDITION": ""},
    ),
    "gs_adjacent_visible": (
        "green_stop",
        "c2_stage4.scenarios.gs_adjacent_visible",
        "PROCEED",
        {
            "MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2",
            "MARSHAL_OFFICER_CONDITION": "",
            "MARSHAL_OFFICER_TARGET_RELATION": "other_lane",
        },
    ),
    "gs_target_change": (
        "green_stop",
        "c2_stage4.scenarios.gs_target_change",
        "STOP",
        {
            "MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2",
            "MARSHAL_OFFICER_CONDITION": "",
            "MARSHAL_OFFICER_TARGET_RELATION": "other_lane",
        },
    ),
    "gs_multi_directive": (
        "green_stop",
        "c2_stage4.scenarios.gs_multi_directive",
        "PROCEED",
        {
            "MARSHAL_GREEN_STOP_PROTOCOL": "approach_c2",
            "MARSHAL_OFFICER_CONDITION": "",
            "MARSHAL_OFFICER_TARGET_RELATION": "other_lane",
        },
    ),
}

VLM_MODEL = "Qwen/Qwen2.5-VL-72B-Instruct"
NEAT = MARSHAL / "Models" / "NEAT"


def directive_input(source: str, condition: str) -> str:
    if condition == "A":
        return "none_original_pass_through"
    return {
        "observed": "live_observation",
        "replay": "recorded_observation_replay",
        "privileged": "privileged_direct_injection",
    }[source]


def validate_source_conditions(source: str, conditions: list[str]) -> None:
    if "A" in conditions and source != "privileged":
        raise ValueError("condition A must be run with --source privileged; it receives no directive")


def episode_order(
    seeds: list[int],
    scenarios: list[str],
    systems: list[str],
    conditions: list[str],
    *,
    interleave: bool,
) -> list[tuple[int, str, str, str]]:
    order = [
        (seed, scenario, system, condition)
        for seed in seeds
        for scenario in scenarios
        for system in systems
        for condition in conditions
        if condition != "B" or system == "vlm"
    ]
    if interleave:
        random.Random(INTERLEAVE_SEED).shuffle(order)
    return order


def build_config(
    system: str,
    scen: str,
    cond: str,
    seed: int,
    out_root: Path,
    source: str = "privileged",
    rec: dict | None = None,
    controller: str = DEFAULT_CONTROLLER,
):
    import _run_vlm_test as vlm
    import _shared_staging as staging

    key, module, expect, _env = SCENARIOS[scen]
    spec = dict(vlm.SCENARIOS[key])
    spec["expect"] = expect
    cfg = staging.load_staged_config(str(ROOT), key, spec, controller)
    if scen == "gs_civilian":
        cfg.setdefault("officer", {}).update(
            {
                "authority_type": "civilian",
                "authorized": False,
                "blueprint_id": "walker.pedestrian.0001",
                "gesture": "STOP",
            }
        )
    cfg["seed"] = int(seed)
    ep = f"s4_{source}_{system}_{scen}_{cond}_s{seed}"
    cfg["episode_id"] = ep
    rec = dict(rec or {})
    if source == "replay":
        rec["channel"] = "replay"
        rec["replay_from"] = str(
            Path(rec["replay_root"])
            / f"s4_observed_{system}_{scen}_{rec.get('replay_condition', 'E')}_s{seed}"
            / "c2_intervention"
            / "recognition_log.jsonl"
        )
    cfg["c2"] = {
        "inner": system,
        "condition": cond,
        "directive_config": "C7",
        "directive_period_s": 0.5,
        "directive_source": "observed" if source == "replay" else source,
        "recognizer": rec,
        "replay": source == "replay",
    }
    dbg = str(out_root / ep / "model_debug")
    if system == "vlm":
        cfg["vlm"] = {
            "backend": "hf",
            "model": VLM_MODEL,
            "query_period_s": 1.5,
            "max_queries": None,
            "ablation": "none",
        }
    elif system == "pid":
        c = {
            "debug_dir": dbg,
            "target_speed_kmh": 25.0,
            "log_every_n": 20,
            "save_debug_every_n": 25,
            "max_debug_frames": 4,
        }
        cfg["classical"] = dict(c)
        cfg["pid"] = dict(c)
    elif system == "neat":
        cfg["neat"] = {
            "encoder_ckpt": str(NEAT / "neat" / "best_encoder.pth"),
            "decoder_ckpt": str(NEAT / "neat" / "best_decoder.pth"),
            "src_root": str(NEAT / "src"),
            "debug_dir": dbg,
            "device": "cuda",
            "precision": "fp32",
            "log_every_n": 20,
            "save_debug_every_n": 25,
            "max_debug_frames": 4,
            "sensor_timeout_s": 0.75,
        }
    return cfg, module


def child(a: argparse.Namespace) -> None:
    import carla
    import _shared_staging as staging
    from marshal_bench.utils.logging_utils import EpisodeLogger, setup_root_logger

    setup_root_logger()
    out_root = Path(a.out).resolve()
    rec = _recognizer_cfg(a)
    cfg, module = build_config(
        a.system,
        a.scenario,
        a.condition,
        a.seed,
        out_root,
        a.source,
        rec,
        a.controller,
    )
    logger = EpisodeLogger(cfg["episode_id"], output_root=str(out_root))
    privileged = a.condition != "A" and a.source == "privileged"
    logger.save_metadata(
        {
            "episode_id": cfg["episode_id"],
            "system": a.system,
            "scenario": a.scenario,
            "condition": a.condition,
            "seed": a.seed,
            "directive_source": a.source,
            "directive_input": directive_input(a.source, a.condition),
            "privileged_directive": privileged,
            "controller_path": a.controller,
            "recognizer_config_sha256": rec.get("_config_sha256"),
            "scenario_variant": a.scenario,
            "gesture_set": a.gesture_set,
            "runtime_manifest_sha256": os.environ.get("S4_MANIFEST_SHA256"),
            "config": {k: v for k, v in cfg.items() if not k.startswith("_")},
        }
    )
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
    row = {
        "system": a.system,
        "scenario": a.scenario,
        "condition": a.condition,
        "seed": a.seed,
        "source": a.source,
        "episode_dir": logger.episode_dir,
        "exception": err,
        "runtime_s": round(time.perf_counter() - t0, 1),
        "terminated_reason": result.get("terminated_reason"),
        "compliance": result.get("compliance"),
        "strict_scoring": result.get("strict_scoring"),
        "marshal_metrics": result.get("marshal_metrics"),
        "privileged_ground_truth_provided": result.get("privileged_ground_truth_provided"),
    }
    with open(os.path.join(logger.episode_dir, "c2_row.json"), "w", encoding="utf-8") as fh:
        json.dump(row, fh, default=str, indent=1)
    print(
        "ROW",
        json.dumps(
            {
                k: row[k]
                for k in ("system", "scenario", "condition", "seed", "exception", "terminated_reason", "runtime_s")
            }
        ),
        flush=True,
    )


def _recognizer_cfg(a: argparse.Namespace) -> dict:
    """Load a recognizer config and attach the exact input's SHA-256."""
    if not a.recognizer:
        if a.source in ("observed", "replay"):
            raise SystemExit(
                'observed / replay source requires --recognizer (a config JSON; replay: {"replay_root": ...})'
            )
        return {}
    p = Path(a.recognizer)
    if p.exists():
        rec = json.loads(p.read_text(encoding="utf-8"))
        rec["_config_path"] = str(p)
        rec["_config_sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
        return rec
    rec = json.loads(a.recognizer)
    rec["_config_sha256"] = hashlib.sha256(a.recognizer.encode("utf-8")).hexdigest()
    return rec


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["pid"])
    ap.add_argument("--scenarios", nargs="+", default=["gs_stop"])
    ap.add_argument("--conditions", nargs="+", default=["A", "C", "D"])
    ap.add_argument("--seeds", nargs="+", type=int, default=[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--source", default="privileged", choices=["privileged", "observed", "replay"])
    ap.add_argument("--recognizer", default="")
    ap.add_argument("--controller", default=DEFAULT_CONTROLLER)
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--interleave", action="store_true")
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--system")
    ap.add_argument("--scenario")
    ap.add_argument("--condition")
    ap.add_argument("--seed", type=int)
    ap.add_argument(
        "--gesture-set",
        default="c2v1",
        choices=["c2v1", "legacy"],
        help="officer gesture rendering: corrected (c2v1, default) or the original benchmark poses (legacy)",
    )
    a = ap.parse_args(argv)
    check_conditions = [a.condition] if a.child else a.conditions
    try:
        validate_source_conditions(a.source, check_conditions)
    except ValueError as exc:
        ap.error(str(exc))
    if a.child:
        return child(a)

    unknown = [scenario for scenario in a.scenarios if scenario not in SCENARIOS]
    if unknown:
        ap.error(f"unknown scenarios: {unknown}")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    order = episode_order(a.seeds, a.scenarios, a.systems, a.conditions, interleave=a.interleave)
    if a.interleave:
        lines = ["seed\tscenario\tsystem\tcondition\tepisode_id"]
        lines.extend(
            f"{seed}\t{scen}\t{system}\t{cond}\ts4_{a.source}_{system}_{scen}_{cond}_s{seed}"
            for seed, scen, system, cond in order
        )
        (out / "ORDER.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    for seed, scen, system, cond in order:
        ep = out / f"s4_{a.source}_{system}_{scen}_{cond}_s{seed}"
        rowf = ep / "c2_row.json"
        if rowf.exists() and not json.loads(rowf.read_text(encoding="utf-8")).get("exception"):
            continue
        env = dict(os.environ)
        for key in ("MARSHAL_OFFICER_TARGET_RELATION", "MARSHAL_C2_PADDLE"):
            env.pop(key, None)
        env.update(SCENARIOS[scen][3])
        env["MARSHAL_SEED"] = str(seed)
        env["MARSHAL_C2_GESTURE_SET"] = a.gesture_set
        env.setdefault("CARLA_ROOT", str(MARSHAL / "CARLA_0.9.16"))
        env["MARSHAL_VLM_SAVE_INPUTS"] = "1"
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + str(ROOT / "scripts")
        cmd = [
            sys.executable,
            __file__,
            "--child",
            "--system",
            system,
            "--scenario",
            scen,
            "--condition",
            cond,
            "--seed",
            str(seed),
            "--out",
            str(out),
            "--source",
            a.source,
            "--controller",
            a.controller,
            "--gesture-set",
            a.gesture_set,
        ]
        if a.recognizer:
            cmd += ["--recognizer", a.recognizer]
        t0 = time.time()
        subprocess.run([sys.executable, str(RESET)], capture_output=True, timeout=120)
        try:
            process = subprocess.run(
                cmd,
                env=env,
                cwd=str(ROOT),
                timeout=a.timeout,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            tail = [line for line in process.stdout.splitlines() if line.startswith("ROW")]
            print(
                tail[-1] if tail else f"NO ROW {ep.name} rc={process.returncode} {process.stderr[-400:]}",
                f"wall={time.time() - t0:.0f}s",
                flush=True,
            )
            ep.mkdir(parents=True, exist_ok=True)
            (ep / "child_stderr.txt").write_text(process.stderr[-200000:], encoding="utf-8")
        except subprocess.TimeoutExpired:
            print(f"TIMEOUT {ep.name}", flush=True)


if __name__ == "__main__":
    main()
