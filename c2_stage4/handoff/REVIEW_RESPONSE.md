# Independent review of the hand-off package: findings and disposition

**Where the reviews are.** The independent reviews' original findings files are kept in the internal records, not in this package or the public repository. This file summarises every finding and its disposition, and names the evidence for each.

**Review.** An independent review agent (a separate command-line tool, version 0.171.0) reviewed the candidate copy `MARSHAL_handoff_review/`, built 2026-12-02. Its brief was `c2_stage4/_review/_BRIEF_P0_HANDOFF.md`; it was not shown the main agent's verification log. Findings are in `c2_stage4/_review/P0_FINDINGS.md`.

**Disposition legend:**
- **accepted, fixed:** the defect was reproduced and corrected;
- **accepted, disclosed:** a real limitation, documented rather than fixed;
- **partly accepted:** valid in part, with the remainder answered by evidence;
- **blocked:** cannot be fixed under a standing rule.

| # | finding (severity) | disposition | evidence and change | re-check |
|---|---|---|---|---|
| 1 | Manifest does not describe the candidate on disk (BLOCKER) | accepted, fixed | Cause: after the build, the main agent removed its own verification files from the review copy and updated one document in it, without rebuilding the manifest. Fix: the builder re-hashes every copied file after writing the manifest (`build_handoff.py`), and `verify_manifest.py` lets the recipient check a copy | final package: builder self-check and `verify_manifest.py` (VERIFICATION_LOG V12) |
| 2 | Path A depends on a link to the CARLA install outside the package (BLOCKER) | accepted, fixed | The region evaluator reads `CARLA_0.9.16/CarlaUE4/Content/Carla/Maps/OpenDrive/Town03.xodr`; this one file is now shipped at that path. Path A still needs the runner Python (the evaluator imports the carla wheel and shapely), which the guide now states instead of "Python only" | path A in the final package without a CARLA link (V13) |
| 3 | Live runner cannot import from the package: `carla_api_compat.py` missing (BLOCKER) | partly accepted; blocked for shipping | The file is excluded under the rule that no file whose name contains "api" or "key" is copied. The guide now gives the public commit (`6a4c1686…`) the workspace was copied from (`c2/provenance/SOURCE_PILOT_WT_STATE.txt`: unmodified there) and the recorded hash. The public file reproduces that hash with CRLF line endings (92e434f9…; LF: ad06c88a…). Not checked under the rule: changes after 2026-11-27 | hash of the public commit file matches the provenance record |
| 4 | Environments and external models not reconstructible (BLOCKER) | partly accepted | Added exact exports of both environments (`handoff/env/`), an environment-check command, download URLs and full SHA-256 for the detector and ResNet18 weights, the official NEAT repository with full hashes, and the hosted model's unpinned revision as a known issue. Not done: creating an environment from the exports (stated as not verified) | guide §1, §3, §9 |
| 5 | Full replication can accept a partial batch (MAJOR) | accepted, fixed | `replication/check_complete.py` requires all 144 + 27 planned folders to exist and be valid, with no unplanned folders. `run_all_analyses.sh` runs it first under `set -e`. The guide's literal `CFG3=...` was replaced by the real export | `check_complete.py` on the replication logs: 144 + 27, problems 0 |
| 6 | Smoke gate passes incomplete designs (MAJOR) | accepted, fixed | `smoke_eval.py --expect-arms A D4 --expect-scenarios gs_stop gs_absent --expect-seed N` requires exactly one episode per cell. INVALID evaluations fail. `smoke.sh` runs a discarded warm-up episode first. The canonical seed-901 check is recorded as FAIL (one INVALID episode), and a clean check was rerun at seed 904 | D4-only input now FAILs; seed-904 check (V14) |
| 7 | N4 is not a no-intervention control (MAJOR) | accepted, disclosed | Found by the main agent before the review: `erratum/STAGE4_ERRATUM_20261202.md` E1, report §2/§6/§8, guide §9. The pre-registered plan is kept unchanged as the record of what was planned | the reviewer reproduced the same 18 episodes and 3,921 ticks |
| 8 | Recognition input has swapped colour channels (MAJOR) | accepted, disclosed; effect measured offline | Erratum E2. `p1/colour_swap_eval.py`: the frozen net's STOP recall at p ≥ 0.95 on validation falls from 0.844 to 0.803 with the swapped input; the correct-order run reproduces the frozen predictions exactly. Closed-loop effect not measured | `p1/COLOUR_SWAP_SUMMARY.csv` |
| 9 | Evaluator code not covered by the replication freeze (MAJOR) | accepted; provenance established from earlier records | Pre-replication hashes exist for part of the evaluator chain. `c2_stage3/analysis/metrics_s3.py` matches the Stage-3 package manifest (`freeze/STAGE3_FREEZE_CHECK.csv`, 40acc090…). `c2/e3/metrics_e3.py` matches the 2026-11-27 package manifest (`c2/PACKAGE_MANIFEST.csv`, 379961ef…). The region evaluator base `area_eval.py` is hash-checked at import by `area_eval_gs08.py` (e4ac9308…). `area_eval_gs08.py` (f7aa1963…) matches the hash recorded on 2026-11-22 in `MARSHAL_area_all/reports/green_stop_final/package/MARSHAL_CL_DSN_Final_20261122/05_Reproducibility/Evaluator_Hashes.txt`. `mref_core.py` (46e2fe31…) matches the 2026-11-25 record in `reference_finaldesign_20261124/package/MARSHAL_DSN_CoreDefectClosure_20261125/01_Corrected_Evaluator/VERSION_MANIFEST.csv`. So every evaluator layer has a hash recorded before the replication (2026-12-01) that equals the bytes used. `eval_frozen.py` is analysis glue written during the batch: it only calls these layers | hash search in local manifests |
| 10 | Table comparator false matches (MINOR) | accepted, fixed | Unequal non-finite values, unequal row widths and an empty reference folder now fail | crafted NaN, extra-cell and empty cases: DIFF / DIFF / exit 1 |
| 11 | Dependence among the 27 pairs (concern) | accepted; post-hoc analysis added | `replication/cluster_sensitivity.py`, labelled post hoc. D4 − S3: 9/9 cells positive (sign p 0.0039), cluster-bootstrap interval 7.10–11.06 m. A seed-level test cannot fall below p 0.25. D4 − C4 stays as planned (p 0.442); it is 8/9 at cell level (post hoc), and its cluster interval includes zero | report §3 |
| 12 | Release under raw visual failures not tested (concern) | accepted, disclosed | Guide §9 item 10. Testing it needs the camera frames (kept locally) and a detector/tracker-level injection harness, which is not built | open item |

