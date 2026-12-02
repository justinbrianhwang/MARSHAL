# Frozen observation-based recogniser (E4 pilot)

Frozen 2026-11-28T15:00:12+09:00 before any E4 episode. Selected on development data (DEV-2 + DEV-3 corrected cells) only:
arm HYBT (learned pose-temporal gesture, h_min 80 px; causal per-track majority over single-frame and
temporal-crop VLM role/target replies). Selection rule: most prespecified recognition criteria passed on
DEV-2+DEV-3, ties broken by the lower false-STOP rate (HYBT h60 and h80 both pass R2, R2b, R4, R6; R3 rate
0.100 vs 0.084 -> h80). Gesture model trained on all DEV-2 + DEV-3 observations (labels from scoring-only
projections); the ID-PILOT sets and H2 were not used for selection.

| file | sha256 |
|---|---|
| `c2_stage2/recog/frozen/gesture_model.pkl` | b84a727c18f565f0806fdd2f4b0ceeb191b5066bb5eb9c439e60921239223813 |
| `c2_stage2/recog/frozen/RECOGNISER_CONFIG.json` | 181ed31ae0ed8867bc39bb374003e081f15edf9e9d124218b0d0a04b43bb724c |
| `c2_stage2/framework/recognition_channel.py` | ca9ed2db3fb3d3791688d6696adb86b89ada91556354260d6544bcb08eb0a81b |
| `c2_stage2/framework/selector.py` | fadd1aee7fe1a872717e73e34a7d15e81131a89f55f6123717452d716440c42c |
| `c2_stage2/framework/controller.py` | 102b6325cf6a38a6376c7fffc9e05023e2f64e687a33565b48ea12c6efe2c85c |
| `c2_stage2/recog/gesture_temporal.py` | ca163fa807d33b834ba03f453d30569ddf1c41261a8487628509b3f33218e70f |
| `c2/e2_round2/manager_v2.py` | 59da5fe8bafde7312488f01d50631fc124830fc09f2c5fa7ffa60f8648f7de28 |
| `c2_stage2/runner/run_s2.py` | 5b0f24d6822f5875f8627db56249ab45920e5718c09f274aa08ea2e27dff06d0 |
| `c2_stage2/E4_ENTRY_CRITERIA.md` | 43deb1102606db158389d87cedb1a439313e148eb14621a3fd9a64531a9e87b8 |
