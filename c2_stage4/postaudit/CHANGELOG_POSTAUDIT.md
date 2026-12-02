# Post-audit change record (2026-12-02/03)

## Starting state

- **Version control:** the workspace `MARSHAL_c2_exp_wt` is a plain copy, not a git repository. It was copied on 2026-11-27 from the public repository at commit `6a4c1686289e10605eff19ec5046728fdc459b93` (`c2/provenance/`), so identity is by SHA-256.
- **Package delivered 2026-12-02:** `MARSHAL_Handoff_C2_Stage4_20261202`, manifest SHA-256 `52a18d4dd12868826df688a532c58f3624629752d48462a588d4dc3e82ac2f0e` (6,551 files).
- **Frozen experiment code and configs:** `replication/FREEZE_SHA256.txt` is unchanged, and no file listed in it was modified.
- **Earlier reviews:** `_review/P0_FINDINGS.md` and `P0_RECHECK.md`, shipped verbatim.
- **Evaluators:** strict v2 (`c2_stage3/analysis/metrics_s3.py`), area-0.8-gs-cl and mref-1.1, with hashes in `HANDOFF_MANIFEST.csv`.

## Pre-change copies (`postaudit/history/`)

| file | SHA-256 |
|---|---|
| `postaudit/history/C2_RUNTIME_v1_20261202.md` | `0560537cf3fd0d2c41823969a979a29679255811a941a30b775ce709fdca4026` |
| `postaudit/history/HANDOFF_NOTE_v1_20261202.md` | `cdfb5cee620955d9bc894f5b878b2c7429df4835a44d9cf5c4fd15dd8111fdf0` |
| `postaudit/history/REPRODUCE_v1_20261202.md` | `0cd5e781d74784944b9cbfde2d80e2febf894d35944690e0124d42a4649fc46b` |
| `postaudit/history/REVIEW_RESPONSE_v1_20261202.md` | `95051ade86bdb89a9246e74edb2905d92f695532cc0b12377c564c5aaa9fbc3d` |
| `postaudit/history/VERIFICATION_LOG_v1_20261202.md` | `76ed3420d5ed302f83bbb75baeb913fcdb6f26fcf3cf3cf27e6781a3c7d7d647` |
| `postaudit/history/build_handoff_v1_20261202.py` | `2b4c58353f2f5d0bba6a29fa8a9aca692edec673e19adabb87f2154f4cd6d98e` |
| `postaudit/history/rerun_rep_failed_v1_20261202.sh` | `728637a77d5596c16bb7acc8038d45aa287518026ae7e237bd4ac26562508a33` |
| `postaudit/history/run_rep_v1_20261202.sh` | `6e217178ac42737151ae01760200f5110729562e58d2232f1c98d45e59e89352` |
| `postaudit/history/smoke_eval_v1_20261202.py` | `76737c80b34f97f3cb17b91f767f231e2f46b4faa65a6b7c413e90b333acd989` |
| `postaudit/history/smoke_v1_20261202.sh` | `d8d91a3fcb88402f0e7e7c141f48fb4efc4e9ba1169e6524c77e8b80f6054cce` |

## Changed or added

- **Hand-off:**
  - `smoke_eval.py`: rewritten validator;
  - `designs/*.json`;
  - `run_checked.py`;
  - `smoke.sh`: wrapper, step exit codes, quoted paths;
  - `restore_compat_module.py`, `fetch_neat.py`;
  - `env/*_requirements.txt`;
  - `trace/sitecustomize.py`: multiple prefixes and an allow-list;
  - `build_handoff.py`: ships the review originals, and fails on a forbidden name in Stage-4 files;
  - `tests/`.
- **Replication scripts:** `run_rep.sh`, `rerun_rep_failed.sh` and `run_all_analyses.sh`: wrapper, `REP_OUT`, required `PY`, quoted paths. `p1/run_p1_absent.sh`: wrapper and quoted paths.
- **Documents:** `REPRODUCE.md`, `HANDOFF_NOTE.md`, `C2_RUNTIME.md` (§11), `VERIFICATION_LOG.md` (post-audit section) and `REVIEW_RESPONSE.md` (round-1 table).
- **New experiment code** (not used by any reported Stage-4 result): `postaudit/framework/controller_pa.py`, `postaudit/framework/replay_rule_channel.py`, `postaudit/p2/` and `postaudit/tests/`.
- **New logs:** `e4/handoff_pkg_smoke_905/` (path B inside a built package).
- **Unchanged:** every reported Stage-4 number and every shipped episode log.
