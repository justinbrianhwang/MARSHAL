# Stage-4 erratum (2026-12-02)

Found while building the reproduction package. The report as published on 2026-12-01 is kept as `erratum/C2_STAGE4_REPORT_as_of_20261201.md`, and the corrected text is in `report/C2_STAGE4_REPORT.md`. No episode was rerun and no number changed. What changed is the description and interpretation of arm N4, plus the known defects listed below.

## E1. Arm N4 is not "no intervention"

**What was stated.** The report (§2, §6, §8), the architecture figure and the 2026-12-01 slides described N4 as the original model with no intervention: recognition logged, control intervention and precautionary SLOW disabled. The analysis plan used D4 − N4 and S3 − N4 as "the intervention effect over the model alone". It also required that N4 apply the model's control unchanged on every tick, and said that this was checked.

**What the code does.** In `c2_stage4/framework/controller_s4.py:29-43`, policy `none` disables only the precaution paths (`far_mode` none, `emit_net_precaution` False). The reactive adapter stays in place: the Stage-3 `CautionReactiveAdapter` (`c2_stage3/framework/controller_s3.py:37-39`). An accepted STOP therefore brakes the vehicle.

**Evidence (replication logs `e4/rep/N4`):**
- 18 of 36 episodes have intervened ticks.
- Every one of the 3,921 intervened ticks is under an accepted STOP that is not precautionary.
- The pass-through check required by the plan was not run before reporting. It fails.

**Consequences:**
- **N4 = Stage-4 recognition + Stage-3 STOP response + no precaution.**
- **D4 − N4** compares the feasibility policy with precaution against the Stage-3 STOP response without precaution. It does not compare against the original model.
- **C4 − N4** isolates precaution under the Stage-3 policy.
- **S3 − N4** compares two recognisers, both with a reactive STOP response; S3 also has precaution.
- The original driving system alone (condition A) is not part of the replication. A minimal A-vs-D4 run is in `handoff/` (smoke test only).
- **Numbers that stand as measured:** every table and statistic. Only the label and interpretation of N4 change.

## E2. Recognition input has red and blue swapped (measured results stand; offline effect on the gesture net measured)

The ego camera callback converts BGRA to RGB (`marshal_bench/scenarios/_common.py:984`). The Stage-3 and Stage-4 recognition workers reverse the channels again before detection (`c2_stage3/framework/recognition_channel_v6.py`, `c2_stage4/framework/recognition_channel_v7.py:193`). The detector, pose model, temporal gesture net and hosted-call crops therefore all receive BGR. The gesture net's development set was built from correctly ordered images (`c2_stage4/recog/build_devset.py`).

All observed-source Stage-3/4 results were produced with this input. They are reported as measured.

**Offline effect on the gesture net** (`p1/colour_swap_eval.py`), STOP recall at p ≥ 0.95, correct vs swapped input:

| split | correct | swapped |
|---|---|---|
| validation | 0.844 | 0.803 |
| test | 0.639 | 0.604 |
| holdout | 0.822 | 0.746 |

Gesture accuracy on validation falls from 0.857 to 0.808. The effect on the detector, pose model, hosted call and closed-loop behaviour is not measured.

## E3. Live arms ran Reactive Control, not the selector

The architecture figure routed live control through the selector. The live replication arms ran condition C (Reactive Control); the selector (E) ran only in the Section-9 replays. For STOP, SLOW and none the two are equivalent: 0 selector violations on 3,233 replay ticks.

## E4. Other descriptions corrected

- **Inputs.** Besides the camera and ego speed, the controller uses:
  - the ego transform and bounding box (distance to the observed boundary);
  - the road map (junction entry);
  - hosted-call replies.
- **Timing.** "The simulator never waits for inference" holds for recognition. However:
  - real-time pacing sleeps up to 0.25 s per tick;
  - the VLM driving system's own query blocks its tick.
- **Shared camera.** Only the Qwen2.5-VL driving system uses the same camera frame as the framework. NEAT has its own three cameras, and PID uses none.
- **Section-9 replays.** The replay channel treats net-precaution SLOW as a gesture SLOW and uses the frozen v3 manager without F3/F5 (`c2_stage3/framework/replay_channel.py`). The replay comparison is therefore of mechanisms on recorded streams, not of the live D4 directive logic.

## Addendum, 2026-12-03 (post-audit)

**E1 confirmed independently.** An external audit and an independent review recount the N4 logs:
- 36 episodes;
- control changed in 18;
- 3,921 changed ticks, all accepted-STOP braking and none precautionary.

The validator re-check reproduces these numbers (`postaudit/revalidation/REPLICATION_171.csv`). The measured N4 numbers stay as reported.

**E5. C4 − N4 is not an identical-input effect.**
- C4 and N4 differ in more than the precaution policy: each arm's vehicle moves differently, so each camera sees a different approach. The recognition streams therefore differ between the arms.
- C4 − N4 (24/3 pairs) is the closed-loop effect of the whole precaution path, including how it changes what is recognised. It is not the effect of the policy on identical observations.
- The identical-input comparison of decision rules is in `c2_stage4/postaudit/p2/`.

**The original model alone, and a shadow-only arm.**
- Condition A is the original driving system with no recognition and no control change: 0 directive ticks and 0 changed ticks in every A episode checked.
- A shadow-only arm (recognition, manager and adapter running, control never changed) now exists (`c2_stage4/postaudit/framework/controller_pa.py`). Its runs are separate from the replication, under their own identifiers (`e4/p1pa/SH`).
