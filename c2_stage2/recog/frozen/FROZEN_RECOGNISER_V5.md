# Frozen observation-based recogniser, version 5 (E4 pilot)

Frozen 2026-11-28T16:27:51+09:00 before any E4 episode; supersedes FROZEN_RECOGNISER_V4.md (kept). Plan and deviations: c2_stage2/E4_PILOT_PLAN_V5.md. Literal pipeline: c2_stage2/recog/run_gate_v5.sh (run from MARSHAL_c2_exp_wt with Git Bash).

Combined directory hash = sha256 of the output of `find . -name PATTERN -type f | sort | xargs sha256sum` run inside the directory.

## Code, configuration, plan

| file | sha256 |
|---|---|
| `c2_stage2/recog/frozen/gesture_model.pkl` | b84a727c18f565f0806fdd2f4b0ceeb191b5066bb5eb9c439e60921239223813 |
| `c2_stage2/recog/frozen/gesture_model_runtime.pkl` | 51273b47e78bdead9c83d7090f6146f4e50cf84880bde0af0760c34a105f01fc |
| `c2_stage2/recog/frozen/RECOGNISER_CONFIG_V5.json` | c13f34316f508705267c6833912d675691c1a266d112916c57b0c73fc52014af |
| `c2_stage2/framework/recognition_channel.py` | 2e999dab6629238c77d00cda972e7d951bbc2f15b14d47ced88d6ddf851440e2 |
| `c2_stage2/framework/selector.py` | fadd1aee7fe1a872717e73e34a7d15e81131a89f55f6123717452d716440c42c |
| `c2_stage2/framework/controller.py` | 5af2546b598e99922c183ed38b60a1ce06e62742671e5e4d1b8109074859f671 |
| `c2_stage2/recog/gesture_temporal.py` | ca163fa807d33b834ba03f453d30569ddf1c41261a8487628509b3f33218e70f |
| `c2/e2_round2/manager_v2.py` | 59da5fe8bafde7312488f01d50631fc124830fc09f2c5fa7ffa60f8648f7de28 |
| `c2/e1_dev2/tracker.py` | 93058c8b774d1677be172ed9d84259e03c9f7d28026136b63cab6db54c7c39a2 |
| `c2_stage2/runner/run_s2.py` | f0c6fd4b7b03f92ec9460a810833ae67f9e90a836778adbdd8846cdad8759d0d |
| `c2_stage2/recog/live_replay.py` | 4413bdfac6a651c0fc8e13e8c3b6d83007fff9b4958c1ff366915b93504670ac |
| `c2_stage2/recog/select_live_config.py` | f5d97b5fa97b4d121f2776591a29ab6743bc1a1d27ea36c1b5ff1c137696f73c |
| `c2_stage2/recog/replay_state.py` | 516f81a11eb9d2ae1740b2c4a9780d4353b28431d7cfa8983cd97d566035b827 |
| `c2_stage2/recog/criteria_eval.py` | e5a853730b0bffd7ae259ab9e8890815b9216916d6251d722860dc8a8d5c2b78 |
| `c2_stage2/recog/score_s2.py` | cf82415acda07fc63ace25786ca552620b9783a15a6b5fda026842989a95ee67 |
| `c2/e1_dev2/score_recognition.py` | a345c14f99ad3e0ec13d6d3e69c51d92346d43aae0ccf05bcc6a7609510b2973 |
| `c2_stage2/recog/run_gate_v5.sh` | 736b5b03f27b172167c474eaf3af085cc42e28aa64720423a45c3d339c8ed480 |
| `c2_stage2/E4_ENTRY_CRITERIA.md` | 43deb1102606db158389d87cedb1a439313e148eb14621a3fd9a64531a9e87b8 |
| `c2_stage2/E4_PILOT_PLAN_V5.md` | 5469fa6b6a486e543122073d7e3625dbe2faded96bde1194eb248b15164dab44 |

## Raw inputs

