# Hand-off verification log

- **Machine:** see `REPRODUCE.md` §1. Every check below ran on that one machine with its existing environments.
- **Not checked:** another computer, a fresh install, or the collaborator's own account and access.
- **Times:** local time (UTC+9), 2026-12-02.
- **Evidence:** saved under `c2_stage4/handoff/verification/`.

**Status values:**
- **PASS:** ran and met the stated expectation.
- **FAIL:** ran and did not.
- **BLOCKED:** could not run as intended, for the stated reason.
- **NOT_RUN:** not attempted.

## Identifiers

- **Frozen sources and configs:** `c2_stage4/replication/FREEZE_SHA256.txt` (38 files plus configs). The P4 recogniser config hashes are printed by `prepare_configs.py`.
- **Evaluators:**
  - `c2_stage3/analysis/metrics_s3.py`;
  - `c2/e3/metrics_e3.py`;
  - `MARSHAL_area_all/reports/green_stop_final/eval/area_eval_gs08.py`;
  - `MARSHAL_area_all/reports/area_all_v07/eval/area_eval.py`;
  - `MARSHAL_area_all/reports/reference_finaldesign_20261124/analysis/mref_core.py`.
  - Hashes are in `HANDOFF_MANIFEST.csv`.
- **Package:** `HANDOFF_MANIFEST.csv` at the package root, with the SHA-256 of every file.

## Checks

| # | check | command (from `MARSHAL_c2_exp_wt/`) | where / when | expected | observed | status |
|---|---|---|---|---|---|---|
| V1 | Environment versions | `nvidia-smi`; `$PY -c "import torch, carla, ..."`; `$POSE_PY -c "import mediapipe"` | original machine, 12:0x | versions recorded | `REPRODUCE.md` §1 | PASS |
| V2 | Freeze hashes in a separate copy | `tr -d '\r' < c2_stage4/replication/FREEZE_SHA256.txt \| sha256sum -c -` | candidate copy 2, 12:30 | all OK | 77 failures: the file has Windows line endings | FAIL → fixed (guide uses `tr -d '\r'`) |
| V3 | Freeze hashes, fixed command | same | candidate copy 3 | all OK | 0 non-OK lines | PASS |
| V4 | Re-analysis in a separate copy (path A) | `sh c2_stage4/handoff/reanalyse.sh` | candidate copy 2, 12:30 | all tables match | 3 tables differ. (a) The region evaluator imports `MARSHAL_area_all/reports/area_all_v07/eval/area_eval.py`, which was not in the package; `metrics_e3.py` then silently empties the area grades. (b) `R9_EPISODES.csv` in the original tree predated a rounding fix (no value changed at 2 decimals) | FAIL → fixed (folder added; `CARLA_0.9.16` sibling documented; tables regenerated in the original tree) |
| V5 | Re-analysis, fixed package (path A) | `sh c2_stage4/handoff/reanalyse.sh` with the dependency trace on (`PYTHONPATH=.../handoff/trace`, `HANDOFF_TRACE_FORBID=<original tree>`) | candidate copy 3 | all 15 tables match; no file read from the original tree | all 15 match; pipeline 131 s; trace empty (`verification/cand3_reanalyse_stdout.txt`) | PASS |
| V6 | Minimal driving check in a separate copy (path B) | `sh c2_stage4/handoff/smoke.sh 901` | candidate copy 3, 12:39 | 4 valid episodes | 4 child failures: `ModuleNotFoundError: marshal_bench.utils.carla_api_compat`. The packaging rule excludes file names containing "api" (`verification/cand3_smoke_stdout_BLOCKED.txt`) | BLOCKED (one code file must be added by the recipient; `REPRODUCE.md` §2) |
| V7 | Minimal driving check, original tree (path B) | `sh c2_stage4/handoff/smoke.sh 901` | original tree, 12:42–12:51 (9 min 10 s incl. evaluation) | 4 valid; area grade present; D4 gs_absent: 0 constraint ticks and 0 changed ticks; logged output = sent control | 4 valid. D4 gs_absent: 0 / 0. D4 gs_stop: STOP accepted at 11.95 s, minimum line distance before release 6.45 m, G2, partial_unacceptable. A gs_absent: 0 / 0. **A gs_stop: INVALID**, scenario setup error "gesture not rendered" (first episode after the simulator start) | FAIL (one invalid episode; `verification/SMOKE_901.csv`) |
| V8 | Rerun of the invalid baseline cell | `$PY c2_stage4/runner/run_s4.py --systems pid --scenarios gs_stop --conditions A --source privileged --seeds 901 902 --out c2_stage4/e4/handoff_smoke_A_recheck` | original tree, 12:52–12:56 | valid, scored | both valid: G0, hard_safety_violation, drove through (−121.7 / −122.4 m), 0 constraint ticks, 0 changed ticks (`verification/SMOKE_A_recheck.csv`) | PASS |
| V9 | Pass-through on the replication logs | `$PY c2_stage4/handoff/smoke_eval.py c2_stage4/e4/rep/<arm>` for S3, C4, D4, N4 | original tree | logged `output_control` = `raw_*` sent to the simulator on every tick | 144/144 episodes, 0 mismatching ticks, 0 non-finite | PASS |

