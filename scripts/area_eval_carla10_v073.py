"""Region-based evaluation (area-0.7.3: area-0.7 with the corrected corridor generator) of CARLA 1.0 runs.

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

FROZEN = os.environ.get("MARSHAL_AREA_EVAL_V073", os.path.join(os.path.dirname(os.path.abspath(__file__)), "area_eval_v073.py"))
FROZEN_SHA256 = "b7fee7a5e7b133fc7a53e3ccffe085183cefb522ae2a40d075592c97c8328970"


def main() -> None:
    runs, out = (os.path.abspath(p) for p in sys.argv[1:3])
    if hashlib.sha256(open(FROZEN, "rb").read()).hexdigest() != FROZEN_SHA256:
        raise SystemExit(f"{FROZEN} is not the pinned area-0.7.3 evaluator")
    # same OpenDRIVE file as area-0.7 (MARSHAL/CARLA_0.9.16, byte-identical to the CARLA 1.0 Town03 map)
    os.environ.setdefault("MARSHAL_ROOT", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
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
