# C2 runtime: how the Stage-4 framework is connected (as implemented)

This describes the code as frozen for the Stage-4 replication:
- configuration `c2_stage4/configs/RECOGNISER_V7_DEV_P4_FEASIBILITY.json` (arm D4);
- runner `c2_stage4/runner/run_s4.py`;
- controller `c2_stage4.framework.controller_s4:FrameworkControllerS4`.

Line numbers refer to the shipped files. **Section 10 lists what is proposed but not implemented.**

Data flow per simulator tick (synchronous, 0.05 s):

```
CARLA world.tick ──► ego RGB camera callback (1280x720, FOV 90) ──► ctx.latest_ego_frame (RGB)
                                                                     │
runner: obs = {image, image_frame, image_sim_timestamp, sim_time, ego_speed, ...}
                                                                     │
controller.step(obs) ─┬─► channel.step: offer latest frame to the vision worker (non-blocking), emit due results,
                      │   advance the directive manager  ─► directive state {constraint, mode, precaution, range}
                      ├─► base driving system step(obs) ─► model_control (throttle, brake, steer)
                      └─► adapter.apply(model_control, constraint, v, d_front) ─► output_control
runner: apply_control(output_control) (finiteness gate only) ──► next world.tick

vision worker (own thread, continuous): detector (+2x central view for detection) → tracker v4 → pose sidecar
  (3 largest persons) → temporal gesture net (every track, native-resolution crops) → hosted-call scheduler
  (4 workers) → fusion every 0.5 s → observations (tau = capture time, rho = delivery time)
```

## 1. Camera input

**One ego RGB camera:** 1280×720, FOV 90°, at x = 1.4 m and z = 1.4 m, capturing every world tick (20 Hz).
- Spawned by the scenario runner (`marshal_bench/scenarios/_common.py:972-979`).
- Converted from BGRA to RGB in the callback (`_common.py:984`).
- Placed in the observation together with its frame id and sensor timestamp (`_common.py:1632, 1670-1675`).

**The C2 channel** reads `obs["image"]` and `obs["image_sim_timestamp"]` (`c2_stage3/framework/recognition_channel_v6.py:530-531`). Two caveats:
- The capture time used downstream is `tau`, which never exceeds sim time (`v6:533-543`).
- **Known defect:** the worker reverses the channel order again (`c2_stage4/framework/recognition_channel_v7.py:193`). All recognition models therefore receive BGR (see `REPRODUCE.md` §9).

**Do the driving systems share the frame?**

| system | camera input | same frame as C2? |
|---|---|---|
| Qwen2.5-VL (+ local planner) | `obs["image"]`, downscaled to 512 px on its long side, queried every 1.5 s of sim time | yes, same frame and timestamp (`marshal_bench/controllers/vlm_model.py`) |
| NEAT | its own three 400×300, FOV 100 cameras plus an IMU (`marshal_bench/controllers/_legacy_vision_common.py:329-357`) | no |
| PID | none for control (route and ego state only) | n/a |

## 2. When recognition runs

**Start.** The channel threads start at controller setup (`v6:193-196`, called from `c2_stage2/framework/controller.py:68-70`), and frames are offered from the first tick.
- Nothing gates computation on the officer's appearance.
- **Recognition runs continuously in every arm**, whether or not any control is changed.

**Rates:**

| stage | rate |
|---|---|
| vision worker | as fast as it finishes, on the latest frame; an unstarted frame is replaced (`v6:548-558`) |
| temporal gesture net | every processed frame, up to 3 tracks; 4 crops spaced 0.25 s apart |
| fusion and observation emission | every 0.5 s (`period_s`) |
| hosted call (tracks ≥ 30 px) | every 0.5 s for unknown or authority tracks; every 2.0 s for confirmed non-authority tracks ≥ 80 px |
| hosted-call limits | 4 workers, queue 4, deadline 6 s, up to 3 retries (`v6:333-443`) |

**Delivery time.** Each result is delivered at capture time plus the measured wall latency. The manager sees it only once that sim time is reached.

**Arm N4 (`policy: none`).** Recognition still runs. The only differences are that far-range presence precaution and net precaution are disabled (`c2_stage4/framework/controller_s4.py:33-35`).

## 3. When an observation becomes a directive (acceptance)

**Channel gates** (all required before any gesture observation is emitted):
- **Authority:** a majority of the last 3 definitive hosted-call role replies, none older than 9 s (`v6:352-358, 460-475`).
- **Near path (box ≥ 80 px):**
  - 2 of 3 consistent pose readings (`v6:292-295`).
  - Facing established from ≥ 4 poses. A turned-away officer (yaw > 45° or narrow shoulders) gives RETARGET; conflicting orientation cues give abstain (`v6:479-492`).
  - PROCEED additionally needs the same-frame net to agree at p ≥ 0.95 (`v7:371-372`) and 2 consecutive readings (`v7:356-361`).
  - A close-range pose STOP with net PROCEED and a hosted-call reply of `none` becomes NONE_SEEN (`v7:373-381`).