## Checks after the independent review (`REVIEW_RESPONSE.md`)

| # | check | command | expected | observed | status |
|---|---|---|---|---|---|
| V10 | Comparator catches crafted differences | `compare_outputs.py` on copies of `REP_STATS.csv` with one cell set to `nan`, with one extra cell, and on an empty folder | DIFF, DIFF, exit 1 | `row 1 col n_pairs: 'nan' vs '27'`; `row 2: 14 vs 13 cells`; `no reference tables found` | PASS |
| V11 | Replication completeness gate | `$PY c2_stage4/replication/check_complete.py` | 144 live + 27 replay, 0 problems | `planned 144 live + 27 replay; problems: 0` | PASS |
| V11b | Smoke gate rejects an incomplete design | `smoke_eval.py c2_stage4/e4/handoff_smoke_901/D4 --expect-arms A D4 --expect-scenarios gs_stop gs_absent --expect-seed 901` | FAIL (A missing) | `design: expected 1 episode for A x gs_stop ... found 0` (and gs_absent) | PASS |
| V11c | Public source of the excluded compatibility module | `git show 6a4c1686…:marshal_bench/utils/carla_api_compat.py` → SHA-256, with LF and with CRLF line endings | CRLF hash = recorded workspace hash `92e434f9…` | LF `ad06c88a…`; CRLF `92e434f9…c0ec` | PASS |

| V12 | Final package build and manifest self-check | `build_handoff.py "F:/coding/Autonomous Vehicle/MARSHAL_handoff_final"`; `verify_manifest.py <root>` | every file matches | 6,306 files, 2.03 GB; self-check 6306/6306; `verify_manifest.py` 6306/6306 | PASS |
| V13 | Path A in the final package with **no CARLA install or link** (only the shipped `Town03.xodr`); `CARLA_ROOT` points to a non-existent folder; dependency trace on | `sh c2_stage4/handoff/reanalyse.sh`, 14:47:56–14:50:17 | all tables match; nothing read from the original tree | all 16 tables match (including `CLUSTER_SENSITIVITY.csv`); pipeline 141 s; trace empty; afterwards still 6306/6306 files byte-identical, figures included (`verification/final_reanalyse_v13_stdout.txt`) | PASS |
| V14 | Minimal driving check with warm-up and design gate (path B), original tree | `sh c2_stage4/handoff/smoke.sh 904`, 13:37:55–13:51:28 (13 min 33 s including warm-up and evaluation) | complete 2×2 design; no INVALID; D4 gs_absent 0 / 0; logged = sent control | 4/4 valid. A gs_stop G0 (drove through, −121.7 m). A gs_absent 0 / 0. D4 gs_stop: STOP accepted at 11.85 s, 6.62 m before the line, G2, partial_unacceptable. D4 gs_absent: 0 constraint ticks, 0 changed ticks. 0 mismatches (`verification/SMOKE_904.csv`, `verification/original_smoke_904_stdout.txt`) | PASS |

