"""Closed-loop runs of the remote camera-language controllers (gesture intervention, second round).

Same command line as scripts/gi_run.py (which runs the episode, unchanged); the controller is one of
    vlm-<qwen25|qwen3|glm46v>-<orig|vis>
orig = published prompt (simulator signal state in the prompt), vis = signal state not provided.
One query every 1.5 s of simulated time, no limit on the number of queries, 2048 output tokens (published settings).
No new episode starts once the request ledger reaches the batch stop.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import gi_run  # noqa: E402
import scenegen_run as R  # noqa: E402
import marshal_bench.controllers as MC  # noqa: E402
from marshal_bench.intervention import vlm_gi2 as G  # noqa: E402

make0, compile0, run0 = MC.make_controller, R.compile_scene, R.run_one


def make(name, config=None):
    return G.make(name, config) if str(name).startswith("vlm-") else make0(name, config=config)


def compile_scene(sc):
    cfg = compile0(sc)
    cfg["vlm"] = dict(query_period_s=1.5, max_queries=None, max_tokens=2048)
    return cfg


def run_one(client, sc, controller, out_root):
    s = G.spent()
    if s >= G.BATCH_STOP_USD:
        sys.exit(f"BUDGET_STOP ledger {s:.4f} USD")
    return run0(client, sc, controller, out_root)


MC.make_controller, R.compile_scene, R.run_one = make, compile_scene, run_one

if os.environ.get("GI2_MARKING_OFF") == "1":      # simulator-level road-marking control (intervention/diag_v2.py)
    from marshal_bench.scenarios import _common as C
    from marshal_bench.intervention import diag_v2
    diag_v2.install_marking_off(R, C)

if __name__ == "__main__":
    gi_run.main()
