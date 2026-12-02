# MARSHAL Contribution 2: reproduction guide (Stage 4)

This guide describes the environment and the commands that produced the Stage-4 results, as used on the author's machine. It is not a general installer. Everything below was checked on one machine, listed in Section 1. See `VERIFICATION_LOG.md` for what was run, when, and with which result.

There are three paths:

| path | needs | what it shows | measured time |
|---|---|---|---|
| **A. Re-analysis** | the runner Python environment (it needs the carla wheel and shapely); no simulator server, GPU or credential | regenerates every Stage-4 replication table and figure from the shipped episode logs, and compares them with the shipped tables | about 2–3 min |
| **B. Minimal driving check** | CARLA 0.9.16, GPU, the pose environment, and a hosted-inference token for the framework arm | one system (PID), officer STOP and no officer, original model vs framework; runs through evaluation | 13 min 33 s measured (incl. a warm-up episode) |
| **C. Full rerun (best effort)** | as B, plus the NEAT checkpoint | the 144 live + 27 replay episodes of the frozen replication | 7 h 29 min (2026-12-01, one machine) |

The minimal check (B) is a smoke test of the execution path. It is not evidence of performance or safety.

Contents:
- [1. Environment](#1-environment-as-used)
- [2. Folder layout](#2-folder-layout)
- [3. Data, models and checkpoints](#3-data-models-and-checkpoints)
- [4. Local settings](#4-local-settings)
- [5. Path A: re-analysis](#5-path-a-re-analysis-from-the-shipped-logs)
- [6. Path B: minimal driving check](#6-path-b-minimal-driving-check)
- [7. Path C: full rerun (best effort)](#7-path-c-full-rerun-best-effort)
- [8. Outputs and how to read them](#8-outputs-and-how-to-read-them)
- [9. Known issues](#9-known-issues-read-before-interpreting-results)

How the framework is wired (camera, timing, acceptance, intervention, hold and release): [`C2_RUNTIME.md`](C2_RUNTIME.md).

## 0. Where the code comes from

There are two equivalent sources. The code files are the same in both; the sync check is listed on Drive.

**1. The hand-off package (Drive).**
- It contains the complete layout of Section 2, the recorded logs and the two small trained models.
- Start from its `START_HERE.md`.

**2. The GitHub repository** `https://github.com/justinbrianhwang/MARSHAL`, branch `c2/reproduction-handoff-20261203`. It contains code, configs, tests and documents, but no logs and no model weights. The exact commit to use is recorded in the package's `VERSION_MANIFEST.md`. To check out the branch:
  ```
  git clone --branch c2/reproduction-handoff-20261203 https://github.com/justinbrianhwang/MARSHAL.git <PARENT>/MARSHAL_c2_exp_wt
  cd <PARENT>/MARSHAL_c2_exp_wt
  git checkout <commit from VERSION_MANIFEST.md>      # optional: pin the exact reviewed commit
  git log -1 --format=%H                              # the commit you are on
  python c2_stage4/handoff/setup_sibling_layout.py --carla-root <CARLA 0.9.16 install>
  ```

**Things to know about the GitHub route:**
- **The folder name `MARSHAL_c2_exp_wt` is required,** because several scripts resolve paths relative to it.
- **`setup_sibling_layout.py`** creates `<PARENT>/MARSHAL_area_all/reports/...`, `<PARENT>/MARSHAL_pilot_wt/marshal_bench/` and the `Town03.xodr` map, and checks every file against the experiment's hashes. It writes code only; the shipped reference tables and logs used by path A come only with the Drive package (`c2_stage4/e4/...`, `c2_stage4/replication/*.csv`).
- **Path A needs the Drive package's logs.** Paths B and C need only the code, the models of Section 3 and a CARLA install.
- **Machine paths.** The frozen recogniser configs, the frozen Stage-2 records and the development and pilot scripts keep the absolute paths of the machine the experiments ran on (for example `pose_python`). They are left unchanged as provenance and so that the frozen hashes hold. `prepare_configs.py` (§4) writes local copies with your own pose Python; the guide's commands use `$PY` from `env.local.sh`.
- **Line endings.** `.gitattributes` checks out the frozen trees with the experiment's CRLF endings on every platform, so `FREEZE_SHA256.txt` and the evaluator's import-time hash check hold. Shell scripts are checked out with LF.
- **Model files.** The two trained recognition models (`c2_stage4/recog/models/gesture_net_dev.pt`, `c2_stage2/recog/frozen/gesture_model_runtime.pkl`) are not in Git. Copy them from the Drive package; their SHA-256 values are in Section 3.

**Frozen and later code.**
- The frozen Stage-4 implementation is every file in `c2_stage4/replication/FREEZE_SHA256.txt`, plus the runner and the configs of `c2_stage3/configs` and `c2_stage4/configs`.
- `c2_stage4/postaudit/` is later work (shadow-only arm, colour-order fix, precaution-floor switch, decision-rule testbed). No reported Stage-4 result used it.

## 1. Environment (as used)

Recorded on 2026-12-02 with the commands in `VERIFICATION_LOG.md`. On 2026-12-02/03, new environments were installed from the files below on the same machine (not on another computer); the result is in `VERIFICATION_LOG.md`.

| item | value |
|---|---|
| OS | Windows 11 Pro (10.0.26300), x64 |
| GPU / driver | NVIDIA GeForce RTX 5090, 32 GB, driver 616.56 |
| CUDA (PyTorch build) | 12.8 |
| Simulator | CARLA 0.9.16 prebuilt (`CarlaUE4.exe`), Town03 |
| Shell | Git Bash (the `.sh` scripts are POSIX `sh`) |
| Runner environment (`PY`) | Python 3.12.13 (conda-forge); carla 0.9.16 wheel (cp312), torch 2.11.0+cu128, torchvision 0.26.0+cu128, numpy 1.26.4, scipy 1.17.1, opencv 4.11.0, Pillow, shapely, matplotlib |
| Pose sidecar environment (`POSE_PY`) | Python 3.10.20, mediapipe 0.10.21 |
| Workbook only (`PY_XLSX`) | any Python with openpyxl (used: 3.13.11, openpyxl 3.1.5) |

**Creating the environments** (files in `c2_stage4/handoff/env/`):
```
conda create -y -p <ENVS>/runner python=3.12.13
<ENVS>/runner/python -m pip install -r c2_stage4/handoff/env/runner_requirements.txt
<ENVS>/runner/python -m pip install "$CARLA_ROOT/PythonAPI/carla/dist/carla-0.9.16-cp312-cp312-win_amd64.whl"
#   wheel SHA-256 b4700a1cfff8a9bda1018a233b25045ce6e00a7b180b8bd0edea6366c3f7c9eb (the one used)
conda create -y -p <ENVS>/pose python=3.10.20
<ENVS>/pose/python -m pip install -r c2_stage4/handoff/env/pose_requirements.txt
```
- **One OpenCV distribution.** The working pose environment had both `opencv-contrib-python` 4.11.0.86 and `opencv-python` 4.13.0.92 installed; both provide the `cv2` module, and the module actually imported was 4.11.0 (the contrib build that mediapipe requires). The list now keeps only `opencv-contrib-python==4.11.0.86`. Installed with pip's normal resolver into a new environment (user site-packages disabled), it gives `cv2` 4.11.0, mediapipe 0.10.21, numpy 1.26.4, a clean `pip check`, and a working pose estimator (2026-12-03).
- `runner_requirements.txt` and `pose_requirements.txt` are the pip freezes of the two environments used, with four changes:
  - local build paths for `packaging` are replaced by the version number;
  - carla is installed from the CARLA install, as above;
  - `torch_scatter` is dropped, because only controllers this package does not run import it.
  - the duplicate `opencv-python` 4.13.0.92 is dropped from the pose list (see above).
- The full exports of the working environments are kept for reference (`*_conda_export.txt`, `*_pip_freeze.txt`).
- The result of installing from these files on this machine, into new environments, is in `VERIFICATION_LOG.md` (post-audit section).

**Environment check** (prints the versions in the table above; it fails if a package is missing):
```
$PY -c "import sys, torch, torchvision, numpy, scipy, cv2, shapely, carla, importlib.metadata as m; print(sys.version, torch.__version__, torch.cuda.is_available(), m.version('carla'))"
$POSE_PY -c "import mediapipe; print(mediapipe.__version__)"
```

**Simulator settings, set by the runner.**
- Synchronous mode with a fixed step of 0.05 s (20 Hz).
- Start the server with:
  ```
  CARLA_0.9.16/CarlaUE4.exe -carla-rpc-port=2000 -quality-level=Epic -windowed -ResX=640 -ResY=480
  ```
- The window size does not affect the sensors.
- No additional maps or plug-ins are needed: Town03 is stock, and the officer is a stock walker with scripted bone poses.

## 2. Folder layout

The code resolves several inputs relative to the parent folder, so the package must keep this layout:

```
<PARENT>/
  MARSHAL_c2_exp_wt/              code, configs, frozen models, Stage-4 logs (this guide: c2_stage4/handoff/)
  MARSHAL_area_all/reports/       region evaluator, reference evaluator, directive manager, hosted-call client
  MARSHAL_pilot_wt/marshal_bench/ imported by the hosted-call client
  CARLA_0.9.16/                   shipped: only CarlaUE4/Content/Carla/Maps/OpenDrive/Town03.xodr (read by the region
                                  evaluator); for paths B and C put the full CARLA 0.9.16 install here and set CARLA_ROOT
  Models/NEAT/neat/               NEAT checkpoints (path C only; not in the package)
```

**Integrity check** of the unpacked package (every file listed in `HANDOFF_MANIFEST.csv`, by size and SHA-256):
```
$PY MARSHAL_c2_exp_wt/c2_stage4/handoff/verify_manifest.py <PARENT>
```

**One required code file is not in the package: `marshal_bench/utils/carla_api_compat.py`.**
- Every runner and scenario imports it.
- The packaging rule excludes any file whose name contains "api" or "key", so this code file was left out with the credential-like names.
- **Where the workspace came from.** It was copied on 2026-11-27 from the public repository at commit `6a4c1686289e10605eff19ec5046728fdc459b93`. This file was unmodified at that commit (`c2/provenance/SOURCE_PILOT_WT_STATE.txt`), and its SHA-256 then was `92e434f9f5cddd6db246f28f85b69bb5e9037b61f6302096aca6bb257897c0ec` (`c2/provenance/BASELINE_COPY_SHA256.txt`, line 118).
- **To restore it** (downloads the file at that commit from the public repository, checks its SHA-256 against the copy used in every run, scans it for credential-like patterns, and writes it into both `marshal_bench/utils/` folders):
  ```
  $PY c2_stage4/handoff/restore_compat_module.py                 # or: --git <local clone of the repository>
  ```
  - Accepted hashes: `ad06c88a4d41d84ad0d7f3587e2e4607b2f81de8eaf4586af462c2212919edd0` with LF line endings (as stored in the repository), and `92e434f9f5cddd6db246f28f85b69bb5e9037b61f6302096aca6bb257897c0ec` with CRLF endings, which is the file the script writes.
  - The copies in the experiment workspace had this CRLF hash on 2026-12-02, so the restored file is byte-identical to the one used.
- **Which paths need it:** without it, paths B and C fail at import (`ModuleNotFoundError: marshal_bench.utils.carla_api_compat`). Path A does not need it.

- `HANDOFF_MANIFEST.csv` (package root) lists every shipped file with its SHA-256.
- `HANDOFF_EXCLUDED.csv` lists what was left out and why: camera frames, debug images, earlier-stage data, and the gesture-net development set.

## 3. Data, models and checkpoints

| item | used for | file | SHA-256 | how to obtain |
|---|---|---|---|---|
| Temporal gesture net (frozen) | inference (Stage-4 channel) | `c2_stage4/recog/models/gesture_net_dev.pt` | `6584f2f6fb92b3e5af45b0c8bf129768624df66c4327a124ae7e5a1285215aa3` | shipped |
| Pose-gesture model (runtime export) | inference (near range, ≥ 80 px) | `c2_stage2/recog/frozen/gesture_model_runtime.pkl` | `51273b47e78bdead9c83d7090f6146f4e50cf84880bde0af0760c34a105f01fc` | shipped |
| Person detector RetinaNet R50-FPN v2 (COCO) | inference | `~/.cache/torch/hub/checkpoints/retinanet_resnet50_fpn_v2_coco-5905b1c5.pth` | `5905b1c544219215e544dbe319720397bc4e68de61a733a59350d7976645b769` | downloaded by torchvision on first use (`https://download.pytorch.org/models/retinanet_resnet50_fpn_v2_coco-5905b1c5.pth`) |
| ResNet18 ImageNet | gesture-net training only | `~/.cache/torch/hub/checkpoints/resnet18-f37072fd.pth` | `f37072fd47e89c5e827621c5baffa7500819f7896bbacec160b1a16c560e07ec` | downloaded by torchvision (`https://download.pytorch.org/models/resnet18-f37072fd.pth`) |
| MediaPipe Pose (complexity 1) | inference (pose sidecar) | inside the mediapipe 0.10.21 wheel | n/a | `pip install mediapipe==0.10.21` |
| Hosted VLM `Qwen/Qwen2.5-VL-72B-Instruct` | inference (authority / facing / signal call) | Hugging Face router `https://router.huggingface.co/v1/chat/completions` | n/a | your own token in `HF_API_KEY`. The router does not pin a model revision, so the served model can change. Every reply used in the reported runs is recorded in `recognition_log.jsonl` (`call` records) |
| NEAT encoder / decoder | NEAT driving system (path C) | `Models/NEAT/neat/best_encoder.pth`, `best_decoder.pth` | `49def3c7605306e736d2ca99c3b6e49314801734c0737042d0319e849fd51cb3`, `2c7edfa3547f0a228641577b8edf29c2f82a8c204fd034867f263650814a35f1` | not shipped. `$PY c2_stage4/handoff/fetch_neat.py` clones `https://github.com/autonomousvision/neat` at commit `349878952bca75970f1f7ab36f27995ba352aa6f` (the source used, no local changes) into `Models/NEAT/src/`. It downloads the official archive `https://s3.eu-central-1.amazonaws.com/avg-projects/neat/models.zip` (818,775,753 bytes, SHA-256 `57d9caaea3c4007eafba62f4d975ea092971b59f6532bfd59c920dc858c60e3c`) and extracts the two files into `Models/NEAT/neat/`, checking every hash |
| Qwen2.5-VL driving system | VLM driving system (path C) | same hosted model and token | n/a | `HF_API_KEY` |
| Stage-4 episode logs | re-analysis | `c2_stage4/e4/{rep,pilot2,pilot3,pilot4}/`; hand-off checks: `handoff_smoke_*` | per file in the manifest | shipped (camera frames not shipped) |
| Gesture-net development set | retraining only | `c2_stage4/recog/devset/` | per file in the Stage-4 share package | Stage-4 share package (not in this hand-off) |

**Training, selection and freeze records:**
- `c2_stage4/recog/MODEL_FREEZE_DEV.md`: frozen net, rejected candidate, and thresholds 0.95 / 0.50 / 0.55 chosen on validation only.
- `c2_stage4/recog/gesture_net.py`: model definition and split. Train/validation come from development sources, with validation as a 15% hash-by-episode split. Test is the Stage-3 main runs, plus one Town03 development seed held out.
- `c2_stage4/recog/TRAIN_LOG.txt`: training log.
- `c2_stage2/recog/frozen/FROZEN_RECOGNISER*.md`: the pose-gesture model and its runtime export, produced by `c2_stage2/recog/export_runtime_model.py`.

**What is learned and what is fixed:**
- The driving systems are run unmodified: no driving-model weights were changed.
- The recognition side does include trained models: the gesture net, the pose-gesture model and the pretrained detector.
- Retraining is not needed for any path in this guide.

**Credential.**
- The hosted calls read the token from `HF_API_KEY` (or `HUGGINGFACEHUB_API_TOKEN` / `HUGGING_FACE_HUB_TOKEN`).
- Without a token the framework makes no hosted call, so authority is never confirmed and the framework can only apply the precautionary SLOW. This was observed in the package-internal check (`VERIFICATION_LOG.md` PA9: 0 hosted calls; D4 at officer STOP G1). Such a run checks execution and logging only and is not comparable to the reported results. A credentialed framework run inside the package was not done.
- Never put a token in a file inside the package.

## 4. Local settings

```
cd <PARENT>/MARSHAL_c2_exp_wt
cp c2_stage4/handoff/env.example.sh c2_stage4/handoff/env.local.sh
# edit env.local.sh: PY, POSE_PY, PY_XLSX, CARLA_ROOT
export HF_API_KEY=...        # paths B and C only
```

The recogniser configs name the pose-sidecar Python by absolute path (`pose_python`). The command below writes local copies under `c2_stage4/handoff/local_configs/` in which only that field differs from the frozen file:
```
$PY c2_stage4/handoff/prepare_configs.py
```
It prints the SHA-256 of each frozen source, to compare with `c2_stage4/replication/FREEZE_SHA256.txt`.

**Freeze check** (the file has Windows line endings):
```
tr -d '\r' < c2_stage4/replication/FREEZE_SHA256.txt | sha256sum -c -
```
Every line must end in `OK`.

## 5. Path A: re-analysis from the shipped logs

```
sh c2_stage4/handoff/reanalyse.sh
```

**What it does:**
1. Copies the shipped tables to `c2_stage4/handoff/out/reference_tables/`. It refuses to run if that folder already exists.
2. Runs `c2_stage4/replication/run_all_analyses.sh`: paired statistics, frozen evaluators, recognition bands (both truth definitions), latency chain, Section-9 replay checks, association, the Section-12 table and the figures.
3. Compares every regenerated table with the snapshot, cell by cell, with numeric tolerance 1e-9.

**Success:** the script ends with `all tables match` and exit code 0.

**Typical failure:** if the region evaluator cannot be imported, `c2/e3/metrics_e3.py` prints `region evaluator unavailable: ...` and the area grades come out empty. The comparison then reports `DIFF replication/EVAL_FROZEN.csv`. Check the folder layout (Section 2), in particular `CARLA_0.9.16/` and `MARSHAL_area_all/reports/area_all_v07/eval/`.

**Where the key numbers come from:**

| number in `c2_stage4/report/C2_STAGE4_REPORT.md` | table | script |
|---|---|---|
| paired line distance, sign / Wilcoxon tests, crossed-or-no-STOP | `replication/REP_STATS.csv`, `REP_PAIRS.csv` | `replication/rep_analysis.py` |
| strict v2, area grade, mref class, spatial stopping, valid release | `replication/EVAL_FROZEN.csv`, `EVAL_FROZEN_COUNTS.csv` | `replication/eval_frozen.py` (frozen evaluators) |
| recall by distance / pixel band | `replication/RECOG_BANDS.csv`, `RECOG_EPISODES.csv` | `replication/recog_bands.py` |
| Section-12 table | `replication/STAGE_COMPARISON.csv` | `replication/stage_table.py` |
| Section-9 selector check | `replication/R9_SELECTOR_CHECK.csv`, `R9_EPISODES.csv` | `replication/r9_analysis.py` |

An independent recomputation of 16 report claims (different code, same logs) is in `c2_stage4/verify/VERIFY_S4.csv`, with the resolution of its two mismatches in `c2_stage4/verify/RESOLUTION.md`.

## 6. Path B: minimal driving check

1. **Start the simulator** and wait until the window shows the map (about 20 s):
   ```
   "$CARLA_ROOT/CarlaUE4.exe" -carla-rpc-port=2000 -quality-level=Epic -windowed -ResX=640 -ResY=480 &
   ```
2. **Restore the compatibility module** (Section 2) and **write the local configs** (Section 4), once.
3. **Run the check** with a seed not used in any reported experiment (recorded checks: 904 in the original tree, 905 inside a built package; see `VERIFICATION_LOG.md`). The script first runs one discarded warm-up episode:
   ```
   sh c2_stage4/handoff/smoke.sh <seed>
   ```

**Episodes run:** system PID; scenarios `gs_stop` (officer gives STOP) and `gs_absent` (no officer); two arms.

| arm | runner arguments | meaning |
|---|---|---|
| A | `--conditions A --source privileged` | original driving system alone; receives no directive, control passed through |
| D4 | `--conditions C --source observed --recognizer <local copy of RECOGNISER_V7_DEV_P4_FEASIBILITY.json>` | frozen Stage-4 framework (camera-based) |

The runner is `c2_stage4/runner/run_s4.py`. It starts one child process per episode and resets the world before each.

**Outputs:**
- Raw logs: `c2_stage4/e4/handoff_smoke_<seed>/{_warmup,A,D4}/s4_*/`. Section 8 lists the files.
- Shipped recorded checks:
  - `c2_stage4/e4/handoff_smoke_904/`, run in the original tree;
  - `c2_stage4/e4/handoff_pkg_smoke_905/`, run inside a built package.
- Step exit codes: `c2_stage4/handoff/out/SMOKE_<seed>_status.txt`.
- Evaluation: `c2_stage4/handoff/out/SMOKE_<seed>.csv`, written by `c2_stage4/handoff/smoke_eval.py`. To re-check a shipped run without the simulator:
  ```
  $PY c2_stage4/handoff/smoke_eval.py c2_stage4/e4/handoff_smoke_904/A c2_stage4/e4/handoff_smoke_904/D4 --design c2_stage4/handoff/designs/smoke.json --seeds 904 --out /tmp/s.csv
  ```

**Every episode run goes through `c2_stage4/handoff/run_checked.py`.** The frozen runner exits 0 even when an episode crashes. This wrapper:
- exits non-zero on a child crash, timeout or missing row, or an exception;
- refuses an output folder that already holds a planned episode.

**What `smoke_eval.py` checks.** Exit code 0 only if every check passes. It reports four separate statuses per episode, plus behaviour.

| status | fails when |
|---|---|
| run | no `c2_row.json`, exception, no termination, strict verdict INVALID (scenario setup check), or a stop scenario without area grade (region evaluator not loaded) |
| log | telemetry not bound to one episode (`world_frame` must rise by exactly 1 and sim time by exactly 0.05 s per tick, from 0.05 s; the camera frame must stay 0–20 frames behind; the world clock must follow the frame number; the telemetry must end at the scenario's recorded last step); evidence files that are symbolic or hard links; intervention log or telemetry missing, empty or not valid JSON; a tick with a malformed, non-finite or out-of-range control (a vector of exactly 3 numbers; throttle and brake in [0, 1], steer in [-1, 1]); `control_finite` missing or false; duplicate or out-of-order times; **any** intervention-log tick without a telemetry tick at the same sim time, or the reverse (the runner writes both on every step); logged `output_control` differing from the control sent to the simulator (`raw_*`) beyond the logging precision (3 decimals for throttle and brake, 4 for steer) |
| identity | the folder name, `metadata.json` and `c2_row.json` disagree; or system, scenario, condition, source, seed, controller, recogniser config (ignoring the machine-local `pose_python`) or adapter policy differ from the design file `c2_stage4/handoff/designs/smoke.json` |
| requirement | condition A (always pass-through, whatever the design file says) or another pass-through arm shows any directive or changed control; any directive or changed control in a no-officer scenario |
| design | a planned arm × scenario × seed cell is missing or duplicated; an unplanned episode is present; a run folder is empty; a run or episode folder is a link or junction, or lies outside its run folder |

**Behaviour is reported, never a failure.** For example, arm A driving through the STOP is a valid result.

**Limit.** These are consistency checks against corruption and accidental mixing, not authentication. A deliberate rewrite of every identity field (for example relabelling a whole episode as another seed) passes; the provenance of the shipped logs rests on `HANDOFF_MANIFEST.csv`.

Regression tests for these checks: `c2_stage4/handoff/tests/test_smoke_eval.py` (45 cases) and `tests/test_run_checked.py` (9 runner cases). Their results are in `VERIFICATION_LOG.md`.

**If an episode is INVALID.** The first episode after a simulator start can fail the scenario's own setup check, for example `gesture not rendered: crl_hand__R rotated only ...` or `approach_c2 scene mismatch`. The strict evaluator then marks it INVALID. Rerun the whole check with a new seed; this happened once (`VERIFICATION_LOG.md`, before the warm-up episode was added). A behavioural failure is different: it is a valid episode with a FAIL verdict, and it is never rerun.

## 7. Path C: full rerun (best effort)

- **Not an exact re-execution.** Local code, configurations and models are frozen and hash-checked, but the hosted Qwen2.5-VL-72B model is called by name without a pinned revision, so a rerun may get a different model build. Equality with the reported recognition stream therefore cannot be established; the recorded replies support re-analysis (path A) only.

```
. c2_stage4/handoff/env.local.sh
$PY c2_stage4/handoff/prepare_configs.py
export CFG3=c2_stage4/handoff/local_configs/stage3 CFG4=c2_stage4/handoff/local_configs/stage4
export REP_OUT=c2_stage4/e4/rep_rerun                 # never the shipped c2_stage4/e4/rep
sh c2_stage4/replication/run_rep.sh > rep_rerun.log 2>&1     # exit 1 if any episode failed at infrastructure level
sh c2_stage4/replication/rerun_rep_failed.sh                 # reruns only infrastructure failures (exception / no row)
$PY c2_stage4/replication/check_complete.py --root $REP_OUT  # must report "problems: 0"
$PY c2_stage4/handoff/smoke_eval.py $REP_OUT/S3 $REP_OUT/C4 $REP_OUT/D4 $REP_OUT/N4 $REP_OUT/R9 \
    --design c2_stage4/handoff/designs/replication.json --out $REP_OUT/EPISODE_VALIDATION.csv --quiet
```
`run_all_analyses.sh` reads `c2_stage4/e4/rep`. To analyse a rerun, move the shipped folder aside and put the rerun in its place.

- **Arms, seeds and order** are in `c2_stage4/replication/ANALYSIS_PLAN.md`, and the frozen file hashes in `FREEZE_SHA256.txt`.
- **`run_rep.sh`:**
  - refuses an existing `REP_OUT` (set `RESUME=1` to continue an interrupted run; finished episodes are then kept);
  - records every arm call's exit code in `$REP_OUT/RUN_STATUS.txt`;
  - ends with the completeness gate and the episode validator (`designs/replication.json`).
- **Gates.**
  - `check_complete.py` requires all 144 + 27 planned folders to exist and be valid, and no unplanned folder.
  - `run_all_analyses.sh` runs that check first and stops if it fails.
  - The analyses skip invalid episodes, so never run them without the check.
- **Infrastructure failures** (exception set, or no row) are rerun with identical arguments by `rerun_rep_failed.sh`. The failed copies are kept under `${REP_OUT}_failed/`.
- **Behaviour failures are never rerun.**
- **The shipped replication** was run on 2026-12-01 with the earlier version of these scripts (`c2_stage4/postaudit/history/run_rep_v1_20261202.sh`), into `c2_stage4/e4/rep`.
  - Its 171 episodes pass the current validator: 98,999 ticks, all matched, 0 mismatches (`c2_stage4/postaudit/revalidation/`).
- **Re-execution status:** the full rerun was not executed for this guide. The 2026-12-01 execution is the one reported.

## 8. Outputs and how to read them

Per episode folder `s4_<source>_<system>_<scenario>_<condition>_s<seed>/`:

| file | content |
|---|---|
| `c2_row.json` | summary; `exception` null and `terminated_reason` set means valid |
| `strict_telemetry.json` | per tick: sim time, wall clock, world frame, ego state, raw and read-back control, scoring geometry (evaluation only) |
| `scene_trace.jsonl` | officer bones and positions (evaluation only) |
| `c2_intervention/intervention_log.jsonl` | per tick: directive state, `model_control`, adapter record, `output_control` |
| `c2_intervention/recognition_log.jsonl` | channel records: `obs` (capture time `tau`, delivery time `rho`, class, box), `call` (hosted-call latency), `state` (directive transitions) |
| `frames/`, `frames_ego/`, `model_debug/` | images (not shipped) |

Arms in `c2_stage4/e4/rep/`: S3, C4, D4, N4. See Section 9 for what N4 is.

## 9. Known issues (read before interpreting results)

1. **N4 is not a no-intervention arm.**
   - N4 runs the Stage-4 channel with policy `none`. This disables the precautionary SLOW only.
   - Accepted STOP directives still brake through the Stage-3 reactive adapter (`c2_stage4/framework/controller_s4.py:29-43`). The adapter changed control in 18 of the 36 N4 replication episodes.
   - The analysis plan required N4 to pass the model's control unchanged. That check was not run before reporting, and it fails.
   - So **D4 − N4 is not "framework vs original model"**. The original model alone is condition A (path B).
   - Details and the corrected wording: `c2_stage4/erratum/STAGE4_ERRATUM_20261202.md`.
2. **Recognition input has red and blue swapped.**
   - The ego camera callback already converts BGRA to RGB (`marshal_bench/scenarios/_common.py:984`). The recognition worker reverses the channels again (`c2_stage4/framework/recognition_channel_v7.py:193`; same in `c2_stage3/framework/recognition_channel_v6.py`).
   - So the detector, pose model, gesture net and hosted call all receive BGR images, while the gesture net was trained on correctly ordered images.
   - Every observed-source Stage-3/4 result was produced this way. The results are reported as measured; the size of the effect is being measured separately.
3. **Live arms ran Reactive Control (condition C), not the selector.**
   - The selector (condition E) ran only in the Section-9 replays.
   - With no DETOUR directive the two are equivalent (0 violations on 3,233 replay ticks), but live logs carry no `selected` field.
4. **Base systems do not all share the C2 camera.**
   - The Qwen2.5-VL driving system uses the same dash-camera frame (downscaled).
   - NEAT uses its own three cameras.
   - PID uses no camera.
5. **The simulator waits for some work.**
   - The world steps only after the controller returns. Recognition inference itself runs asynchronously.
   - Real-time pacing sleeps up to 0.25 s per tick so that simulated time does not outrun wall time.
   - The VLM driving system's own HTTP query blocks its tick.
6. **Credential.** Without a token the framework runs with failing hosted calls (Section 3).
7. **Silent evaluator fallback.** `c2/e3/metrics_e3.py` prints a warning and returns empty area grades when the region evaluator is missing. Paths A and B detect this.
8. **Hosted model revision.** The Hugging Face router serves `Qwen/Qwen2.5-VL-72B-Instruct` without a pinned revision, so a rerun may get a different model build. The replies of the reported runs are in the logs.
9. **Statistical units.** The planned paired tests treat the 27 stop-scenario pairs as independent, while seeds are reused across systems and scenarios. A post-hoc sensitivity analysis at the system × scenario cell level is in `replication/CLUSTER_SENSITIVITY.csv` and in report §3.
10. **Evaluator provenance.**
    - The evaluator layers have hashes recorded before the replication, and the package ships each record:
      - `MARSHAL_area_all/reports/green_stop_final/package/MARSHAL_CL_DSN_Final_20261122/05_Reproducibility/Evaluator_Hashes.txt`: area-0.8-gs-cl, 2026-11-22;
      - `.../MARSHAL_DSN_CoreDefectClosure_20261125/01_Corrected_Evaluator/VERSION_MANIFEST.csv`: mref-1.1, 2026-11-25;
      - the import-time hash check of area-0.7;
      - the Stage-3 and 2026-11-27 package manifests for `metrics_s3.py` and `metrics_e3.py`.
    - `replication/eval_frozen.py`, which only calls these layers, was written during the replication and has no earlier hash.
11. **Release under raw visual failures is not covered.**
    - The persistence analysis perturbs recorded observation streams after recognition.
    - Whether a detector or tracker failure (missed boxes, identity switch, a false outward-moving track) can make the channel emit a releasing LOST_EXIT or RETARGET is not tested.
    - Camera frames are not shipped.
12. **The stopping boundary comes from the simulator map.**
    - In the observed-source arms the directive itself comes only from the camera: no officer position, gesture label or target relation is read.
    - But the controller locates the stopping boundary from the simulator's road map. At setup it walks the lane waypoints to the first junction entry ahead, and uses the distance to that point in the stopping profile (`c2_stage2/framework/controller.py:69-80`, `_map_boundary`; the distance is `_d_front` in `c2/adapters/controller.py`).
    - This is map knowledge, not the evaluator's stop-line label. A real vehicle would need an HD map or line detection for it.
    - The setup event in `intervention_log.jsonl` says `privileged_directive: true` for these runs. That is a stale label (`condition != "A"`), not privileged directive input (`metadata.json`: `privileged_directive: false`; `c2_row.json`: `privileged_ground_truth_provided: false`).
