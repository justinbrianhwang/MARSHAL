# MARSHAL Contribution 2, stage 2: package guide

Start with `report/C2_STAGE2_REPORT.md` (concise report, every number with its source file). Paths below are
relative to `c2_stage2/`. Stage-1 material (`c2/`) is frozen and not part of this package; its hashes are in
`freeze/FROZEN_STAGE1_SHA256.csv`. **Companion package:** the frozen stage-1 evidence used by report Sections 8 and 10
and by `fig_privileged_selection.png` (all 234 E3 episode logs `c2/e3/runs/`, `c2/e3/results/`, the unchanged metric
code `c2/e3/metrics_e3.py`) is in the AI_Share folder `MARSHAL_C2_Intervention_Experiments_20261127` (same layout:
place both packages' top folders side by side to re-run the stage-2 scripts). Raw simulator camera frames and model debug images are kept local and listed in
`EXCLUDED_FILES.csv`; every shared file is in `PACKAGE_MANIFEST.csv` with its SHA-256.

## Deliverables

| # | deliverable | where |
|---|---|---|
| 1 | action-conditioned framework (selector, conditions A-F, privileged / observed source, live recognition channel) | `framework/`, `runner/run_s2.py`, report Section 3 |
| 2 | recognition and target-association results | `recog/` (arms, gates v1-v5, live replay `recog/live_v5/`, gesture CV), report Section 6 |
| 3 | tracking / re-identification recordings and results | `capture2/` (DEV-3, ID-PILOT-2 logs; frames kept local), `recog/s3/`, report Sections 4 and 7 |
| 4 | persistence / release evaluation (state replay, C7I) | `recog/live_v5/replay/`, report Section 7 |
| 5 | verified E3 | `e3_verify/`, report Section 8 |
| 6 | strict v2 vs region evaluator, run level | `protocol_compare/`, report Section 9 |
| 7 | E4 pilot (observed directive, live recognition) | `e4/` (runs, results, integrity check, manifests, invalid first batch in `e4/runs_failed_attempts/`), report Section 11 |
| 8 | Excel workbook | `report/C2_STAGE2_RESULTS.xlsx` (sheet README lists the source CSV of every sheet) |
| 9 | videos and figures | `report/videos/` (privileged E and observed E4 episodes), `report/figures/`, audit `report/FIGURE_AUDIT.md` |
| 10 | architecture diagram | `report/figures/arch_stage2.png` (`report/build_architecture.py`) |
| 11 | concise report | `report/C2_STAGE2_REPORT.md` |

Also: privileged condition E and re-runs `e3p/`, H2 sample sizes `h2/`, blinded human interpretation kit
`human_kit/kit_v2/`, adversarial review findings `review/REV1..REV12_FINDINGS.md`, plans and deviation records
`E4_PILOT_PLAN*.md` (+ `.sha256`), `E4_ENTRY_CRITERIA.md`.

## Notes for readers

- **Human kit.** Give raters only `human_kit/kit_v2/rater/`. `ANSWER_KEY.csv` and `CLIP_MANIFEST.csv` (source
  paths name the cells) are for the organiser only. No human response was collected or simulated.
- **Privileged vs observed.** Every stage-2 episode folder name starts with `s2_privileged_` or `s2_observed_`. In the
  per-episode metric files the column `privileged_directive` comes from the unchanged stage-1 metric code, which
  derives it from the condition only; for observed episodes use `directive_source` (E4 tables) or the folder name.
  The workbook sheet `E4_observed` drops that column.
- **Invalid material is kept, labelled, never analysed:** `e4/runs_failed_attempts/` (first E4 batch with the
  time-base defect, two superseded smoke episodes, an aborted smoke during the 17:30 incident),
  `e3p/runs_failed_attempts/` (native simulator crashes, one episode run concurrently with another client),
  `capture2/capture_v2/_failed_attempt1/`, `recog/_broken_final_h80_livegrid_name_clash/`.
- **Reproduce.** Python environments and every runtime file are hashed in `e4/E4_ENV_MANIFEST.md` and
  `e4/E4_RUNTIME_MANIFEST.md`; E4 launcher `e4/run_e4.sh`; analysis `e4/analyze_e4.py`, integrity
  `e4/check_recognition_log.py`, figures `report/build_figures.py`, `report/build_e4_figures.py`, workbook
  `report/build_workbook.py`, videos `report/make_e4_videos.py`.
- Simulation only. No claim of novelty, closed-loop improvement or real-world safety.
