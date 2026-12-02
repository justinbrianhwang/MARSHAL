# Frozen observation-based recogniser, version 4 (E4 pilot)

Frozen 2026-11-28T16:09:00+09:00 before any E4 episode; supersedes FROZEN_RECOGNISER_V3.md (kept). Plan and deviations: c2_stage2/E4_PILOT_PLAN_V4.md. Commands: c2_stage2/recog/live_v4/COMMANDS.md.

## Code, configuration, plan

| file | sha256 |
|---|---|
| `c2_stage2/recog/frozen/gesture_model.pkl` | b84a727c18f565f0806fdd2f4b0ceeb191b5066bb5eb9c439e60921239223813 |
| `c2_stage2/recog/frozen/gesture_model_runtime.pkl` | 51273b47e78bdead9c83d7090f6146f4e50cf84880bde0af0760c34a105f01fc |
| `c2_stage2/recog/frozen/RECOGNISER_CONFIG_V4.json` | c13f34316f508705267c6833912d675691c1a266d112916c57b0c73fc52014af |
| `c2_stage2/framework/recognition_channel.py` | 2e999dab6629238c77d00cda972e7d951bbc2f15b14d47ced88d6ddf851440e2 |
| `c2_stage2/framework/selector.py` | fadd1aee7fe1a872717e73e34a7d15e81131a89f55f6123717452d716440c42c |
| `c2_stage2/framework/controller.py` | 5af2546b598e99922c183ed38b60a1ce06e62742671e5e4d1b8109074859f671 |
| `c2_stage2/recog/gesture_temporal.py` | ca163fa807d33b834ba03f453d30569ddf1c41261a8487628509b3f33218e70f |
| `c2/e2_round2/manager_v2.py` | 59da5fe8bafde7312488f01d50631fc124830fc09f2c5fa7ffa60f8648f7de28 |
| `c2_stage2/runner/run_s2.py` | f0c6fd4b7b03f92ec9460a810833ae67f9e90a836778adbdd8846cdad8759d0d |
| `c2_stage2/recog/live_replay.py` | 719271ea66a24e87e574a667425c8c74ee91b779b0ee6da5e765e585b5655e8c |
| `c2_stage2/recog/select_live_config.py` | f5d97b5fa97b4d121f2776591a29ab6743bc1a1d27ea36c1b5ff1c137696f73c |
| `c2_stage2/recog/replay_state.py` | 653eae251597e1960ca34c48f0ea053cac4475f91355a2388e6ca9786abeffcb |
| `c2_stage2/recog/criteria_eval.py` | e5a853730b0bffd7ae259ab9e8890815b9216916d6251d722860dc8a8d5c2b78 |
| `c2_stage2/recog/score_s2.py` | cf82415acda07fc63ace25786ca552620b9783a15a6b5fda026842989a95ee67 |
| `c2/e1_dev2/score_recognition.py` | a345c14f99ad3e0ec13d6d3e69c51d92346d43aae0ccf05bcc6a7609510b2973 |
| `c2_stage2/E4_ENTRY_CRITERIA.md` | 43deb1102606db158389d87cedb1a439313e148eb14621a3fd9a64531a9e87b8 |
| `c2_stage2/E4_PILOT_PLAN_V4.md` | 50cbede0e5e45828676aebe97345b66cc9e820a12425ef956d9bee33ecd1d298 |
| `c2_stage2/recog/live_v4/COMMANDS.md` | 8e3f449d9adb6ebab76cbb952e8e09fbd40bd406f7e2a50d3736f2de727367c3 |

## Raw inputs

