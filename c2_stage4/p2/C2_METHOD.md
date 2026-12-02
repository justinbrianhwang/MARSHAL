# C2: authority-directive module for unmodified driving systems (method as implemented)

**Name.** The collaborators have not chosen a name. Placeholder candidates, for discussion only:
- "directive-aware intervention layer";
- "authority directive adapter".

**Post-audit status (2026-12-03).** The identical-input comparison with simple rules and the contribution assessment are in `c2_stage4/postaudit/p2/`. On that evidence an independent decision-logic contribution is not established. The rows marked "post-audit" in §5 summarise it.

**Wiring.** The tick-level wiring, with code locations, is in `c2_stage4/handoff/C2_RUNTIME.md`. This document states the method and the evidence for each part.

## 1. Problem and interface

**Problem.** An existing driving system receives no traffic-control directives. The module must:
- notice when a person at the road controls traffic;
- decide whether that person has authority and is addressing this vehicle;
- keep a directive state through occlusion and noise;
- change the system's control only as much as the directive requires;
- leave it untouched otherwise.

**Inputs at run time:**
- the forward camera frame and its timestamp;
- ego speed, pose and bounding box;
- the road map (the first junction entry ahead is the observed stopping boundary);
- replies of a hosted vision-language model.

**Never inputs:** gesture labels, target relations, painted-line geometry, simulator boxes or positions.

**Outputs, per tick:**
- a directive state: constraint STOP / SLOW / none, mode, precaution flag, authority range;
- the driving system's control, unchanged or bounded: brake = max(model, module); throttle can only decrease; steer is never changed.

## 2. Learned vs fixed

| component | learned? | data and selection |
|---|---|---|
| Driving systems (PID, NEAT, Qwen2.5-VL driver) | unmodified | none |
| Person detector (RetinaNet R50-FPN v2) | pretrained (COCO) | none |
| Pose (MediaPipe) | pretrained | none |
| Pose-gesture classifier (near range, ≥ 80 px) | trained | development sets DEV-2 + DEV-3, frozen before Stage-2 E4 (`c2_stage2/recog/frozen/FROZEN_RECOGNISER.md`) |
| Temporal gesture net (all ranges) | trained (ResNet18 encoder, temporal head; gesture / role / facing outputs) | development sources with a 15% episode-hash validation split; Stage-3 runs as test; one Town03 seed held out. Thresholds chosen on validation; a candidate retrain was rejected (`c2_stage4/recog/MODEL_FREEZE_DEV.md`) |
| Hosted authority / signal / addressee check | pretrained (Qwen2.5-VL-72B) | prompt fixed; reply schema enumerated |
| Fusion, tracker, manager, intervention policy | hand-designed rules | parameters fixed in configs; development pilots 1–4 used to choose among variants (exploratory) |

So "no driving-model weights were changed" is true. "The method uses no learning" is not true.

## 3. Components

1. **Recognition** (continuous; vision worker on the latest frame):
   - person detection, with an upscaled central view used for detection only;
   - tracking (`tracker_v4`);
   - near-range pose gesture, plus a temporal net on native-resolution crops;
   - a hosted call per track (authority, signal, addressee, facing).
2. **Authority and target.** A gesture observation is emitted only with:
   - a majority hosted-call authority vote;
   - established facing; a turned-away person gives RETARGET.

   At range, an unconfirmed authority gives a precautionary SLOW instead of a STOP.
3. **Directive state.** Frozen manager C7, which needs 2 same-source observations to activate and has no timeout. Stage-4 additions:
   - **F3:** a precaution-only SLOW is released by PROCEED;
   - **F5:** candidate handover while the source track is occluded, against a frozen shadow; the more restrictive constraint governs.
4. **Hold and release.** STOP is held through occlusion. It is released only by:
   - confirmed PROCEED or NONE_SEEN;
   - exit of every member track;
   - a confirmed RETARGET.
5. **Intervention:**
   - **Reactive Control (live runs):** a stopping profile towards the observed boundary. The D4 feasibility policy bounds precaution speed by v_feasible(range − 6 m).
   - **Plan Patching:** route or speed changes for PID, NEAT and VLM, exercised in replays only.
   - **Selector:** chooses between the two; replays only. Without DETOUR it equals Reactive Control.

## 4. Behaviour under latency and failure

