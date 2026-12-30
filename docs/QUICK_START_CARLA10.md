# Quick start on CARLA 1.0

Generate one traffic-directive scene, run it with a reference controller, look at it, change it, run it again and
grade it. No paid service and no model weights are needed.

Every command below was run on 2026-12-30 from a clean copy that contained only the repository files
(Windows 11, Python 3.12, CARLA 1.0 with the AdditionalMaps pack). Paths in angle brackets are yours to choose.

## 1. Requirements

| Item | Version used | Note |
|---|---|---|
| CARLA | 1.0, with AdditionalMaps | Town03 is in the AdditionalMaps pack (`Town03_Opt`) |
| Python | 3.12 | The CARLA 1.0 client wheel exists for 3.10 to 3.15 |
| GPU | any that runs CARLA 1.0 off-screen | |

```
pip install -r requirements.txt
pip install <CARLA_ROOT>/PythonAPI/carla/dist/carla-1.0-cp312-cp312-win_amd64.whl
```

The second line installs the simulator client. In the verification run the same wheel was unpacked into a separate
directory and put on `PYTHONPATH`, because the environment also holds a CARLA 0.9.16 client; installing the wheel
directly was not exercised.

Environment (see `.env.example`):

```
CARLA_ROOT=<directory with CarlaUnreal.exe and PythonAPI/>
PYTHONPATH=.            (the repository root; add the client directory if you unpacked the wheel)
PYTHONUTF8=1
```

The oracle controllers import the `agents` package from `<CARLA_ROOT>/PythonAPI/carla`; it is found through
`CARLA_ROOT`.

## 2. Offline: generate and check scenes

```
python scripts/scenegen.py list-templates
python scripts/scenegen.py generate --seed 0 --layout-expansion --v2 --layouts marshal_bench/scenegen/layouts_town03_v2.json --out <gen> --force
```

The second command takes about 11 s and writes `<gen>/seed_0_layoutx/manifest.jsonl` (12,150 candidate scenes, one
JSON object per line, 67 MB), `accepted.csv`, `rejected.csv` and `summary.json`. A row with `"status": "VALID"` can
be run. The file is reproducible byte for byte:

| Seed | SHA-256 of `manifest.jsonl` (first 16 hex digits) |
|---|---|
| 0 | `1e9ef8299cbf426d` |
| 1 | `1c3a0267cd202342` |
| 2 | `cac7aa70451ded5f` |

The gesture-intervention scenes and seven tests read these three manifests from a fixed place. Create them once:

```
python scripts/scenegen.py generate --seed 0 --layout-expansion --v2 --layouts marshal_bench/scenegen/layouts_town03_v2.json --out reports/scenario_generation_v2/data/gen/expanded --force
(repeat with --seed 1 and --seed 2)
python -m pytest -q
```

Result of the test run in the clean copy: 780 passed, 15 skipped, 0 failed, in 13 s. The skipped tests need a
recorded episode (11) or a CARLA 0.9.16 map file (4).

The first-generation generator is still available (`python scripts/scenegen.py generate --seed 0 --out <gen>`,
2,025 rows, then `python scripts/scenegen.py validate --manifest <gen>/seed_0/manifest.jsonl` reports
"2025 rows regenerated, 0 hash mismatches").

## 3. Start the simulator

```
python scripts/carla_ctl.py start 2000
```

Windows only: starts `CarlaUnreal.exe` off-screen on ports 2000/2001, waits 45 s, loads `Town03_Opt`, prints
`ready 2000 Carla/Maps/Town03_Opt`. On Linux start `CarlaUnreal.sh -carla-rpc-port=2000 -carla-streaming-port=2001
-RenderOffScreen` yourself, then run the same command with `CARLA_CTL_NO_SPAWN=1` to load the map (the Linux path
was not exercised).

## 4. Run one scene with a reference controller

```
python scripts/scenegen_run.py --manifest <gen>/seed_0_layoutx/manifest.jsonl --ids sg0-615abd7ade --controller oracle_exp --port 2000 --out-root <runs> --no-frames
```

`sg0-615abd7ade` is a police officer who stops the car, holds it and waves it on (expected phases STOP, HOLD,
RESUME) while a truck briefly hides the officer. The run prints `oracle_exp sg0-615abd7ade timeout 21.11 s`
(`timeout` means the 45 s episode ran to its end; about 21 s of wall time) and writes
`<runs>/oracle_exp/gen_sg0-615abd7ade/`:

| File | Content |
|---|---|
| `scene_trace.jsonl` | every tick: pose, speed and bounding box of every actor, the director's gesture, the signal state |
| `events.json` | scene set-up, which event fired when and why (condition or time fallback) |
| `strict_telemetry.json` / `.csv` | the ego record used for grading |
| `result.json`, `metrics.csv`, `strict_scoring.json` | the runner's own summary |

Controllers available without weights: `oracle`, `oracle_exp`, `oracle_diag`, `baseline`, `scripted_always_stop`,
`scripted_always_proceed`, `scripted_obey_any_gesture`, `scripted_normal_stop`, `scripted_constant_go`.

## 5. Render it

Leave out `--no-frames`:

```
python scripts/scenegen_run.py --manifest <gen>/seed_0_layoutx/manifest.jsonl --ids sg0-615abd7ade --controller oracle_exp --port 2000 --out-root <runs_frames>
```

This wrote 906 chase-camera frames (`frames/`) and 905 driver-camera frames (`frames_ego/`, 1280x720) and took
175 s.

## 6. Look at the other road users

`scene_trace.jsonl` holds one JSON object per tick with `actors` (role, type, x, y, z, yaw, bounding box, speed) and
`directors` (gesture, authority, addressee). `scripts/icml_agent_audit.py` scans traces for jumps, overlaps and
displaced actors.

## 7. Change an event and run again

```
python scripts/example_edit_scene.py <gen>/seed_0_layoutx/manifest.jsonl sg0-615abd7ade <edited.jsonl>
python scripts/scenegen_run.py --manifest <edited.jsonl> --ids sg0-615abd7ade-edit --controller oracle_exp --port 2000 --out-root <runs_edit> --no-frames
```

The example doubles the time the car must have stood still before the officer waves it on (5.68 s to 11.36 s). In
the verification run the PROCEED signal moved from 15.40 s to 21.15 s.

## 8. Grade

The area evaluator needs the Town03 OpenDRIVE file at a fixed relative path. Without a CARLA 0.9.16 install:

```
python scripts/setup_grading_map.py <marshal_root>
```

copies `Town03_Opt.xodr` from the CARLA 1.0 AdditionalMaps pack (the same bytes as the 0.9.16 `Town03.xodr`,
SHA-256 `abf177bcd9b66cfe...`). Then:

```
MARSHAL_ROOT=<marshal_root> python scripts/scenegen_eval.py <runs> <runs>/eval.csv
```

prints `oracle_exp gen_sg0-615abd7ade G3 EVALUATED` and writes one row per episode with the phase-wise grade
(`ext_final_grade`, evaluator marshal-phase-2.2), the area-based grade (area-0.7.3) and the measurements behind them.
The edited scene of step 7 was also graded G3.

## 9. Stop the simulator

```
python scripts/carla_ctl.py stop 2000
```

## Known limits

- Evaluators, oracles and run locks are pinned by the SHA-256 of the file bytes. `.gitattributes` fixes the line
  ending of each pinned file, so the pins hold on any platform and with any `core.autocrlf`; check with
  `python scripts/verify_pins.py` (expected: 55 match, 1 documented difference, 6 absent generated manifests).
- `scripts/area_eval_carla10_v073.py` (re-grading of the fixed-scenario suite) pins the evaluator
  `scripts/area_eval_v073_b7fee7a5.py`, not `scripts/area_eval_v073.py` (sha256 `d90efa2c…`, the version generated
  scenes are graded with; it reads the director pose from each episode's own logs instead of a reference run). Point
  the wrapper at it with `MARSHAL_AREA_EVAL_V073=scripts/area_eval_v073_b7fee7a5.py`. The file hash was checked in
  this branch; the re-grading run itself was not repeated here. Generated scenes are graded through
  `scripts/scenegen_eval.py`, which is what this guide uses.
- `scripts/area_eval_carla10.py` and `scripts/evaluator_selftest.py` need the area-0.7 evaluator from the
  `c2/reproduction-handoff-20261203` branch.
- Learned driving models (InterFuser, AIM and others) need their own checkouts, weights and Python environments;
  hosted vision-language models need a key. Neither is part of this guide.
- All generated scenes are in Town03.