| file | sha256 |
|---|---|
| `c2_stage2/recog/raw/DEV-2_TC6_qwen25.jsonl` | 0967ca11802954d978aa8ee8cb516b4bdaef61d64d706ddee5b9673f55daa4ca |
| `c2_stage2/recog/raw/DEV-3_TC6_qwen25.jsonl` | 2ac033e2e1f637137ddc8f3395110cdbaa9e49c27119f6ced92547ec821490b2 |
| `c2/e1_dev2/recognition/DEV-2_S8M_qwen25.jsonl` | 85ceb3346c0d09417f30b6e37048970c9c0baa60ec82fb381afd6cc9b00786a0 |
| `c2_stage2/recog/raw_s8m/DEV-3_S8M_qwen25.jsonl` | ec7ff7dfe89568905a81146006282817b83c3f359c94f0749e92d5d8f0229daf |
| `c2/e1_dev2/capture_v1/frame_manifest_DEV-2.csv` | 205add204ae7953ec95bdde90e461970ea3627460eb9b5ae3e78a87debedbd55 |
| `c2_stage2/recog/truth/frame_manifest_DEV-3.csv` | acc1f7d4ee972d13cc2b60250d67128879ad8c2b393376d4598bd498b0ef5102 |
| `c2_stage2/recog/pose/DEV-2/*` (combined: sha256 of sorted per-file hashes, 28 files) | e7e9ca280f9722c7ee7840ece9278f2485451dfdddfdb32f765230e8e37c6a03 |
| `c2_stage2/recog/pose/DEV-3/*` (combined: sha256 of sorted per-file hashes, 48 files) | e2ac8f4fbf60293ba6e4f1b069c5093aafc8be3ed251b2888ef941ff49df9214 |
| `c2_stage2/recog/dense_det/DEV-2/*` (combined: sha256 of sorted per-file hashes, 28 files) | eec0e6e379ffdde044210c39bdd6d64df5e0a660f277b0ea7c6bb10ea0d78f89 |
| `c2_stage2/recog/dense_det/DEV-3/*` (combined: sha256 of sorted per-file hashes, 48 files) | 5312cc1b9e301b4b20a8fa411d6dc585abfbc163701671c065f07ef42a2662cf |

## Derived gate evidence

| file | sha256 |
|---|---|
| `c2_stage2/recog/live_v4/CRITERIA_DEV23.csv` | 7e79f48f4510e6562b4ac5544161c7c96bd6b617e70a750b80df602aa36d9ca0 |
| `c2_stage2/recog/live_v4/SELECTION_TABLE.csv` | 61d137d21d8adf4e91187ba33effb06f2110906d1d56f2973cc2dbd25426429d |
| `c2_stage2/recog/live_v4/DEV-2_HYBV_ROLE_QUERIES.csv` | 05927c323702bf02886dd87656ddccd9322435bb1d37e06254cc9dbbd9a42a69 |
| `c2_stage2/recog/live_v4/DEV-3_HYBV_ROLE_QUERIES.csv` | 3545623226c767b258249e760df8008fcc94277835e27928a4cd121c5ba467b9 |
| `c2_stage2/recog/live_v4/DEV-2_HYBV_VISION.csv` | c53d7a8e63943b4ebed849c01c23118de371e4adc2c8bf160511998d118b0364 |
| `c2_stage2/recog/live_v4/DEV-3_HYBV_VISION.csv` | fd9a9b14b7c890417664aafd4800b7d915bf646186823c15a7f1b42d785413b7 |
| `c2_stage2/recog/live_v4/DEV-2_HYBV_P3_W8_K0_PAR_qwen25.jsonl` | a919c1dcbf781b69171659c1ac89dc0924271a892bc0471291cef7bee39febca |
| `c2_stage2/recog/live_v4/DEV-3_HYBV_P3_W8_K0_PAR_qwen25.jsonl` | 7c69866d91221c0b96c04049708c81122fd8482f6ac7bdebdd5960477eda1bc1 |
| `c2_stage2/recog/live_v4/DEV-2_observations.csv` | e2ed9198f21c5e6a75df5e0127c57db0959e0a81171bfb01efd8f1fec05f47d7 |
| `c2_stage2/recog/live_v4/DEV-3_observations.csv` | e16a26fc9c18417fbaa52b5529e49b26708d5b52a616825a17a5c2574ad717cb |
| `c2_stage2/recog/live_v4/replay/DEV-2_REPLAY_HYBV_P3_W8_K0_PAR.csv` | 4740e4449c81b4a3df9987691a695f4be6aaaef52f4ab97677c2fb6c94c6f1df |
| `c2_stage2/recog/live_v4/replay/DEV-3_REPLAY_HYBV_P3_W8_K0_PAR.csv` | c061bd550844e6568ffcfe8efdaa67d87ff799b95e6b10fe35eab5d5d51cea75 |