| input | sha256 |
|---|---|
| `c2_stage2/recog/raw/DEV-2_TC6_qwen25.jsonl` | 0967ca11802954d978aa8ee8cb516b4bdaef61d64d706ddee5b9673f55daa4ca |
| `c2_stage2/recog/raw/DEV-3_TC6_qwen25.jsonl` | 2ac033e2e1f637137ddc8f3395110cdbaa9e49c27119f6ced92547ec821490b2 |
| `c2/e1_dev2/recognition/DEV-2_S8M_qwen25.jsonl` | 85ceb3346c0d09417f30b6e37048970c9c0baa60ec82fb381afd6cc9b00786a0 |
| `c2_stage2/recog/raw_s8m/DEV-3_S8M_qwen25.jsonl` | ec7ff7dfe89568905a81146006282817b83c3f359c94f0749e92d5d8f0229daf |
| `c2/e1_dev2/capture_v1/frame_manifest_DEV-2.csv` | 205add204ae7953ec95bdde90e461970ea3627460eb9b5ae3e78a87debedbd55 |
| `c2_stage2/recog/truth/frame_manifest_DEV-3.csv` | acc1f7d4ee972d13cc2b60250d67128879ad8c2b393376d4598bd498b0ef5102 |
| `c2_stage2/recog/pose/DEV-2` / `*.jsonl` (combined, 28 files; pose/det: top level, incl. the _excluded subfolder for det/pose) | df8af116296334c2914446e0073f9904a1eb0b9cf913299101006a3e2f2b7e62 |
| `c2_stage2/recog/pose/DEV-3` / `*.jsonl` (combined, 49 files; pose/det: top level, incl. the _excluded subfolder for det/pose) | e97054b0e0a2964cff563a757e5733ba8d17e7a05d9efd92440c807889712901 |
| `c2_stage2/recog/dense_det/DEV-2` / `*.csv` (combined, 28 files; pose/det: top level, incl. the _excluded subfolder for det/pose) | faa06152712ddfe7e71e4638c380d672de055da4d685690c2eb7c217eef9a1ff |
| `c2_stage2/recog/dense_det/DEV-3` / `*.csv` (combined, 49 files; pose/det: top level, incl. the _excluded subfolder for det/pose) | cda805d7a3c22eceefb12a31469d0460c7164a071e1847401e8ded8b6c9ae040 |
| `c2/e1_dev2/capture_v1/DEV-2` / `projections.jsonl` (combined, 28 files; pose/det: top level, incl. the _excluded subfolder for det/pose) | 9221a8ce3aec0152ba3915313e3b4da42f6854a51813a064b0074fd79862ba06 |
| `c2_stage2/capture2/capture_v2/DEV-3` / `projections.jsonl` (combined, 49 files; pose/det: top level, incl. the _excluded subfolder for det/pose) | 41a30ae2312088613966ea85e78ad8c9fa616131269fd3285c1071ecc2e8b155 |

## Derived gate evidence

| file | sha256 |
|---|---|
| `c2_stage2/recog/live_v5/CRITERIA_DEV23.csv` | e84d48e8606b18b7711e82583be1ed21434076d2a4eb871de231de3ff7c9f2f0 |
| `c2_stage2/recog/live_v5/SELECTION_TABLE.csv` | 136b4b833910884ee6c728ae56d86bb97fe83d9218b4e8b162b59115fcbdbfa1 |
| `c2_stage2/recog/live_v5/DEV-2_HYBV_ROLE_QUERIES.csv` | 78c360b5c8ba85d2f7b759178aac2cd2102a6b5146d06c5e183e45963ef70ab8 |
| `c2_stage2/recog/live_v5/DEV-3_HYBV_ROLE_QUERIES.csv` | 1591b88b5da907f33e037b0a33ea371c6012dd4ab9d36beeb466dc8b9445d2cf |
| `c2_stage2/recog/live_v5/DEV-2_HYBV_VISION.csv` | e484b04cf5747195217c4c71f7c34f04073eb21fcca10e993216b1c58fd4f4c8 |
| `c2_stage2/recog/live_v5/DEV-3_HYBV_VISION.csv` | aeddef09dedb05055318f401647b25c00408d10e0be8d3eabf2bfc73f03c7d3d |
| `c2_stage2/recog/live_v5/DEV-2_HYBV_P3_W8_K0_PAR_qwen25.jsonl` | fc294dc499ebf3fecf98a6cb9cc73017191e171d69e458b0eb09543f42e883f4 |
| `c2_stage2/recog/live_v5/DEV-3_HYBV_P3_W8_K0_PAR_qwen25.jsonl` | 8f1d839cf9be1fe312814377f3baff955778b634b2d5731e9595f8321572a8ec |
| `c2_stage2/recog/live_v5/DEV-2_observations.csv` | 9a35c3d4876fa86bcaebab39a580f6a2a719e4b80cca3484ca7c5ed3f569cdf6 |
| `c2_stage2/recog/live_v5/DEV-3_observations.csv` | 6bda7f03c1148f29bc94e1dd4cb9f973d142ce59b7445225c8667049bc396bc0 |
| `c2_stage2/recog/live_v5/replay/DEV-2_REPLAY_HYBV_P3_W8_K0_PAR.csv` | 5ab4783f611ba4351d337ec17095ebb8403770d799e9f846bce66c25a6bcf24d |
| `c2_stage2/recog/live_v5/replay/DEV-3_REPLAY_HYBV_P3_W8_K0_PAR.csv` | 580b43b605912c3f98adc39bc9cacd494add46b5591aea8e2c493ca08404e947 |
