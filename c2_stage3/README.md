# MARSHAL Contribution 2, Stage 3

Observed directive following in closed loop: recognition from the dash camera, target association, persistent
directive state, and Reactive Control / Plan Patching / selection on PID, NEAT, Qwen2.5-VL, TransFuser, TCP and
InterFuser in CARLA 0.9.16 (Town03 GREEN STOP station).

Start with `report/C2_STAGE3_REPORT.md`. All tables: `report/C2_STAGE3_RESULTS.xlsx`.

## Deliverables

| # | Deliverable | Location |
|---|---|---|
| 1 | Executable recognition and intervention framework | `framework/` (channel v6, manager v3, tracker v3, CAUTION adapter, stage-3 controller, replay channel), `runner/run_s3.py`, `scenarios/gs_other_approach.py`, frozen configuration `configs/RECOGNISER_V6_FROZEN.json` |
| 2 | Target-association comparison | `forensics/` (15 Stage-2 false acceptances), `results/RECOGNITION_MAIN.csv`, report Sections 3 and 6 |
| 3 | Persistence and release | report Section 4, `tracking_eval/`, `framework/test_manager_v3.py`, `tests/` |
| 4 | Latency profiling and optimisation | `latency/`, `recog_dev/` (call-variant benches), report Section 5 |
| 5 | Positive and negative E4 development experiments | `e4/dev1`-`e4/dev8` (each with `NOTE.txt`), `e4/smoke*`, `e4/main_superseded_freeze1/` |
| 6 | Paired intervention comparisons | `results/PAIRED_VS_A.csv`, `results/SIGN_TESTS.csv`, `results/REPLAY_COMPARISON.csv` |
| 7 | Model-level intervention results | `results/CELL_SUMMARY.csv`, `results/SECONDARY_PAIRS.csv` (expansion systems, rendering) |
| 8 | Comparative workbook | `report/C2_STAGE3_RESULTS.xlsx` |
| 9 | Videos and trajectory figures | `report/videos/`, `report/figures/`, `report/FIGURE_AUDIT.md` |
| 10 | Architecture diagram from the implementation | `report/figures/arch_stage3.png` |
| 11 | Experimental report | `report/C2_STAGE3_REPORT.md` |

## Experiment control

- Plan and freeze: `S3_EXPERIMENT_PLAN.md` (+ `.sha256`), addenda `S3_EXPERIMENT_PLAN_ADDENDUM_A.md` (condition-A launch
  path) and `S3_EXPERIMENT_PLAN_ADDENDUM_B.md` (InterFuser dependency), each with a SHA-256 file.
- Runtime manifest: `e4/S3_RUNTIME_MANIFEST.csv` (71 files); every main launch checked it and recorded its hash in
  each episode's `metadata.json`.
- Main runs: `e4/main/<block>/<episode>/` with raw logs (`c2_intervention/recognition_log.jsonl`,
  `intervention_log.jsonl`, `strict_telemetry.*`, `strict_scoring.json`, `scene_trace.jsonl`, `events.json`,
  `metadata.json`). Camera frames are not included in the shared package (size).
- Invalid launches kept with reasons: `e4/main_invalid/`, `e4/main/M1/_invalid/`.
- Episode-id prefix `s3_privileged_..._A_...` marks condition A launched through the stage-1 pass-through path: no
  directive and no ground truth reach the controller (addendum A).
- Stage 1 / Stage 2 freeze: `freeze/FROZEN_STAGE2_SHA256.csv`.

## Reproduce

From `MARSHAL_c2_exp_wt` with Git Bash, CARLA 0.9.16 on port 2000:

```
bash c2_stage3/e4/run_main.sh M1          # blocks M1 M2 M3 M4 M5 M6 R
python c2_stage3/analysis/build_results.py
python c2_stage3/analysis/recognition_s3.py --runs c2_stage3/e4/main/M1 ... --out c2_stage3/results/RECOGNITION_MAIN.csv
python c2_stage3/latency/latency_profile.py --s3 c2_stage3/e4/main/M1 ...
python c2_stage3/report/build_figures.py
python c2_stage3/report/build_workbook.py
```

Tests: `framework/test_manager_v3.py`, `framework/test_tracker_v3.py`, `analysis/test_metrics_s3.py`,
`tests/test_rev16_8.py` (results in `tests/TEST_RESULTS.csv`).

## Not changed

The evaluator (`marshal_bench/criteria/`), the manuscript, and all Stage-1/2 results. H2 was not used.