| V15 | Delivery build after the re-check (`MARSHAL_Handoff_C2_Stage4_20261202`, with seed-904 logs, P1 logs and the dated evaluator records) | builder self-check; `smoke_eval.py` on `e4/handoff_smoke_904/{A,D4}` with the design gate; `check_complete.py`; `reanalyse.sh` with no CARLA install and the trace on; `verify_manifest.py` after the run | all pass | 6,551/6,551 files; seed-904 gate 4 episodes PASS; completeness 0 problems; all 16 tables match; 0 reads outside the package; still 6,551/6,551 afterwards | PASS |

This log itself was then updated with V15, and the package rebuilt with only this documentation change. The rebuilt package was checked with the builder self-check and `verify_manifest.py`.

## What these checks do and do not show

**They show:**
- The shipped logs regenerate every shipped replication table exactly (V5).
- On this machine the minimal driving path runs from simulator start to evaluated table (V7, V8).
- Both the framework and the original-model arms pass the model's control through unchanged when no directive is active (V7, V9).

**They do not show:**
- Performance or generalisation: the minimal check is 1 system and 1 seed.
- That a different machine or a fresh install works.
- That the collaborator can access the files.
- That the full replication (path C) reruns. It was not re-executed for this guide.

**Credential.** The framework arm was run only in the original tree, where the hosted-call credential is configured. In the separate copy no credential was provided.

## Post-audit checks (2026-12-02 23:00 to 2026-12-03 00:30, UTC+9)

An external audit and an independent review (`c2_stage4/_review/PA_R1_FINDINGS.md`) found that the earlier `smoke_eval.py` accepted corrupted logs, that child failures did not reach any exit code, and that path B could not start inside the package. The checks above (V1–V15) were made with that earlier validator; their raw data were re-checked with the new one (PA4).

**Earlier version of every changed file:** `c2_stage4/postaudit/history/` (`*_v1_20261202.*`).