- **Far path (box < 80 px):**
  - STOP needs p_face ≥ 0.55, p_STOP ≥ 0.95 in 2 of the last 3 net outputs, **and** a hosted-call authority majority (`v7:414-427`).
  - With the role head alone it emits a precautionary SLOW.
  - PROCEED is never emitted at range.

**Manager** (frozen C7: theta = 2 for every class; `c2/adapters/directive.py:393`):
- A directive activates after 2 same-source observations within the support window.
- A candidate expires after W_c = 4.5 s (`c2/e2_round2/manager_v2.py:194-215, 347`).
- The Stage-4 additions (`c2_stage4/framework/manager_s4.py`):
  - **F3:** a precaution-only SLOW is released by PROCEED.
  - **F5:** candidate handover while the candidate's source is occluded, run against a frozen shadow manager. The more restrictive constraint governs.

**Not implemented:** DETOUR is never emitted on the observed path (`emit_detour` false).

## 4. When the driving system's control is changed

**Live replication arms run condition C (Reactive Control):** `c2_stage4/replication/run_rep.sh`, applied in `c2_stage2/framework/controller.py:163-186`.

**Every tick:**
1. The base system computes `model_control`.
2. The adapter returns `output_control` (`c2/adapters/reactive.py:78-124`; D4: `c2_stage4/framework/caution_v2.py:59`).

**Composition rules:**
- **Constraint none (or DETOUR):** an unchanged copy of throttle, brake, steer, hand brake and reverse.
- **STOP or SLOW:**
  - brake = max(model brake, adapter brake);
  - throttle may only decrease, and is 0 whenever brake > 0;
  - steer is never changed;
  - holding a STOP at rest uses brake ≥ 1.0.

**D4 feasibility policy** (`caution_v2.py`):
- **Precautionary SLOW:** v_ref = max(1.5 m/s, min(v_stage3, v_feasible(range − 6 m))).
- **STOP accepted past the observed boundary:** the profile stops 1 m before range − 6 m, braking at once.

**Arms C4 and N4** use the Stage-3 adapter (`c2_stage3/framework/caution.py`). **In N4 an accepted STOP therefore brakes:** this happened in 18 of 36 replication episodes.

**Selector E** (`c2_stage2/framework/selector.py`) runs only in the Section-9 replays.

## 5. Hold and release

**Hold.** ACTIVE → HOLDING below 1 km/h. There is no timeout.

**STOP is released only by:**
- **Confirmed PROCEED:** every member's last two observations are PROCEED, the last reading is ≤ 4 s old, and no other source gave STOP in the last 4 s. With the channel's k = 2, that means ≥ 3 consecutive readings.
- **NONE_SEEN** covering ≥ 3 s.
- **Every member track exited** (LOST_EXIT). An exit with < 2 m of ego progress is downgraded to occlusion.
- **RETARGET:** ≥ 2 consecutive readings spanning ≥ 1 s.

Code: `c2/e2_round2/manager_v2.py:146-165, 239-242`; `manager_v3.py:107-149`.

**Occlusion after STOP** (LOST_OCCLUDED) does not release: it is a no-op (`manager_v3.py:128-129`).

**Officer never present.** The channel emits only sourceless NO_AUTHORITY records (`v6:584-585`). These can reject a candidate but never activate a directive.

So "the officer is not seen" means different things in the two cases: in the first it never activates a directive, and in the second it does not release one.

## 6. Pass-through when there is no intervention

**When the constraint is none,** the output is a copy of the model's control. The runner applies it after a finiteness check only (`_common.py:2461-2480`).

**Checked on logs.** On every tick of all 144 replication episodes, the logged `output_control` equals the control the runner sent to the simulator (`raw_*` in `strict_telemetry.json`, tolerance 1e-3, which is the log rounding). Command: `c2_stage4/handoff/smoke_eval.py`.

**Read-back control.** `applied_*` in the telemetry is a `get_control()` read-back of the server state. It trails by one tick, occasionally two, so it is not a pass-through test.

**Timing effects that exist regardless of intervention:**
- `pace_realtime` sleeps up to 0.25 s per tick so that sim time does not outrun wall time (`v6:525-528`).
- The world steps only after `controller.step` returns.
- Recognition inference never blocks the tick.

**Per-tick log fields.** `intervention_log.jsonl` holds `t` (sim time), `v`, the directive (constraint, mode, observation class, precaution, timing, range), `d_front`, `model_control`, the adapter record and `output_control`. Recognition timing (`tau` capture, `rho` delivery, due times) is in `recognition_log.jsonl`. Frame id and wall clock are in `strict_telemetry.json`.

