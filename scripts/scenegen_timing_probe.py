"""Where the episode wall time goes: one generated scene run under three recording conditions (same CARLA session).

    python scripts/scenegen_timing_probe.py <manifest.jsonl> <scenario_id> <controller> <out_root>

  full       both cameras attached, every frame written as PNG (the benchmark setting)
  no_write   both cameras attached and rendered, nothing written to disk
  no_camera  no camera sensors (the scene's gesture render check then reports itself unavailable; timing only)
Writes <out_root>/timing_probe.json with wall seconds per condition. Episodes go to <out_root>/<condition>/.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import scenegen_run as R  # noqa: E402
from marshal_bench.scenarios import _common as C  # noqa: E402


def main():
    man, sid, ctl, out = sys.argv[1:5]
    sc = next(json.loads(l) for l in open(man, encoding="utf-8") if json.loads(l)["scenario_id"] == sid)
    carla = R.import_carla()
    client = carla.Client("localhost", 2000); client.set_timeout(120.0)
    orig = dict(chase=C.attach_chase_camera, ego=C.attach_ego_camera)
    res = {}
    for cond in ("full", "no_write", "no_camera"):
        if cond == "no_write":
            def _wrap(fn):
                def f(world, ego, frames_dir, *a, **k):
                    cam = fn(world, ego, frames_dir, *a, **k)
                    if cam is not None:
                        cam.stop(); cam.listen(lambda img: None)
                    return cam
                return f
            C.attach_chase_camera, C.attach_ego_camera = _wrap(orig["chase"]), _wrap(orig["ego"])
        elif cond == "no_camera":
            C.attach_chase_camera = lambda *a, **k: None
            C.attach_ego_camera = lambda *a, **k: None
        t0 = time.perf_counter()
        row = R.run_one(client, sc, ctl, Path(out) / cond)
        res[cond] = dict(wall_s=round(time.perf_counter() - t0, 2), runtime_s=row.get("runtime_s"),
                         terminated=row.get("terminated_reason"), exception=row.get("exception"))
        C.attach_chase_camera, C.attach_ego_camera = orig["chase"], orig["ego"]
        print(cond, res[cond], flush=True)
    json.dump(res, open(Path(out) / "timing_probe.json", "w"), indent=1)


if __name__ == "__main__":
    main()