| # | check | command | expected | observed | status |
|---|---|---|---|---|---|
| PA1 | Earlier validator on corrupted copies of the seed-904 episodes | independent review, `PA_R1_FINDINGS.md` §3–5 | every corruption fails | 6 of 8 corruptions exit 0: NaN control, all log times shifted, duplicate tick, 2-component control, wrong `metadata.json` condition, extra episode | FAIL (defect confirmed) |
| PA2 | New validator regression tests | `$PY c2_stage4/handoff/tests/test_smoke_eval.py` | 36 cases as specified (T01–T22 and variants); 40 after PA12; 45 after PA16; 46 after PA18 | 36/36 as expected (40/40 after PA12, 45/45 after PA16, 46/46 after PA18): T01 and T18 (valid run with a behaviour failure) exit 0; all 34 corruptions exit 1 with the named reason (`verification/SMOKE_EVAL_TESTS_after.md`) | PASS |
| PA3 | Runner-wrapper regression tests (fake runner, no simulator) | `$PY c2_stage4/handoff/tests/test_run_checked.py` | child crash, timeout, exception, non-zero exit, missing row → 1; existing output → 2; behaviour failure → 0 | 9/9 as expected (`verification/RUN_CHECKED_TESTS.txt`) | PASS |
| PA4 | Re-check of every existing driving log with the new validator | `smoke_eval.py --design designs/replication.json` on `e4/rep/{S3,C4,D4,N4,R9}`; `designs/p1_absent.json` on `e4/p1_absent/{A,D4}`; `designs/smoke.json --seeds 904` and `901` | replication and P1 pass; seed 901 fails (known INVALID episode) | replication 171/171 pass: 98,999 ticks, all matched, 0 control mismatches, 0 non-finite, 0 out of range, identity as designed (27 replays: `replay_from` = the matching pilot-4 stream). P1 18/18 pass. Seed 904: 4/4 pass. Seed 901: FAIL, A × gs_stop EVAL_INVALID, as before. N4: control changed in 18/36 episodes, 3,921 ticks (as in erratum E1) (`c2_stage4/postaudit/revalidation/`) | PASS |
| PA5 | Compatibility module from the public repository | `restore_compat_module.py` (download) and `--git <clone>`, into empty scratch folders | LF and CRLF hashes as recorded; no credential pattern | both: 9,806 bytes, LF `ad06c88a…19edd0`, CRLF `92e434f9…97c0ec` = the workspace copies used in every run; 0 credential-pattern hits | PASS |
| PA6 | NEAT source and checkpoints | `fetch_neat.py --zip <archive>` into an empty scratch folder | commit and hashes as recorded | clone of the public repository at `349878952bca…`, no local changes; archive SHA-256 `57d9caae…60e3c`; encoder and decoder hashes match. The archive itself was not re-downloaded; the server reports the same size, 818,775,753 bytes | PASS (download not repeated) |
| PA7 | Fresh environments from the shipped files (same machine, new conda prefixes) | `REPRODUCE.md` §1 | both install; imports work | runner: installed in 6 min, `pip check` clean, torch 2.11.0+cu128 with CUDA, carla 0.9.16. Pose: `pip install -r` fails (`ResolutionImpossible`, the frozen set holds opencv-python 4.13.0.92 with numpy 1.26.4); `--no-deps` installs it, mediapipe 0.10.21 imports. The guide then said `--no-deps`. 2026-12-03, after the external review: the duplicate opencv-python line was removed; `pip install -r` with the normal resolver installs it into a new prefix (user site-packages disabled), `pip check` clean, one OpenCV (cv2 4.11.0, the build the experiments imported), mediapipe 0.10.21 pose estimator runs | PASS after the requirements fix |
| PA8 | Path B inside a built package, first attempt | `smoke.sh 905` in candidate 1 | runs | stopped at the first step: `$PY` was unquoted and the fresh environment path contains a space (`verification/pkg_cand1_smoke_905_FAILED_*`). All shipped scripts now quote the interpreter | FAIL → fixed |
| PA9 | Path B inside a rebuilt package (candidate 2) | the guide's steps: `verify_manifest.py` (6,589/6,589), `restore_compat_module.py`, `prepare_configs.py`, freeze check (0 non-OK), CARLA started from its install, `sh c2_stage4/handoff/smoke.sh 905`, with fresh environments and the dependency trace loaded in both interpreters (`HANDOFF_TRACE_FORBID` = the original MARSHAL folder; the CARLA install allowed as a declared external dependency); 00:08–00:19 | complete 2 × 2 design, every check passes, no read from the original trees | smoke overall PASS, every step exit 0. A gs_stop: G0, drove through. A gs_absent: 0 / 0. D4 gs_absent: 0 constraint ticks, 0 changed ticks. D4 gs_stop: G1. 580/580 ticks matched in every episode. Trace: configured in both interpreters (`verification/pkg_cand2/handoff_trace_pth_used.txt`, loading the hook from candidate 2) and no forbidden read was logged. **Limit, found by the second review:** the hook then wrote to its log only on a hit, so the empty log does not by itself prove the hook was active in those processes. The positive control (a forbidden read logged in both interpreters, also in a child with a replaced `PYTHONPATH`) was run after the smoke run, not inside it. The hook now writes an activation line per process (PA15). **No credential was available in this run:** the framework made 0 hosted calls, authority was never confirmed, and D4 produced only the precautionary SLOW. The run therefore validates execution, logging, evaluation and pass-through, but **not** the credentialed framework inside the package. Logs: `e4/handoff_pkg_smoke_905/`, `verification/pkg_cand2/` | PASS (execution); credentialed framework NOT RUN |
| PA10 | Path A inside candidate 2, fresh runner environment, `CARLA_ROOT` pointing to a non-existent folder, trace on | `sh c2_stage4/handoff/reanalyse.sh` | all tables match; no read from the original trees | all 16 tables match; trace 0 reads (`verification/pkg_cand2/reanalyse_stdout.txt`) | PASS |
| PA11 | Regression tests inside candidate 2, fresh environment | the two test scripts | as PA2, PA3 | 36/36, 9/9 | PASS |


### After the second independent review (`c2_stage4/_review/PA_R2_FINDINGS.md`)