## 7. Per-system connection

| system | control-level (adapter) | plan-level (plan patching) | used in live Stage-4 runs |
|---|---|---|---|
| PID | yes | route and target speed (`c2/adapters/plan_patch.py:124-169`) | control level only |
| NEAT | yes | waypoint shortening via a wrapped `net.plan`; DETOUR marked incompatible | control level only |
| Qwen2.5-VL + local planner | yes | BasicAgent target speed and global plan (`plan_patch.py:213-269`); also a prompt slot (condition B) | control level only |

Plan patching (condition D) and the selector (E) were exercised only in the Section-9 replays. The interface analysis of other driving systems is documentation, not an experiment.

## 8. Runtime inputs and evaluation-only information

**Runtime inputs:**
- the camera image and its timestamp;
- sim time;
- ego speed;
- the ego transform and bounding box (for distance to the map boundary);
- the road map: the first junction entry is the observed stopping boundary;
- hosted-call replies.

**Evaluation only, never read by the observed path:**
- gesture labels;
- target relation;
- the painted stop line;
- simulator actor boxes and positions;
- `scene_trace.jsonl`.

The observed controller sets `requests_privileged_gt` to False (`c2_stage2/framework/controller.py:60`).
- The runner then passes only target speed, map id and light state (`_common.py:1526-1532, 2240-2245`).
- It does not attach the live officer (`_common.py:2333`).
- Each episode records this decision in `metadata.json` as `privileged_ground_truth_provided`. It is `false` in all 144 replication episodes and in the hand-off smoke episodes.
- The field `privileged_directive: true` in the first `setup` line of `intervention_log.jsonl` is misleading. It only means "condition ≠ A" (`c2/adapters/controller.py:67`). In the observed source the privileged channel built there is replaced by the camera channel, and the `stop_line` passed is null. The privileged directive source (`c2/adapters/directive.py:416-437`) exists only for the controlled Stage-1/2 reference and condition A runs.

## 9. Learned and fixed parts

| part | learned? |
|---|---|
| Driving systems | unmodified (no weights changed) |
| Temporal gesture net (`gesture_net_dev.pt`) | trained on development data; thresholds chosen on validation (`c2_stage4/recog/MODEL_FREEZE_DEV.md`) |
| Pose-gesture model | trained (`c2_stage2/recog/frozen/FROZEN_RECOGNISER.md`) |
| Person detector | pretrained COCO |
| Pose model | pretrained MediaPipe |
| Hosted VLM | pretrained |
| Manager, adapter and fusion rules | hand-set; parameters fixed in the configs |

## 10. Not implemented (proposals only)

- Gating recognition compute on a trigger: today recognition always runs.
- Logging frame id and wall clock inside `intervention_log.jsonl`: today they must be joined from the telemetry by sim time.
- Executing DETOUR on the observed path.

## 11. Post-audit additions (not used by any reported Stage-4 result)

**How the pass-through is checked.** `smoke_eval.py` checks it per tick:
- It pairs every intervention-log tick with the telemetry tick of the same sim time. The runner writes both on every control step, so any unmatched tick is an error.
- It compares the logged `output_control` with the control actually sent (`raw_*`), within the logging precision.
- It requires zero changed ticks and zero directive ticks in pass-through arms and in no-officer scenarios.

The 171 replication episodes satisfy this on all 98,999 ticks (`VERIFICATION_LOG.md` PA4).

**Two switches in a new controller.** `c2_stage4/postaudit/framework/controller_pa.py` extends the frozen Stage-4 controller with two recogniser-config switches. No frozen file changes.

| switch | effect | check |
|---|---|---|
| `"rgb_fix": true` | The frame offered to the recognition worker is pre-reversed, so the worker's own reversal (§1) gives the camera's RGB to the detector, pose sidecar, gesture net and hosted call. The driving system's camera input is untouched | `c2_stage4/postaudit/tests/test_controller_pa.py`: with a known BGRA pixel, the frozen path gives BGR and the fixed path gives RGB |
| `"shadow": true` | **Shadow-only arm:** recognition, manager and the configured adapter all run and are logged, and the adapter's would-be output goes to `reactive.shadow_out_*`. The control sent is always an exact copy of the driving system's control. Condition C only | same test file: the real Stage-3 and feasibility adapters, wrapped, return the model control on STOP, SLOW and precaution ticks |

**Arms that differ only in the decision rule.** `c2_stage4/postaudit/framework/replay_rule_channel.py` replays a recorded recognition stream through a selectable directive-decision rule (P2). This allows control replays that differ only in that rule.