| situation | behaviour |
|---|---|
| Latency | Results are delivered at capture time plus measured wall latency. Hosted calls older than 6 s are dropped. The simulator steps only after the controller returns; recognition never blocks it |
| Missing replies | An authority vote ages out after 9 s, leaving no directive or only precaution |
| Lost track | LOST_OCCLUDED holds STOP. LOST_EXIT (with ≥ 2 m ego progress) releases it |
| No officer | The manager receives only NO_AUTHORITY, so no directive activates. However, a false authority reading of another person can trigger precaution, observed in development pilots (`c2_stage4/p1/P1_FINDINGS.md` §3) |

## 5. Evidence per component

| claim | evidence | status |
|---|---|---|
| Far-range STOP recognition improved at 15–25 m | replication, recall by band (`replication/RECOG_BANDS.csv`): S3 2.9% → D4 68.3% | measured (frozen, fresh seeds). Recognition input had swapped colour channels (erratum E2) |
| Fewer line crossings than the Stage-3 system | replication H1: D4 − S3 27/27 pairs positive, median +8.30 m; cell-level 9/9 (post hoc) | measured. This is the whole system, not the policy alone |
| New feasibility policy beyond the Stage-3 policy | D4 − C4: 16/11/0 pairs, p 0.442 | **not shown** |
| Precaution matters for line crossings | C4 − N4: 24/3 pairs. N4 = no precaution, Stage-3 STOP response | measured, closed loop. N4 is not "no intervention" (erratum E1); the arms see different recognition streams, so this is not an identical-input effect (erratum E5) |
| Original model alone vs module | not in the replication. Smoke and P1 runs only (`handoff/VERIFICATION_LOG.md`, `p1/`) | small n |
| Hold through occlusion; no wrong release | persistence replay: 0 unintended releases, 156 episodes × 16 perturbations | measured on recorded streams; raw visual failures not tested |
| Pass-through without a directive | 144 replication episodes, every tick: logged output = sent control | measured |
| No intervention without an officer | development pilots: 4/18 C4/D4 gs_absent episodes intervened (false authority). Fresh seeds, D4: 0/9 with any directive or control change (`p1/P1_FINDINGS.md` §3a) | **not guaranteed**: 0/9 on fresh seeds, but false authority readings occurred in development |
| Reactive vs Plan Patching | 27 replays, one per cell; selector = Reactive on 3,233 ticks | descriptive |
| Full compliance | strict v2 PASS 0/27 stop cells in every arm; mref ideal 4/9 D4 gs_stop | **not achieved** |
| Rejecting civilians and adjacent-lane directives | every arm accepts them (pilots) | **not achieved** |
| Decision logic beyond a simple rule (post-audit) | identical-input replay of 117 test streams: live manager 21 episode errors, tuned simple rule ("hold STOP, release after 2 PROCEED") 21, frozen manager 25; F3 removes 4 false STOPs vs the frozen manager; F5 and retarget release: no effect; control replay of 11 disagreeing streams: unnecessary stops in PROCEED streams 4/9 (manager) vs 0/9 (simple rule) (`c2_stage4/postaudit/p2/`) | **no advantage shown**; see `C2_CONTRIBUTION_ASSESSMENT.md` |
| No intervention without an officer (post-audit update) | fresh seeds, PID: D4 changed control in 1 of 2 new no-officer episodes (65 ticks); with P1 911–913: 1/11, one-sided 95% upper bound 36% (`c2_stage4/postaudit/p1/P1_POSTAUDIT_FINDINGS.md`) | **not achieved** |
| Pass-through when no directive is active (decision + control layer) | same-state test, 8 cases × 600 ticks, bitwise final = base on every tick without a constraint | **shown** (layer only; recognition false positives are separate) |
| Colour order (erratum E2) | swapped input loses the officer in 9/71 detector frames and 11/61 poses; corrected input (switch `rgb_fix`) raises acceptance of the officer and of civilians / adjacent-lane directives alike (pilot) | defect confirmed; fix does not address wrong addressees |

## 6. Scope of application

- **Experimentally connected:** PID, NEAT and the Qwen2.5-VL driver.
- **Interface analysis only, not experiments:** the other driving systems' interfaces (`MARSHAL_Model_Interface_Analysis_20261126`).