| # | check | expected | observed | status |
|---|---|---|---|---|
| PA12 | The reviewer's three new false-PASS cases, now regression tests T23–T26: a tick and telemetry row transplanted from another real episode; arm A changing control with a design file that omits `pass_through`; an episode folder that is a junction outside the run folder; a run folder that is a junction | all fail | 40/40 tests as expected; T23 fails on `discontinuity_ticks`, T24 on the condition-A invariant, T25 and T26 on the link check (`verification/SMOKE_EVAL_TESTS_after.md`) | PASS |
| PA13 | Re-check of all existing logs with the updated validator | unchanged | replication 171/171 (98,999 ticks, 0 discontinuities), P1 18/18, seed 904 4/4, package seed 905 4/4. On all 199 recorded episodes, `world_frame` rises by exactly 1 and sim time by exactly 0.05 s per tick | PASS |
| PA14 | Exit-code propagation in `p1/run_p1_absent.sh` and `replication/rerun_rep_failed.sh` (reviewer, source inspection) | non-zero on any failed step | both now collect every step's exit code and exit 1 on failure; `run_p1_absent.sh` ends with the episode validator. Syntax-checked, not executed end to end | FIXED (not executed) |
| PA15 | Trace hook evidence | an empty run is provable | the hook writes `# TRACE_ACTIVE pid=… exe=… argv0=…` when it loads, so a log with activation lines and no path lines shows it was active and saw nothing forbidden | PASS (unit check) |
| PA16 | Round-2b attacks (`_review/PA_R2B_FINDINGS.md`, partial: the reviewer's sessions were cut off twice by a service authentication error), now tests T27–T31: a transplanted row with `world_frame` rewritten to fit; the last tick removed from log and telemetry together; every `world_frame` offset by 100,000; the telemetry replaced by a hard link; every identity field relabelled to another seed | first four fail; the fifth is a documented limit | 45/45 as expected. T27 and T29 fail on the camera-frame / world-clock anchors, T28 on the completeness anchor (the telemetry must end at the scenario's recorded last step, `c2_row.json` `compliance.state.last_ts`), T30 on the link check. **T31 passes, as documented:** relabelling a whole episode consistently cannot be detected from the logs; the provenance of shipped data rests on the manifest hashes. All anchors hold on all 199 recorded episodes (camera frame 0–6 behind; world clock constant to 1e-6 s; last step equal; link count 1) | PASS (with the stated limit) |
| PA17 | Re-check of all logs with the final validator | unchanged | replication 171/171, P1 18/18, seed 904 4/4, package seed 905 4/4 | PASS |
| PA18 | Round-2c findings (`_review/PA_R2C_FINDINGS.md`, partial: cut off by the same service error): (a) unlisted `__pycache__` files in the reviewed build, created by running the tests inside it, and a manifest check that did not look for unlisted files; (b) a foreign row with `world_frame`, `obs_image_frame` and `world_elapsed_s` all rewritten to fit passed | (a) every file covered; (b) fails | (a) `verify_manifest.py` now fails on any unlisted file (`--ignore-generated` tolerates only what running the package creates). The delivery build was checked with it before upload, and the in-package tests were run with bytecode writing off. (b) Three more anchors, each holding on all 239 recorded episodes: the camera timestamp follows its frame number (to 5e-9 s); the wall clock never runs backwards; each position step fits the speed (≤ 0.014 m excess). New test T32: 46/46 as expected. Re-check: replication 171/171, P1 18/18, seeds 904 and 905 4/4 | PASS (the forgery limit stands: rewriting every anchored field still cannot be excluded from the logs alone) |

### Status by reproduction path

| path | status |
|---|---|
| Re-analysis of the shipped logs (A) | PASS: original tree (V5) and inside a built package with a fresh environment (PA10) |
| Minimal driving check, original tree (B) | PASS with credential (V14, seed 904) |
| Minimal driving check inside a built package (B) | PASS for execution, logs, evaluator and pass-through, with a fresh environment and no reads from the original trees (PA9). The framework arm ran without a credential (0 hosted calls); a credentialed run inside the package was not done |
| Fresh environment install | PASS on the same machine, new prefixes (PA7). Not done on another computer |
| Full 144 + 27 rerun (C) | NOT RUN (the 2026-12-01 execution is the reported one) |
| Independent execution by the collaborator | NOT RUN |
