# Frozen observation-based recogniser, version 3 (E4 pilot)

Frozen 2026-11-28T15:49:07+09:00 before any E4 episode; supersedes FROZEN_RECOGNISER_V2.md (kept). Plan and deviations: c2_stage2/E4_PILOT_PLAN_V3.md.

## Code and configuration

| file | sha256 |
|---|---|
| `c2_stage2/recog/frozen/gesture_model.pkl` | b84a727c18f565f0806fdd2f4b0ceeb191b5066bb5eb9c439e60921239223813 |
| `c2_stage2/recog/frozen/gesture_model_runtime.pkl` | 51273b47e78bdead9c83d7090f6146f4e50cf84880bde0af0760c34a105f01fc |
| `c2_stage2/recog/frozen/RECOGNISER_CONFIG_V3.json` | aaef4b507ded4bf25a3308195b3d8a7fba31802f86efff6aac907f59255ea94c |
| `c2_stage2/framework/recognition_channel.py` | 1ba20696333fe07e0abd4cd9df2862b76a2dd1001165dd22dde9e61259075d22 |
| `c2_stage2/framework/selector.py` | fadd1aee7fe1a872717e73e34a7d15e81131a89f55f6123717452d716440c42c |
| `c2_stage2/framework/controller.py` | 5af2546b598e99922c183ed38b60a1ce06e62742671e5e4d1b8109074859f671 |
| `c2_stage2/recog/gesture_temporal.py` | ca163fa807d33b834ba03f453d30569ddf1c41261a8487628509b3f33218e70f |
| `c2/e2_round2/manager_v2.py` | 59da5fe8bafde7312488f01d50631fc124830fc09f2c5fa7ffa60f8648f7de28 |
| `c2_stage2/runner/run_s2.py` | f0c6fd4b7b03f92ec9460a810833ae67f9e90a836778adbdd8846cdad8759d0d |
| `c2_stage2/recog/live_replay.py` | eebd40ef631a66b332ddf00d7e096ac25d5d175a684ffce217a6d5e605658db1 |
| `c2_stage2/recog/replay_state.py` | 653eae251597e1960ca34c48f0ea053cac4475f91355a2388e6ca9786abeffcb |
| `c2_stage2/recog/criteria_eval.py` | e5a853730b0bffd7ae259ab9e8890815b9216916d6251d722860dc8a8d5c2b78 |
| `c2_stage2/recog/score_s2.py` | cf82415acda07fc63ace25786ca552620b9783a15a6b5fda026842989a95ee67 |
| `c2_stage2/E4_ENTRY_CRITERIA.md` | 43deb1102606db158389d87cedb1a439313e148eb14621a3fd9a64531a9e87b8 |
| `c2_stage2/E4_PILOT_PLAN_V3.md` | fa4bfc98784d0941a788c8d473ddd0c2151cbce4126de7a5db0feddddd8470f6 |

## Gate evidence

| file | sha256 |
|---|---|
| `c2_stage2/recog/live_v3b/CRITERIA_DEV23.csv` | 7b3ef3d3ba1228b1794c43ba4b8273568f10e0649c4c85ca1e2c242320285a99 |
| `c2_stage2/recog/live_v3b/SELECTION_TABLE.csv` | d8667804130e84adb01fd44648301964e48a4e779a29c4446de8c7645bfd70ba |
| `c2_stage2/recog/live_v3b/DEV-2_HYBV_ROLE_QUERIES.csv` | 283dd32cd3b28d49bccdcb34a5fdffcf18a13737d9fe60cd89efc5266137873b |
| `c2_stage2/recog/live_v3b/DEV-3_HYBV_ROLE_QUERIES.csv` | bdffd6ba3ba3edb14568ad28563418f5a52b60b07559ded8cc04bfa8c99c39fe |
| `c2_stage2/recog/live_v3b/DEV-2_HYBV_VISION.csv` | c53d7a8e63943b4ebed849c01c23118de371e4adc2c8bf160511998d118b0364 |
| `c2_stage2/recog/live_v3b/DEV-3_HYBV_VISION.csv` | fd9a9b14b7c890417664aafd4800b7d915bf646186823c15a7f1b42d785413b7 |
| `c2_stage2/recog/live_v3b/DEV-2_HYBV_P3_W2_K0_PAR_qwen25.jsonl` | 6912cd01d6100eccb8a373103f97ab574f0951d582740995e20eb08726fbdf25 |
| `c2_stage2/recog/live_v3b/DEV-3_HYBV_P3_W2_K0_PAR_qwen25.jsonl` | 32c6f0650771db05f42f1bd0828aaddcafc2bb0cfc1054b648d373d5a414c38d |
| `c2_stage2/recog/live_v3b/DEV-2_observations.csv` | 0c31c4a8a1ccfb2970ad551002d3e48498cf97298ca01916a385a93f874fb763 |
| `c2_stage2/recog/live_v3b/DEV-3_observations.csv` | 76de0f7722f1e15b574cb7f1ed80bd2ac1fd27b1af97ab83cc46b278d521bd32 |
| `c2_stage2/recog/live_v3b/replay/DEV-2_REPLAY_HYBV_P3_W2_K0_PAR.csv` | 06186b7bd7cc7919db9799902deda6757b891e93a8130a3b32cfdc5d0e46ada4 |
| `c2_stage2/recog/live_v3b/replay/DEV-3_REPLAY_HYBV_P3_W2_K0_PAR.csv` | 35286cfe83fac0ac61303793ef222e50b86257ccbdfc25adb3c688d04f869258 |