## Re-check of the fixes (`c2_stage4/_review/P0_RECHECK.md`)

The same independent reviewer re-checked a fresh build with no CARLA link.

| status | findings | notes |
|---|---|---|
| resolved | 1, 2, 5, 10 | 6,306/6,306 files; path A regenerated all 16 tables with no simulator install and no read outside the package; completeness gate fails on a missing or extra folder; comparator edge cases fail |
| partly resolved | 3, 4, 6, 7, 8, 9, 11 | remaining parts are below |
| not resolved | 12 | |

**What remains in the partly resolved findings:**
- **3:** the compatibility file must still be restored by hand.
- **4:** no fresh environment was built, and no immutable release asset for NEAT is given.
- **6:** see N1 below.
- **7, 8:** the defects are disclosed, not removed.
- **9:** the dated evaluator records were not in that build.
- **11:** the post-hoc analysis does not change the planned inference.

**Not resolved:**
- **12:** no raw-frame fault injection.

**New N1 (MAJOR): the passing seed-904 smoke logs were not shipped.** Accepted and fixed:
- `c2_stage4/e4/handoff_smoke_904/`, the P1 logs `e4/p1_absent/` and the two dated evaluator hash records are now in the package (`build_handoff.py`).
- The guide §6 names seed 904 and gives the simulator-free re-check command.
- Re-verified on the delivery build (VERIFICATION_LOG V15).

## Post-audit review round 1 (`c2_stage4/_review/PA_R1_FINDINGS.md`)

The reviewer was given the pre-fix package and the pre-fix script copies, and was told not to rely on this file or on `VERIFICATION_LOG.md`. Its 11 findings are handled as follows. Evidence ids refer to `VERIFICATION_LOG.md`.

