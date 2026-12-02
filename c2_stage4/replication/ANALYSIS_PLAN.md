# Replication — pre-specified analysis plan (written before any replication episode ran)

**Frozen systems.** Code and config hashes are in `FREEZE_SHA256.txt`.
- **S3:** the Stage-3 frozen system (`c2_stage3/configs/RECOGNISER_V6_FROZEN.json` with `FrameworkControllerS3`).
- **D4:** the Stage-4 frozen candidate (`configs/RECOGNISER_V7_DEV_P4_FEASIBILITY.json`: v7 channel, F1/F2c/F3/F5, feasibility policy, STANDOFF 6.0 m).
- **C4:** the Stage-4 recognition with the existing Stage-3 precaution policy (`RECOGNISER_V7_DEV_P4_STAGE3.json`). This is Section 5 condition C; D4 is condition D.
- **N4:** the Stage-4 channel with policy `none` (`RECOGNISER_V7_DEV_P4_NONE.json`).
  - It never intervenes.
  - With this policy the controller also turns off the far-range precaution emission, so its recognition stream is not identical to D4's.
  - It is the model-alone reference under a comparable compute load, used to separate intervention effects from the driving model's own braking.

**Design.**
- Fresh seeds 301, 302 and 303, none used in development.
- Systems PID, NEAT and Qwen2.5-VL. Condition C, observed source.
- Scenarios: gs_stop, gs_occlusion, gs_stop_proceed (expected STOP) and gs_proceed (expected PROCEED).
- 4 arms × 3 systems × 4 scenarios × 3 seeds = 144 episodes.
- Interleaved: for each seed, system and scenario, the four arms run back to back. The arm order rotates with the seed (301: S3, D4, N4, C4; 302: D4, N4, C4, S3; 303: N4, C4, S3, D4).
- Infrastructure failures (no row, scene mismatch) are rerun with identical arguments and reported. No episode is dropped for its outcome.

**Power (by discordance, from pilot 2 seed 201, S3 vs D4 on the stop scenarios).**
- **Binary outcome** (crossed the line or no STOP): 0 of 6 pairs were discordant, so a meaningful exact McNemar test is not attainable at this size. The binary outcome is reported descriptively with exact counts.
- **Continuous outcome:** D4 − S3 minimum line distance was positive in 5 of 6 pairs (mean +3.7 m, SD about 3.8 m).
  - An exact sign test needs about 15 pairs for 80 % power at p(+) = 0.83, α = 0.05.
  - The design gives 27 stop pairs (3 systems × 3 scenarios × 3 seeds).

**Primary outcome (H1), stop scenarios:**
- Measure: the minimum distance to the painted stop line before the manager first leaves STOP. A cell with no STOP uses its whole-episode minimum. Larger is better; negative means crossed.
- Comparison: D4 vs S3, paired by (system, scenario, seed).
- Report: the mean and median paired difference with a 95 % bootstrap CI (10,000 resamples of pairs), the exact two-sided sign test, the Wilcoxon signed-rank test, and the matched-pairs rank-biserial effect size.

**Amendment, before any outcome was analysed.** A first 3-arm launch was stopped after 2 episodes, when arm C4 was added for the Section 5 comparison. Those episodes are archived in `e4/_aborted_rep_v1_3arm` and are not used.

**Secondary outcomes, reported with the same paired statistics and no multiplicity claim:**
- Onset → STOP acceptance time; onset → sustained stop.
- Binary line-crossing / no STOP: counts and exact McNemar.
- D4 vs N4 and S3 vs N4: the intervention effect over the model alone. N4 must apply the model's control unchanged on every tick; this is checked.
- D4 vs C4: the revised precaution policy against the existing one (Section 5, D vs C).
- gs_proceed: strict v2 verdict, and whether a STOP was accepted after the rendered arm lowered.
- Strict v2, area grade and mref are reported separately with the frozen evaluators. As found in development, strict v2 cannot credit stop scenarios under this approach geometry.

**H2 is reserved** and is not tested here.

**Order and stopping.**
- Seeds run to completion in order (301, then 302, then 303). If time runs out, the analysis uses every completed seed, and the number of seeds is stated.
- The Section 9 replay batch runs after the replication.

## Section 9 (Reactive Control vs Plan Patching), replayed streams

**Streams.** The observation streams of the 9 pilot-4 C4 stop cells (PID, NEAT and Qwen2.5-VL × gs_stop, gs_stop_proceed and gs_occlusion; seed 201) are replayed into:
- condition C (Reactive Control);
- condition D (Plan Patching);
- condition E (the action-conditioned selector).

That is 27 episodes. The directive state is recomputed by the frozen Stage-3 manager from the replayed observations.

**Checks and outcomes.**
- **Selector equivalence:** on every tick whose directive is STOP or SLOW, E must select REACTIVE / REACTIVE_HOLD, so E's adapter output must equal C's for the same inputs.
- **Outcomes:** the same stop-line measures as H1, compared descriptively (one seed).
- **DETOUR:** not exercised by these scenarios; it is reported separately from Stage 3.
- **No ground-truth route** is injected.
