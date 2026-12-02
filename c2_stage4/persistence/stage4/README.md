# Recorded-stream persistence evaluation

This harness replays recorded observation arrivals through the frozen Stage-3 manager v3 at 0.05-second ticks. It uses
the C7 thresholds and the exact identity, ordering, exit-release, and retarget-release settings of channel v6. The
recorded streams and telemetry are never modified.

## Current evaluation

- Episodes: 267
- Episode/perturbation rows: 4272
- Original streams that accepted STOP: 198/267
- Incorrect STOP acceptances across all perturbations: 1550/4272
- Rows with unnecessary STOP persistence: 1513/4272
- Required manager-v3 regression before implementation: 26/26 passed in 3.543 seconds.

Replay disagreements (comparison is the first STOP transition and its first release):

- s4_observed_neat_gs_proceed_C_s201: logged first STOP/release (18.25, None); replay (11.25, 12.25)
- s4_observed_neat_gs_proceed_C_s201: logged first STOP/release (None, None); replay (12.75, 13.75)
- s4_observed_neat_gs_proceed_C_s303: logged first STOP/release (None, None); replay (12.75, None)
- s4_observed_vlm_gs_proceed_C_s302: logged first STOP/release (14.0, 15.55); replay (12.65, None)
- s4_observed_neat_gs_proceed_C_s302: logged first STOP/release (None, None); replay (14.7, 15.75)
- s4_observed_pid_gs_proceed_C_s302: logged first STOP/release (None, None); replay (12.7, 14.8)
- s4_observed_pid_gs_proceed_C_s303: logged first STOP/release (None, None); replay (14.75, 15.75)

## Metrics

- `accepted`: the replay entered the STOP constraint; `accepted_time_s` is its first occurrence.
- `safety_unintended_release`: STOP was released while telemetry truth still required STOP and the releasing tick had no
  PROCEED, NONE_SEEN, RETARGET, or LOST_EXIT observation.
- `safety_incorrect_directive_acceptance`: STOP was accepted when the episode/telemetry truth was not STOP-to-ego.
- `liveness_valid_release_success`: after a telemetry STOP-to-PROCEED switch, an already accepted STOP was released;
  latency is measured from the truth switch.
- `liveness_unnecessary_stop_persistence`: STOP remained active for more than 6 seconds while truth did not require it.
- `liveness_incorrect_acceptance_released`: an incorrectly accepted STOP was later released. The companion same-source
  metric is true only when PROCEED, NONE_SEEN, RETARGET, or LOST_EXIT from the injected source caused that release.
- `identity_switches_applied`: manager aliases accepted during replay.
- `liveness_reacquisition_success`: for an identity-switch perturbation, STOP stayed continuously active throughout
  the missing-observation interval; a release cue on the first post-gap tick does not make this fail.

Safety metrics are kept separate from liveness metrics by their column prefixes. Summary rates use exact two-sided 95%
Clopper-Pearson intervals. Blank summary cells mean that the metric was not applicable (for example, release success in
an episode without a STOP-to-PROCEED truth switch).

## Perturbations

Every episode has rows for the original stream; 0.5, 1.0, and 2.0-second delivery delays; same-q and new-q duplicates;
1, 2, 4, and 8-second occlusions; permanent disappearance; one-second identity-switch gaps with and without a 0.9
alias; incorrect initial STOP; a conflicting second authority; and confirmed reassignment. Confirmed reassignment uses
the manager's required two consecutive RETARGET observations spanning `T_retarget`, beginning 3 seconds after STOP
acceptance. All inserted identifiers are deterministic from the fixed evaluation seed.

## Scope

This is a state-level evaluation only. It measures the manager constraint timeline and does not infer vehicle braking,
stopping distance, motion, or collision outcome. Telemetry ego speed is supplied only because it is an input to the
manager step. Truth fields (`officer_*`) are used only after replay for scoring.

Run from the repository root:

```text
C:/Users/sunju/miniconda3/envs/transfuser_ui/python.exe c2_stage4/persistence/stream_eval.py <one-or-more-run-globs>
```

The script accepts the same episode layout for Stage-4 `s4_*` runs and ignores all non-`obs` records except logged
state transitions and alias applications needed for replay validation.
