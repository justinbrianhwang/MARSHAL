# MARSHAL Contribution 2, Stage 4: long-range recognition and closed-loop performance

The results are in `report/C2_STAGE4_REPORT.md`, and every table is in `report/C2_STAGE4_RESULTS.xlsx` (one sheet per CSV, with the source path in the first row).

Stage 1–3 artefacts are read-only:
- `freeze/STAGE3_FREEZE_SUMMARY.txt`: 3,009/3,009 manifest files match.
- The MARSHAL evaluator and the manuscript are unchanged.
- H2 is reserved and was not used.

## Layout

| folder | content |
|---|---|
| `framework/` | **Stage-4 framework.** `recognition_channel_v7.py` (long-range channel), `tracker_v4.py`, `manager_s4.py` (F3 precaution release, F5 candidate handover with a frozen shadow), `caution_v2.py` (feasibility policy), `controller_s4.py` |
| `configs/` | Recogniser configurations. Frozen for replication: `RECOGNISER_V7_DEV_P4_FEASIBILITY.json` (D4), `_P4_STAGE3.json` (C4), `_P4_NONE.json` (N4) |
| `runner/run_s4.py` | Episode runner: one child process per episode, `c2_row.json` on completion |
| `scenarios/` | Development scenarios: adjacent-lane visible, occlusion, target change, multi-directive |
| `recog/` | Gesture-net development set, training log, frozen model, thresholds, development recognition comparison by band |
| `fusion/` | Near-range pose / net / hosted-call agreement |
| `assoc/` | Target-association dataset and results |
| `feasibility/` | Stopping feasibility (Stage 3) and STANDOFF sensitivity |
| `persistence/` | Persistence evaluation on recorded streams |
| `latency/` | Reaction-time chain and time-base checks |
| `pilots/` | Development pilots 1–4: run scripts, summaries, findings |
| `replication/` | Frozen replication: analysis plan, freeze hashes, run script, analyses |
| `e4/` | Raw episode folders. Aborted batches are under `_aborted_*`; infrastructure failures under `_failed_*`; neither is analysed |
| `erratum/`, `provenance/` | Stage-3 reporting erratum and input-provenance audit |
| `report/` | Report, workbook, figures with `FIGURE_AUDIT.md`, videos, architecture diagram |
| `verify/` | Independent recomputation of the report numbers |
| `tests/` | Executable tests |

## Reproduce

All commands run from the worktree root (`MARSHAL_c2_exp_wt`).
- `P` is the runner environment: the Python of the runner environment (`PY` in `c2_stage4/handoff/env.local.sh`).
- The pose sidecar uses the `naruto` environment, set in the configs.

1. **Tests:**
   ```
   $P -m unittest discover -s c2_stage4/tests
   ```
2. **Simulator:** CARLA 0.9.16 (`CarlaUE4.exe -carla-rpc-port=2000 -quality-level=Epic`), synchronous mode set by the runner.
3. **Replication** (144 live episodes plus 27 Section-9 replays):
   ```
   sh c2_stage4/replication/run_rep.sh
   sh c2_stage4/replication/rerun_rep_failed.sh
   ```
   The second command reruns infrastructure failures with identical arguments.
4. **Analyses:**
   ```
   sh c2_stage4/replication/run_all_analyses.sh
   ```
   This runs the paired statistics, frozen evaluators, recognition bands (both truth definitions), latency chain, Section 9, association, the Section 12 table and the figures.
5. **Other analyses:**
   ```
   $P c2_stage4/feasibility/standoff_sensitivity.py
   $P c2_stage4/persistence/stream_eval.py '<episode glob>' --output-dir c2_stage4/persistence/stage4
   $P c2_stage4/report/build_architecture_s4.py
   ```
   - Videos: `$P c2_stage4/report/make_s4_videos.py --runs <run dir> --out c2_stage4/report/videos --episodes <names>`.
   - Workbook: run `c2_stage4/report/build_workbook_s4.py` with any Python that has `openpyxl`.

## Inputs and non-inputs

**Operational inputs:** dash-camera frames, ego speed, the road map (junction entry as the observed stopping boundary), and hosted-call replies.

**Never inputs:** simulator boxes, actor positions, intended directives, target relations and painted-line distances. Scenario truth is read only by the analysis scripts, from `scene_trace.jsonl` and the scoring telemetry.

**Upscaling:** the central-image 2× view is used only for person detection. Gesture classification uses native-resolution crops.
