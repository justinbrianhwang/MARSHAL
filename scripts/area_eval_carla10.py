"""Region-based evaluation (frozen area-0.7 evaluator) of CARLA 1.0 runs.

    python scripts/area_eval_carla10.py <runs root> <output dir>

The frozen evaluator file is loaded unchanged (sha256 checked) and only its input/output paths are redirected:
episodes are discovered under <runs root>/<system>/s<seed>/*_<scenario> (InterFuser included), every episode is
expected to carry its own scene_trace.jsonl, the director pose of hosted-model episodes comes from
<runs root>/oracle/s0, and no 0.9.16 re-staged crash record or reference trace is used.
Run in the conda env that holds the evaluator's dependencies (carla, shapely).
"""
import hashlib
import importlib.util
import os
import sys

FROZEN = os.environ.get("MARSHAL_AREA_EVAL", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "MARSHAL_area_all", "reports", "area_all_v07", "eval",
    "area_eval.py"))
FROZEN_SHA256 = "e4ac93083a1167ad1d56c07c6854f4a85926fb4090584bcb5b9a3c6f7e65b694"


def main() -> None:
    runs, out = (os.path.abspath(p) for p in sys.argv[1:3])
    if hashlib.sha256(open(FROZEN, "rb").read()).hexdigest() != FROZEN_SHA256:
        raise SystemExit(f"{FROZEN} is not the frozen area-0.7 evaluator")
    spec = importlib.util.spec_from_file_location("area_eval", FROZEN)
    ae = sys.modules["area_eval"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ae)
    missing = os.path.join(out, "_none")
    ae.V2 = ae.IF_FINAL = runs          # protocol-v2 layout; InterFuser read from the same root
    ae.C1 = ae.TRACE_ROOT = missing     # no 0.9.16 approach runs or reference traces
    ae.HERE = out                       # areas/, episode_results.csv; no crash_restaged_actors.json here
    os.makedirs(out, exist_ok=True)
    ae.main()


if __name__ == "__main__":
    main()