| # | finding (severity) | disposition | evidence |
|---|---|---|---|
| 1 | Path B cannot import `carla_api_compat` inside the package (BLOCKER) | **Fixed.** The file stays excluded by the credential-name rule, which is not relaxed. `restore_compat_module.py` restores it from the public commit, checks both hashes against the copies used in every run, scans for credential patterns, and writes it. The package path B then ran | PA5, PA9 |
| 2 | The smoke check passes a STOP episode whose strict verdict is FAIL (BLOCKER) | **Not adopted, by design.** Path B checks execution, logging, evaluation and pass-through. Behaviour is the outcome being measured, so a valid run in which the vehicle fails the STOP must not make the reproduction "invalid". The validator now reports behaviour in separate columns. It fails only on run, log, identity, requirement or design problems, and a test (T18) asserts that such an episode passes | PA2 (T18) |
| 3 | Six corruptions give a false PASS (BLOCKER) | **Fixed.** Strict tick pairing (no `continue`), finiteness and type checks on exactly 3 components, range checks, duplicate and order checks, malformed-JSON handling | PA2 (T05–T12), PA1 |
| 4 | The design gate checks names, not what ran (MAJOR) | **Fixed.** Folder name, `metadata.json` and `c2_row.json` must agree. System, scenario, condition, source, seed, controller, recogniser config (except `pose_python`) and adapter policy are compared with a design file. Unexpected, duplicate and missing episodes, and empty folders, fail | PA2 (T13–T16f, T21) |
| 5 | Missing or malformed logs crash the validator (MAJOR) | **Fixed:** reported as LOG_INVALID, and the CSV is still written | PA2 (T02–T04b, T12, T20, T22) |
| 6 | Child failures do not reach any exit code (BLOCKER) | **Fixed without changing the frozen runner.** `run_checked.py` wraps it and exits non-zero on "NO ROW", "TIMEOUT", an exception, a non-zero runner exit or a missing row. `smoke.sh`, `run_rep.sh`, `rerun_rep_failed.sh` and `p1/run_p1_absent.sh` use it and propagate failures; `smoke.sh` records each step's exit code | PA3 |
| 7 | Resume can mix old and new results (MAJOR) | **Fixed.** `run_checked.py` refuses any existing planned episode folder unless `--resume` is given. `run_rep.sh` refuses an existing output folder and no longer defaults to the shipped `e4/rep` | PA3 (R08, R09) |
| 8 | N4 is not recognition-only; no shadow-only arm exists (MAJOR) | **Agreed.** N4 is described as in erratum E1, and its measured numbers are unchanged. A shadow-only arm is now implemented and unit-tested (`C2_RUNTIME.md` §11); its live runs belong to P1 | `test_controller_pa.py` |
| 9 | The observed-source path uses simulator map geometry (MAJOR) | **Agreed.** Disclosed in `REPRODUCE.md` known issue 12 (the boundary is found by `_map_boundary`, `c2_stage2/framework/controller.py:69-80`); the misleading `privileged_directive` label is explained there and in `C2_RUNTIME.md` §8 | — |
| 10 | Every visual component receives swapped red/blue (MAJOR) | **Agreed** (erratum E2). The correction is implemented as a switch and unit-tested; reported results stay as measured. Closed-loop effect: P1 | `test_controller_pa.py` |
| 11 | STOP persistence is not the simple "hold, release after k PROCEED" rule; F3/F5 trigger 6 / 12 times (MAJOR) | **Agreed.** It is the starting point of the P2 comparison (identical-stream replay of the simple rule against the manager variants) | P2 documents |

**Also found by the package test (not in the review).** Unquoted interpreter paths broke every script when the interpreter path contains a space (PA8). Fixed in all shipped scripts.

## Post-audit review round 2 (`c2_stage4/_review/PA_R2_FINDINGS.md`)

**Round-1 verdicts.** The reviewer re-verified the delivery candidate by execution:
- **Resolved:** 2 (the behaviour-separation disposition is accepted), 3, 4, 5, 9 and 11.
- **Partly resolved:** 1, 6, 7, 8 and 10. Its environment could not reach the network or a repository clone, could not start a POSIX shell, and ran no driving episode. The executed evidence for those items is PA5, PA3 and PA9 in `VERIFICATION_LOG.md`. The live shadow-only and RGB-fixed runs belong to P1 and are not in the hand-off.

**New findings:**

| # | finding (severity) | disposition | evidence |
|---|---|---|---|
| N1 | A tick transplanted from another episode passes (MAJOR) | **Fixed.** Telemetry is bound to one episode: `world_frame` must rise by 1 and sim time by 0.05 s every tick | PA12 (T23), PA13 |
| N2 | A wrong design file can disable A's pass-through check (MAJOR) | **Fixed.** Condition A is pass-through by invariant, independent of the design file | PA12 (T24) |
| N3 | Linked episode folders outside the run folder pass (MAJOR) | **Fixed.** Links and junctions are rejected, and every episode must resolve inside its run folder | PA12 (T25, T26) |
| N4 | PA9's "trace active" claim is not preserved by the package evidence (MAJOR) | **Accepted.** PA9 now states the limit. The hook writes an activation line per process. A traced package run with the new hook has not been redone yet | PA9, PA15 |
| N5 | `REPRODUCE.md` said the run without a token was untested (MINOR) | **Fixed** (§3) | — |
| (source note under 6) | `run_p1_absent.sh` and `rerun_rep_failed.sh` print exit codes without failing (not a numbered finding) | **Fixed** | PA14 |

## Post-audit review round 2b (`c2_stage4/_review/PA_R2B_FINDINGS.md`)

**The round is incomplete.** Both attempts were cut off by a service authentication error on the reviewer's side. The file holds its results up to the interruption, and the job logs are kept as `_job_pa_r2b*.txt` (internal).

**Verdicts it completed:**
- N1–N3: resolved, by execution.
- Manifest: 6,684/6,684.
- Tests: 40/40 and 9/9; the controller tests pass.

