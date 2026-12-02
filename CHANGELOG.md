# Changelog: authority-directive experiments (branch `c2/reproduction-handoff-20261203`)

This branch starts from commit `6a4c168` of `main`, the commit the experiment workspace was copied from (2026-11-27). The changes since then are listed below. Experimental numbers are reported in the documents named here and are not changed by this branch.

## Benchmark changes used by the experiments (`marshal_bench/`, `scripts/`, `tests/`)
- **Fifteen benchmark files were modified for the authority-directive runs.** Among them:
  - the officer gesture set (`actors/gesture_engine.py`, `actors/traffic_officer.py`);
  - the GREEN STOP approach protocol (`scenarios/green_stop_protocol.py`, `configs/green_stop_protocols.yaml`);
  - the scenario harness (`scenarios/_common.py`);
  - the staging helper (`scripts/_shared_staging.py`) and two tests.
- **Three files were added:**
  - `scenarios/scene_trace.py`, the officer bone trace used by the evaluators;
  - `scripts/area_all/build_manifest.py`;
  - `tests/test_scene_trace_arm_bones.py`.
- **The exact files are those of the experiment workspace.** They are not merged with later changes on `main`, which edited `_common.py` and `scene_trace.py` independently.

## Authority-directive module (`c2/`, `c2_stage2/`, `c2_stage3/`, `c2_stage4/`)
- **Stages 1–3:**
  - privileged and observed directive sources;
  - recognition channels v5–v6 with frozen recognisers;
  - the directive-state manager (`manager_v3`);
  - Reactive Control, Plan Patching and the selector;
  - Stage-3 analysis (`c2_stage3/analysis/metrics_s3.py`: strict v2, region grade, reference class).
- **Stage 4 (frozen, `c2_stage4/replication/FREEZE_SHA256.txt`):**
  - recognition channel v7 (long-range temporal gesture net);
  - manager rules F3 and F5;
  - precaution policies `stage3`, `none` and `feasibility`;
  - runner `c2_stage4/runner/run_s4.py`;
  - replication analysis.

## Reproduction and validation tools (`c2_stage4/handoff/`)
- **`smoke_eval.py`:** rewritten episode validator. It checks run, log, identity, requirement and design, and binds every tick to its episode. 46 regression cases in `tests/test_smoke_eval.py`.
- **`run_checked.py`:** wraps the frozen runner. It fails on crashes, timeouts and missing rows, and refuses to mix results (9 cases in `tests/test_run_checked.py`).
- **Setup and restore scripts:** `restore_compat_module.py`, `fetch_neat.py`, `setup_sibling_layout.py`, `prepare_configs.py`, `verify_manifest.py` (fails on unlisted files).
- **Driver scripts:** `smoke.sh`, `reanalyse.sh` and the replication drivers now quote paths and propagate failures.
- **Environment:** `env/*_requirements.txt`, installed into new environments on the authors' machine.

## Later work, not used by any reported Stage-4 result (`c2_stage4/postaudit/`)
- `framework/controller_pa.py`, with four switches:
  - shadow-only arm;
  - recognition colour-order fix;
  - precaution floor;
  - decision-rule replay.
- `framework/replay_rule_channel.py`; `p2/decision_replay.py` and `decision_eval.py` (identical-input comparison of decision rules); `p1/*` analysis scripts; `tests/test_controller_pa.py`.

## Corrections to earlier reports (`c2_stage4/erratum/STAGE4_ERRATUM_20261202.md`)
- **E1:** arm N4 is not a no-intervention arm.
- **E2:** every reported run's recognition input had red and blue swapped.
- **E3:** live arms ran Reactive Control; the selector ran only in replays.
- **E5:** C4 − N4 is not an identical-input effect.

## Not in Git (distributed with the hand-off package)
Recorded episode logs, replication result tables, the two trained recognition models, the region / reference evaluators' evaluation data, camera frames and videos.
