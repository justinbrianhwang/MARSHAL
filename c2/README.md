# MARSHAL Contribution 2 — implementation and experiment package (development stage)

Start with `report/C2_EXPERIMENT_REPORT.md` (results and recommendation) and `report/C2_EXPERIMENT_RESULTS.xlsx`
(every result table, copied verbatim from the CSVs).

| Deliverable | Location |
|---|---|
| 1. Reactive Control adapter (executable) | `adapters/reactive.py` (+ shared `StopProfile`), wrapper `adapters/controller.py` |
| 2. Plan Patching adapter (executable) | `adapters/plan_patch.py` (PID, NEAT, VLM hooks) |
| Controlled directive source + state manager | `adapters/directive.py` (C7 via `e2_round2/manager_v2.py`) |
| 3. Corrected gesture rendering | `../marshal_bench/actors/gesture_engine.py` (pose set `c2v1`), `../marshal_bench/actors/traffic_officer.py` (paddle, ground snap); evidence `rendering/` (README, before/after images, approach videos, legibility probes, blinded human-rating kit) |
| 4. DEV-2 and ID-PILOT datasets and manifests | `e1_dev2/capture_v1/` (manifests, per-episode scoring files, validity, hashes; sampled recognition frames), `e1_dev2/CAPTURE_VALIDITY.csv`; capture code `e1_dev2/capture.py`, `scripted_controller.py` |
| 5. E1 development results | `e1_dev2/recognition/` (raw replies `*.jsonl`, `*_observations.csv`, `*_METRICS.csv`, `*_BY_HEIGHT.csv`), tracking `e1_dev2/tracking_eval/` |
| 6. E2 round-two results | `e2_round2/ROUND2_DEV_RESULTS.md` (H1 model), `e2_round2/ROUND2_DEV2_RESULTS.md` (DEV-2 refit, C7), `results*/` |
| 7. E3 closed-loop pilot results | `e3/results/` (`E3_EPISODES.csv`, `E3_CELL_SUMMARY.csv`, `E3_PAIRED.csv`, `E3_MECHANISM.csv`); per-episode logs `e3/runs/<episode>/` |
| 8. Model input/output and intervention logs | `e3/runs/<episode>/c2_intervention/intervention_log.jsonl` (every tick: directive state, model control, reference, modified control, original vs patched plan); `model_debug/` and `vlm_debug/` traces; `vlm_inputs/` transmitted images |
| 9. Comparative workbook | `report/C2_EXPERIMENT_RESULTS.xlsx` |
| 10. Videos and trajectory figures | `e3/results/videos/*.mp4` (chase + dash with overlay), `e3/results/figures/trace_*.png` |
| 11. Architecture diagrams | `report/figures/arch_pipeline.png`, `arch_model_hooks.png` (`report/build_diagrams.py`) |
| 12. Report and recommendation | `report/C2_EXPERIMENT_REPORT.md` |
| Reviews | `_review/REVIEW_R1.md` (code review, all findings fixed), `_review/REVIEW_R2.md` (numbers re-derived from raw logs) |
| Superseded first E3 run (kept as evidence) | `e3/runs_pilot_v1_C2_lateprofile/`, `e3/results_pilot_v1/` |

## Reproduce

```text
# CARLA 0.9.16 on 127.0.0.1:2000; python = transfuser_ui env (carla + torch)
python c2/e3/run_e3.py --systems pid neat vlm --scenarios gs_stop gs_proceed gs_absent gs_other_lane gs_stop_proceed detour --conditions A B C D CD --seeds 0 1 2 --out c2/e3/runs
python c2/e3/metrics_e3.py --runs c2/e3/runs --out c2/e3/results/E3_EPISODES.csv
<python with matplotlib> c2/e3/analyze_e3.py --runs c2/e3/runs --results c2/e3/results
python c2/e1_dev2/capture.py --sets DEV-2 ID-PILOT ; python c2/e1_dev2/revalidate_frames.py ; python c2/e1_dev2/build_frame_manifest.py
<python with torch> c2/e1_dev2/run_recognition.py --set DEV-2 ; python c2/e1_dev2/score_recognition.py --set DEV-2
python c2/e2_round2/run_round2.py ; python c2/e2_round2/run_dev2.py
python c2/report/build_workbook.py ; <python with matplotlib> c2/report/build_diagrams.py
```

Hosted model replies are not guaranteed to repeat. Raw simulator camera frames of E3 and the full 281-frame capture
sequences are kept locally and listed (path and size) in `EXCLUDED_FILES.csv`; every shared file has its SHA-256 in `PACKAGE_MANIFEST.csv`.

Scoring-only fields (simulator truth: actor ids, poses, configured gesture/authority/target, projections) are kept in
separate files and are never read by recognition code. Every E3 condition other than A uses a PRIVILEGED controlled
directive and a privileged stop-line reference; this is stated in every log and figure.