**It did not reach** N4, N5 or the exit-code item.

**New findings:**

| # | finding | disposition | evidence |
|---|---|---|---|
| 1 | Transplanted row with `world_frame` rewritten to fit passes | **Fixed:** the camera frame must stay 0–20 frames behind the world frame, and the world clock must follow the frame number | PA16 (T27) |
| 2 | A whole episode relabelled as another seed passes | **Not fixable from the logs; documented as a limit.** Every identity field is consistent, and no field of the streams records the seed. The validator checks consistency, not authenticity; shipped data is authenticated by the manifest hashes | PA16 (T31, asserts the limit) |
| 3 | Synchronized end truncation passes | **Fixed:** the telemetry must end at the scenario's recorded last step | PA16 (T28) |
| 4 | All frame numbers offset passes | **Fixed** by the camera-frame anchor | PA16 (T29) |
| 5 | Hard-linked evidence files pass | **Fixed:** evidence files must have a link count of 1 and must not be symbolic links | PA16 (T30) |

## Post-audit review round 2c (`c2_stage4/_review/PA_R2C_FINDINGS.md`)

**Again cut off by the service authentication error, after item 5.**

**Completed verdicts:**
- Round-2b attacks 1, 3, 4 and 5 are rejected, and attack 2 is the documented limit, judged "accurate and prominent enough".
- Tests: 45/45 and 9/9.
- Existing logs: all pass.

**New findings:**

| # | finding | disposition | evidence |
|---|---|---|---|
| 1 | Seven unlisted `__pycache__` files in the reviewed build; the manifest check ignored unlisted files | **Fixed.** They were created by running tests inside that build. `verify_manifest.py` now fails on any unlisted file. The delivery build was checked with it, and in-package tests run with `PYTHONDONTWRITEBYTECODE=1` | PA18 |
| 5 | A foreign row passes after three anchor fields are rewritten | **Fixed for that attack** with three further anchors (camera timestamp, wall clock, position step), covered by T32. Rewriting *all* anchored fields remains undetectable from the logs alone; this is the documented limit | PA18 |

**Not reached:** item 6 (N4, N5 and the exit codes).

## Delivery and repository review, round 1 (2026-12-03)

An independent reviewer inspected the delivery folder from its entry page and the repository branch, and ran: an own check of `HANDOFF_MANIFEST.csv` (6,700 rows, all match), a fresh clone with `setup_sibling_layout.py` (0 problems), the freeze check (39/39), the validator tests (46/46), the checked-runner tests (9/9), the controller tests (2/2), and the repository synchronisation check.

| # | severity | finding | disposition |
|---|---|---|---|
| 1 | major | The entry page names a repository synchronisation report that was not yet in the folder | **Fixed.** The report is written from the pushed commit (`05_Verification/REPOSITORY_SYNC_REPORT.md`). |
| 2 | major | The synchronisation check could pass when files were missing: one-sided files never affected its exit status | **Fixed.** A file the branch adds or changes must be in the package or carry a recorded exclusion reason; package code outside the repository must lie under a declared, reasoned prefix; anything else fails. The stricter check found 9 recogniser configs missing from the repository; they were added. A removed common file now makes the check fail (tested). |
| 3 | major | `VERSION_MANIFEST.md` and `SHA256SUMS.txt` were not yet in the folder | **Fixed.** Both are written after the push, with the final commit. |
| 4 | minor | Machine-specific absolute paths in the repository | **Partly fixed.** Examples and guides use placeholders. Frozen configs, frozen records and development scripts keep the original paths as provenance, so that their hashes hold (`REPRODUCE.md` §0). |
| 5 | major | Path C was called a full replication although the hosted model revision is not pinned | **Fixed.** Path C is now a best-effort rerun, with the reason at its heading. |
| 6 | major | "Camera-only module" omitted the map and ego-state inputs | **Fixed.** The summaries now say: camera-based directive recogniser plus a map- and ego-state-based control wrapper; the stopping boundary comes from the map. |
| 7 | minor | 45 relative links in the packaged documents point to files that are not in the package (demo gallery, figures, benchmark reports) | **Documented.** The entry page says these links resolve in the repository. |
| 8 | major | The pose list installed two OpenCV distributions at different versions | **Fixed.** Only `opencv-contrib-python` 4.11.0.86 (the build the experiments imported) is kept. A new environment installs with pip's normal resolver, `pip check` is clean, and the pose estimator runs (`VERIFICATION_LOG.md` PA7). |

**Claims reviewed and not disputed:** Contribution 1's GREEN STOP rule is a proposal; Contribution 2's independent decision-method contribution is not established; the frozen implementation is byte-identical between the repository, the package and the freeze list; the post-audit code is separated from it.
