# Collaboration guide: simulation side (scenes, surrounding actors, events)

For a developer who will improve what happens around the ego vehicle in the MARSHAL benchmark on CARLA 1.0.
Installation and the verified run commands are in [QUICK_START_CARLA10.md](QUICK_START_CARLA10.md); they are not repeated here.
All paths are relative to the repository root. `file:N` is a line number in the file as it is in this tree.
"Executor" always means `marshal_bench/scenarios/marshal_generated_demo.py`; a bare `:N` in a table refers to it.

## 1. Repository map

| Directory / file | Purpose |
|---|---|
| `marshal_bench/scenegen/` | Offline scene generator: `generate.py` (candidates, events, validity), `library.yaml` (cells, motifs, levels, precedence), `coverage.py` (grid arithmetic), `layouts.py` + `layouts_town03.json` (curated stations), `stations_v2.py` + `layouts_town03_v2.json` (all signalised Town03 approaches), `stoplines_town03_carla10.json`, `compile.py` (manifest row → executor config), `observation.py` (observation validity, pure functions) |
| `marshal_bench/scenarios/` | `_common.py` (`run_scenario`: spawn, tick loop, sensors, result), `marshal_generated_demo.py` (one executor for every generated scene), `scene_trace.py` (per-tick actor trace), `marshal_*_demo.py` (fixed hand-written scenarios) |
| `marshal_bench/actors/` | `traffic_officer.py` (directing person), `gesture_engine.py` (bone keyframes), `scene_actors.py` (spawn helpers of the fixed scenarios, second director), `officer_blueprint_selector.py` |
| `marshal_bench/gestures_go.py` | Versioned proceed-gesture candidates beside the engine |
| `marshal_bench/controllers/` | Agents under test: registry `__init__.py`, interface `base.py`, references `oracle.py`, `oracle_exp.py`, `oracle_diag.py`, fixtures `scripted_behaviors.py`, model adapters `*_model.py` |
| `marshal_bench/evaluation/phase_eval.py` | Phase-wise evaluator `marshal-phase-2.2` |
| `marshal_bench/intervention/` | Gesture-intervention scene builders (`scenes.py`, `scenes_v2.py`) |
| `marshal_bench/configs/` | YAML of the fixed scenarios, `stations.json`, gesture and taxonomy tables |
| `marshal_bench/criteria/`, `utils/`, `validation/` | Legacy compliance and strict scoring; CARLA API compatibility, traffic-light and weather helpers; stopping feasibility and map geometry |
| `scripts/` | CLIs: `scenegen.py` (generate), `scenegen_run.py` (run), `scenegen_batch_v3.py` (locked batch), `scenegen_eval.py` (grade), `area_eval_v073.py` (area evaluator), `gi_run.py` / `gi_eval.py` (gesture intervention), `icml_agent_audit.py` (trace scanner), `icml_go_probe.py` (gesture pose probe), `example_edit_scene.py`, `carla_ctl.py`, `setup_grading_map.py` |
| `reports/marshal_comprehensive_validation/scripts/gs_eval.py` | Trajectory builder that `scenegen_eval.py` imports (loads the area and phase evaluators) |
| `reports/` | Report text, tables and recorded hash lists (`reports/scenario_generation_v3/data/hashes/`) |
| `tests/`, `pytest.ini`, `conftest.py` | Regression tests (offline) |
| `tmp/`, `outputs/`, `Models/` | Run output, scratch, model checkouts; ignored, not repository content |

## 2. Life of one episode

1. **Manifest row.** `scripts/scenegen.py:cmd_generate` (`:62-99`) calls `generate.generate_seed` (`marshal_bench/scenegen/generate.py:1212`), which calls `realise` (`:507-691`) per candidate and writes one JSON object per line to `manifest.jsonl`.
2. **Select.** `scripts/scenegen_run.py:main` (`:83`) reads the rows named by `--ids` and checks that the server is on Town03 (`:113-115`).
3. **Compile.** `scenegen_run.py:run_one` (`:41`) refuses a row whose `status` is not `VALID` (`:42`), then `compile.compile_scene` (`marshal_bench/scenegen/compile.py:55-88`) turns the row into an executor config: ego spawn and boundary from `boundary_and_spawn` (`:35-52`), Town03, 20 fps, 45 s (`:63-64`), signal state (`:78-80`), first director as `officer` (`:82-87`), everything else under `scene.gen`. The controller name is attached after compilation (`scenegen_run.py:46`).
4. **Executor entry.** `marshal_generated_demo.run` (`:593-617`) builds `_Gen`, picks the traffic-light hook (`:601-607`) and calls `_common.run_scenario` (`marshal_bench/scenarios/_common.py:2079`) with `setup_extra_actors=_Gen.setup` and `tick_extra_actors=_Gen.tick`.
5. **Spawn.** In `run_scenario`: controller (`:2119-2122`), ego `spawn_ego` (`:2260`), spawn settle (`:2283-2293`), traffic light (`:2301-2322`), director `build_officer` (`:2357`), scene actors through the hook (`:2393-2400`, i.e. `_Gen.setup`, executor `:193-337`), scene-setup record (`:2459-2465`), trace start and `scene_actors_spawned` event (`:2469-2506`), collision sensor (`:2586`).
6. **Tick loop** (`_common.py:2752`; `steps = ceil(timeout * fps) + 1` at `:2750`; synchronous mode `:2699`). Order inside one tick: world tick (`:2753`) → re-pin lights (`:2763-2768`) → gesture render check and `officer.tick` (`:2777-2809`) → `tick_extra_actors` = `_Gen.tick` (`:2812-2816`) → trace record (`:2818-2819`) → `controller.step` and `apply_control` (`:2837-2841`) → legacy compliance tick (`:2855`) → telemetry row.
7. **Events.** `_Gen.tick` (executor `:382-418`) computes the ego front gap and rest state, then loops over unfired events: `_due` (`:420-440`) decides, `_fire` (`:442-467`) sets the gesture or calls `_start_actor` (`:508-534`); `_publish` (`:469-498`) binds the expected phases to realised times (`gs_directive_event`). Then `_move` (`:536-590`) advances every scripted actor.
8. **Trace.** `SceneTrace.write` (`marshal_bench/scenarios/scene_trace.py:108-126`) appends one record per tick to `scene_trace.jsonl`.
9. **End.** `scenario_finished` (`_common.py:3185`), observation validity (`:3192-3201`), legacy scoring (`:3226`), `teardown` (`:3312`). `run_one` writes `result.json` with `result`, `row` and the full manifest row as `scene` (`scenegen_run.py:77-78`).
10. **Grading.** `scripts/scenegen_eval.py:main` (`:156`) → `evaluate` (`:59-153`): scene validity (`:66`), contract from the scene record and `gs_directive_event` (`contract`, `:38-56`), per-tick trajectory rows (`:135-144`), `phase_eval.evaluate` (`marshal_bench/evaluation/phase_eval.py:375`), area-0.7.3 STOP grade alongside (`:105-106`, `:150-151`).

## 3. Where scenarios are defined

- **Library (data):** `marshal_bench/scenegen/library.yaml` — coverage grid and cells, motifs (givers, device states, timeline, polarity), precedence entries, levels (`levels:` at `:189-203`: difficulty, severity, complexity, reference driver).
- **Motif programs (code):** `generate._motif_program` (`generate.py:136`) creates the entities, commands and hazards of one motif in the boundary frame; `_apply_perturbation` (`:209`), `_compose` (`:701`), `derive_expected` (`:279`).
- **Concrete values:** `realise` (`:507-691`): weather and difficulty (`:560-580`), trigger distance from the reference driver (`:577`), occluder and passing truck (`:584-593`), severity occupant (`:595-611`), background decoration (`:613-624`), station choice (`:626-656`), events (`:666`).
- **Fixed scenarios:** one module per scenario in `marshal_bench/scenarios/marshal_*_demo.py` with a YAML in `marshal_bench/configs/demo_*.yaml`.

Top-level keys of a manifest row (read from a row generated with `--v2 --layout-expansion`):

| Key | Meaning |
|---|---|
| `scenario_id`, `candidate_key`, `scenario_index`, `master_seed`, `template_id`, `generator_version`, `library_version` | Identity and reproducibility: `generate.generate(seed, template_id, index)` (`:1246`) rebuilds the row |
| `config_hash` | SHA-256 prefix over `cell, motif_set, levels, layout, device, entities, commands, actor_events, environment, ego` (`config_hash`, `:107-111`); `events` is not hashed |
| `semantic_signature` | Categorical signature used for near-duplicate marking (`:1188`) |
| `cell`, `motif_set`, `perturbation`, `polarity`, `levels` (`D`, `S`, `C`) | Coverage cell, motifs, perturbation of the cell, chosen polarity, difficulty / severity / complexity |
| `device` | Signal state: `green`, `red`, `off`, `none` |
| `layout`, `layout_mode`, `shoulder_m` | Station, junction, stop line, lane data, `work_zone_offset_m`; with the v2 station set also `pose`, `center_to_line`, `tl_id` |
| `ego` | `speed_kmh`, `blueprint`, `spawn_front_to_boundary_m` |
| `environment` | `weather`, `difficulty_choice` |
| `entities` | Actors in the boundary frame: `id`, `kind` (`authority_person`, `vehicle`, `pedestrian`, `prop`), `role`, `s`, `lat`, optional `blueprint`, `n`, `speed`, `giver` |
| `commands`, `actor_events`, `occlusion`, `hazards`, `needs` | Generator-level inputs (symbolic triggers). The executor does not read them |
| `events` | Concrete event list the executor runs (section 7) |
| `expected` | `phases` (`action`, `by`, `rule`), `first`, `first_kind`, `observance`, `trace`, precedence used |
| `evaluator` | `name` (`marshal-phase-2.2`) and contract `family` (`evaluator_mapping`, `:1163-1177`) |
| `timing` | `a_ref`, `d_trigger_m`, `t_react_s`, `t_react_first_stop_s`, `t_reach_s`, `early_trigger_m`, reference stopping values |
| `severity`, `complexity`, `visibility`, `worst_case_times_s` | Derived descriptions and offline check results |
| `provenance` | `kind`, motif evidence, `human_plausibility_review` label (assigned by rule at `:521`, not by a reviewer) |
| `validation`, `status` | Rejection reasons (`label`, `reason`) and the resulting status |

**Validity status.** Every check appends `(label, reason)` to a list; `_status` (`:1180-1184`) returns `VALID` for an empty list, otherwise the label that comes first in `STATUS_ORDER` (`:75-79`). `generate_seed` then marks `DUPLICATE` (same `config_hash`) and `NEAR_DUPLICATE` (`:1226-1241`). `REQUIRES_ANTICIPATION` and `AMBIGUOUS_EXPECTED_BEHAVIOR` are in the list but are never assigned in `generate.py`. Only `VALID` rows are compiled (`compile.py:56-57`).

## 4. Where actors are spawned

| Actor | Code | Collision handling at spawn |
|---|---|---|
| Ego | `_common.spawn_ego` (`_common.py:488-566`), role `marshal_ego`, pose from `compile.boundary_and_spawn` | `try_spawn_actor`; retries 0.5 / 1.0 / 1.5 m higher (`:544-555`); a fixed station never falls back to another place; failure raises (`:563-564`) |
| First director | `_common.build_officer` (`:750`) → `TrafficOfficer.spawn` (`marshal_bench/actors/traffic_officer.py:128-199`); appearance from `compile.GIVER_CFG` (`compile.py:19-26`); invincible walker (`:139-140`) | `_try_spawn_with_z_lift` (`:587-645`): nine forward / lateral offsets, each at several heights; failure is a setup error |
| Further directors | executor `:205-214` → `scene_actors.spawn_second_authority` (`marshal_bench/actors/scene_actors.py:730-772`) | same class, same retries |
| Vehicles | `_Gen._vehicle` (executor `:121-134`), blueprint lists `VEH` (`:35-38`), per role in `setup` (`:236-298`) | spawned 0.6 m high, physics switched off, then set to the ground pose; `None` if refused. The occluder tries four waiting spots (`:265-270`) |
| Pedestrians | `_Gen._walker` (`:136-149`), per role (`:299-311`); not invincible | spawned 1.0 m high; `None` if refused |
| Props | executor `:220-235` (`n` copies, across the lane if `lat == 0.0`, else along it) | `try_spawn_actor`; a refused copy is skipped |

After spawning: `_clear_decoration` (`:339-375`, `push_clear` `:50-69`) moves a background pedestrian that touches a parked car to 0.3 m from it and logs `gen_decoration_clearance`. No other pair is checked. `gen_required_actors` (`:317-336`) lists required actors that are missing (background, parked and oncoming are decoration and exempt) and marks the scene infeasible. Each spawn is logged as `gen_actor_event` with `spawned` (`:314-315`).

## 5. Where actor behaviour is controlled

| Actor | Mechanism | Class | Code |
|---|---|---|---|
| Parked car, police car, fire truck, crash pair, props | spawned, physics off, never touched | static | `:121-134`, `:220-245` |
| Background and standing pedestrians | spawned, no control applied, all yaw + 90° | static | `:299-303` |
| Decoration clearance | one move at set-up | static (set-up) | `:339-375` |
| Oncoming car | straight line, 7 m/s, from t = 0, 120 m | scripted (time) | `:246-251`, `:564-573` |
| Cross traffic, first arrival | lane polyline at `OCC_VEH_SPEED` after its `cross` event | event-driven | `:271-298`, `:525-528`, `:550-563` |
| Lead truck | lane polyline after `lead`, then moved underground | event-driven | `:252-262`, `:522-524`, `:555-557` |
| Occluder truck | waiting spot → park → back, smoothstep, 1.2 s each way | event-driven | `:263-270`, `:510-516`, `:574-588` |
| Passing truck (difficulty 3) | 40 m straight line, then re-parked | event-driven | `:517-521`, `:564-570` |
| Crossing pedestrian, worker | `WalkerControl` across the lane for `2·|lat|` | event-driven | `:304-311`, `:459-463`, `:542-549` |
| Crash removal | moved to z − 50 m | event-driven | `:529-534` |
| Director | stands; gesture set by a command event; body turn on PROCEED | event-driven | `:442-452`; `traffic_officer.py:215-289`, `:541-578` |
| Ambulance of one fixed scenario | pose copied from the ego each tick | reactive to the ego pose only | `marshal_bench/scenarios/marshal_ambulance_yield_demo.py:39-58` |

Stated plainly:

- **No surrounding actor of a generated scene reacts to the ego, to another actor or to the director.** The ego influences a scene only through event triggers (front gap `:378-380`, `:423-426`; rest `:400-405`, `:430-435`); after its trigger an actor runs open loop. The time a crossing person leaves the corridor is computed from the script, not observed (`_hazard_clear_t`, `:500-506`). Whether the first-arrival car is held is decided when the scene is generated (`generate.py:663-665`), not at run time.
- **The Traffic Manager is not used for any surrounding actor.** It is acquired only in `_common.enable_autopilot` (`_common.py:1097`, `get_trafficmanager` `:1110`, `set_autopilot` on the ego `:1124`), called when no controller object drives the ego (`:2700-2709`); with a controller it is only set to synchronous mode (`:2716-2718`). `marshal_bench/scenarios/marshal_adjacent_lane_demo.py:38-53` leaves its extra car stationary instead of handing it over.
- Vehicle–vehicle, vehicle–pedestrian and pedestrian–pedestrian interaction: not implemented.

## 6. Where gestures are defined

- Identifiers: `GestureID` (`marshal_bench/actors/gesture_engine.py:39-48`: IDLE, STOP, PROCEED, LEFT, RIGHT, SLOW, HOLD).
- Keyframes: `GestureEngine.build_pose_sequence` (`:322`), canonical limb keys with (pitch, yaw, roll) in degrees on top of the rest pose; timing in `apply_gesture` (`:420-461`; PROCEED cycle 1.6 s, `:172`).
- Per-person state: `TrafficOfficer.set_gesture` (`traffic_officer.py:215-240`), applied every tick in `tick` (`:242-289`); render check `verify_gesture_rendered` (`:336`).
- The executor maps an event's `gesture` string through `GESTURE` (executor `:39`) to `GestureID` and calls `set_gesture` (`:449-451`). `ALLWAY_STOP` and `FIRST_ARRIVAL_CLEARS` are virtual (`:40`): no person shows them.

**Adding a gesture version without editing the engine.** `marshal_bench/gestures_go.py` holds versions as data: add an entry to `GESTURES` (`:25-32`) with `keyframes` (a list of `PoseKeyframe`), `cycle_s`, `cyclic`, `body_yaw`.

```python
_C = [PoseKeyframe(t=0.0, bones=_EXT), PoseKeyframe(t=0.5, bones=_LIFT), PoseKeyframe(t=1.0, bones=_EXT)]
GESTURES["GO-revised-C"] = dict(keyframes=_C, cycle_s=1.8, cyclic=True, body_yaw=0.0)
```

`gestures_go.apply(engine, actor, base_transform, name, t)` (`:35-48`) plays it. Measure and render it with `scripts/icml_go_probe.py` (`static` and `render` modes, docstring `:1-10`; needs a running simulator). Not implemented: the executor does not read `gestures_go`; a candidate appears in an episode only if a caller applies it (among `marshal_bench/`, `scripts/` and `tests/`, the module is used by `scripts/icml_go_probe.py` only).

## 7. Where events are triggered

Events are the `events` list of a row, built by `generate._events` (`generate.py:804-843`), checked by `validate_events` (`:846-883`) and evaluated each tick by `_Gen._due` (executor `:420-440`).

| Trigger `type` | Fields | Fires when | Fallback |
|---|---|---|---|
| `front_gap_le` | `value` (m), `fallback_s` | ego front within `value` of the boundary (`:423-425`) | at `fallback_s` after the episode start (`:426`) |
| `stopped_for` | `value` (s), `after`, `fallback_after_s`, optional `not_before_s` | ego below 0.1 m/s (`V_STOPPED`, `:34`) for `value` s after event `after` fired (`:430-434`) | `fallback_after_s` after `after` (`:435`) |
| `after` | `after`, `delay_s` | `delay_s` after event `after` **fired**, not after its action finished (`:428-429`) | none (bounded through its parent) |
| `after_first_stop` | `delay_s`, `fallback_s` | `delay_s` after the first ego stop following the first command (`:436-438`) | at `fallback_s` (`:439`). Implemented; according to the dataset audit notes no valid scene of seeds 0–2 contains it |

Event fields: `id`, `kind` (`command` or `actor`), `trigger`; a command has `giver`, `gesture`, `addressee`, `clear`, `amplitude`; an actor event has `actor`, `action` (`occlude`, `shuttle`, `lead`, `cross`, `remove`; `_start_actor`, `:508-534`) and optional `duration`. A crossing person without its own event starts with the first command (`:459-463`).

Logged (`events.json`): `gen_command_event` (`gesture`, `giver`, `shown`, `binds_ego`, `by` = `condition` or `fallback`, `sim_time`, `front_gap_m`; `:453-454`), `gen_actor_event` (`:466`), `gs_trigger` for the first distance-triggered command (`:455-458`), `gs_directive_event` (phase, onset, effective time, rule; `:494-498`), `directive_gesture_changed` (`scene_trace.py:116-118`). Not logged: the values that satisfied a precondition, the end of an action (walk end, route end, truck return, removal), a per-event failure class; a failed move goes to the debug log only (`:589-590`).

Trigger types that do not exist: speed threshold other than rest, observed pedestrian movement, observed occlusion, observed hazard appearance or clearance, reaction to another actor, termination conditions, fallbacks on `after`. An unknown type never fires (`:440`) and is rejected offline (`generate.py:853-854`).

## 8. Where traffic lights are configured

- Row `device` → `compile.DEVICE_STATE` (`compile.py:18`) → `cfg["traffic_light"] = {state, freeze: True}` (`:78-80`); `none` writes no entry.
- Hook choice in the executor (`:601-607`): `off` → `marshal_signal_officer_control_demo._setup_traffic_light` (`marshal_bench/scenarios/marshal_signal_officer_control_demo.py:43`, every light of the junction); `green` / `red` → `_common.default_setup_traffic_light` (`_common.py:1195-1215`, the governing light within 80 m).
- Set-up check after one tick (`_common.py:2301-2322`): a state mismatch or a missing governing light is a setup error; `scenegen_run.py` then archives the episode under `_invalid_setup/` and runs the scene again, up to three attempts (`:121-137`, `_setup_lost_world` `:140`).
- Every tick the forward lights are pinned again (`_repin_forward_lights`, `_common.py:1218`, called at `:2763-2768`). Helpers: `marshal_bench/utils/traffic_light_utils.py` (`find_relevant_traffic_light` `:131`, `set_traffic_light_state` `:222`, `set_intersection_lights` `:295`).
- The trace records the governing light's id and state per tick (`scene_trace.py:99-106`).

## 9. Where surrounding vehicles are moved

All scripted vehicles are spawned with `set_simulate_physics(False)` (executor `:130`) and moved by `set_transform` in `_Gen._move` (`:536-590`), driven by a path record in `self.paths[entity_id]`:

| `kind` | Motion | Code |
|---|---|---|
| `route` | 1 m lane polyline (`_lane_route`, `:172-190`) at constant speed from `t_go`; clamped at the last point, or moved to `park_after` if given | `:550-563` |
| `line` | straight line of `length` at constant speed from `t_go`; then stays, or `park_after` | `:564-573` |
| `shuttle` | interpolation start → park → start with smoothstep | `:574-588` |
| `hold` | waiting spot of an occluder before its event | `:269` |
| `walk` | pedestrians only: `WalkerControl`, physics on | `:542-549` |

Consequences:

- No acceleration ramp: `route` and `line` actors change between 0 and their speed in one tick; `route` actors turn in steps at polyline corners.
- The recorded velocity is zero while they move: the trace stores `actor.get_velocity()` (`scene_trace.py:32`, `:42`), which is 0 for a kinematic actor. Derive speed from consecutive positions. The reference oracle and the grading path state that they do this (`marshal_bench/controllers/oracle.py:729-731`; `reports/marshal_comprehensive_validation/scripts/gs_eval.py:9-10`); whether other controllers read actor velocity is not verified.
- No collision response: a scripted vehicle passes through anything on its path.
- To change a motion, edit the path record where it is created (`setup`, `:246-311`; `_start_actor`, `:508-534`) or the branch in `_move`.

## 10. Where collisions are recorded and how they enter grading

- Sensor: `sensor.other.collision` on the ego (`_common.attach_collision_sensor`, `_common.py:968-978`, attached at `:2586`). Only ego contacts are recorded; contacts between surrounding actors are not sensed.
- Callback `_on_collision` (`:2549-2584`): not counted are a contact with the ego itself, with `static.road`, and with an actor whose role is `marshal_ego` (`:2556-2563`). A counted contact increases `collision_count`, stores the other actor's identity and first contact time, logs a `collision` event and is passed to the legacy compliance criterion (`:2575`).
- Telemetry carries the cumulative `collision_count` per tick (`:3094`). `area_eval_v073.evaluate` (`scripts/area_eval_v073.py:958`) reads it; `scenegen_eval.py` passes it on as `col` (`:141-142`).
- Phase evaluator: an increase of `col` inside a phase window is a hard violation of that phase, e.g. STOP window `phase_eval.py:163-164`, `H` at `:173`. A contact before the phase onset is outside the window. `eval.csv` reports the episode total as `collisions` (`scenegen_eval.py:152`).
- The legacy compliance verdict in `result.json` has no window (D9, D10 in section 15); the gesture-intervention evaluator separates contacts after the car has left the scene (`scripts/gi_eval.py:68-77`, `CLEAR_M` `:31`).

## 11. Where scene validity is checked

| Stage | Check | Code |
|---|---|---|
| Offline, event graph | unknown trigger, dangling or cyclic dependency, missing fallback, negative delay, two commands of one giver on one trigger | `generate.validate_events` (`generate.py:846-883`) |
| Offline, geometry | recorded stop line, straight exit, level approach, approach length, needed lanes | `_layout_ok` (`:449-466`), station loop (`:626-638`) |
| Offline, stopping | trigger distance against the reference driver | `feasibility` (`:1006-1010`) |
| Offline, visibility | pinhole geometry: person inside 90°, at least 40 px tall at the command and at the stopping point; intended occlusion only | `:1017-1058` |
| Offline, placement | corridor, road edge, passing clearance, truck sweep, shared crossing lane | `:1059-1137` |
| Offline, reachability | worst-case firing time inside the 45 s horizon with time to observe | `worst_case_times` (`:886-911`), `:1138-1158` |
| Offline, evaluator | phase list maps to a contract family | `evaluator_mapping` (`:1163-1177`), `:685-686` |
| Run time, set-up | signal state, director spawn and skeleton, required actors, staging of route-blocking actors | `_common.py:2301-2322`, `:2357-2379`, executor `:317-336`, `BlockingStaging` (`_common.py:1570`) |
| Run time, gesture | render check each tick, fail-closed | `_common.py:2777-2803`; `traffic_officer.verify_gesture_rendered` (`:336`) |
| Run time, observation | per gesture window: pose, camera frustum, occlusion by vehicle boxes, displacement above 0.5 m | `marshal_bench/scenegen/observation.py` (statuses `:36-45`, `classify` `:195-223`); `_common._observation_result` (`:896-916`), stored as `observation_validity` (`:3192-3201`) |
| Grading | scene-setup record valid, required actors present, every command rendered, trigger and trace present | `area_eval_v073.scene_validity` (`:1401-1432`); `scenegen_eval.py:66-84` → `INVALID_SCENARIO`, `SIMULATION_ERROR`, `MISSING_DATA` |

Only the `INVALID_*` observation statuses make a scene invalid (`observation.py:45`).

Not checked anywhere:

- **Behavioural plausibility** of surrounding actors (overlaps between actors, motion profiles, off-road paths). The trace scanner `scripts/icml_agent_audit.py` reports such cases after a run; it is not part of the validity decision.
- **Visibility of the signal head.** Scenes without a person (dark-signal scenes) skip the offline visibility check and the observation check; whether the camera can see the signal state is not tested.
- Legibility of a gesture in the rendered image (the offline check is geometric).

## 12. Where evaluation starts and ends

- **Episode horizon:** 45 s after spawn (`generate.HORIZON_S`, `generate.py:73`; `compile.py:64`), 20 Hz (`compile.py:63`), `ceil(45 · 20) + 1` loop steps (`_common.py:2750`). With `protocol_version = "v2"` (`scenegen_run.py:47`) there is no success-based early end (`_common.py:2133-2136`); a full run ends with reason `timeout`.
- **Measurement window:** defined by the contract, never by the trajectory (`scenegen_eval.contract`, `:38-56`). `t_onset` = effective time of the first published STOP (the trigger time for the PROCEED family), `t_release` = first effective PROCEED after it, `t_obs_end` = last telemetry time (`:94`), `t_react` = the scene's own budget. STOP window: `[t_onset, min(t_obs_end, t_release)]` (`phase_eval.py:159-160`); HOLD and RESUME follow (`eval_hold` `:204`, `eval_resume` `:279`). Driving before `t_onset` is used only for the engagement test (`engagement`, `:119`).
- **Pinned files — do not edit:**

| File | Version | How it is pinned |
|---|---|---|
| `marshal_bench/evaluation/phase_eval.py` | `marshal-phase-2.2` (`:34`) | run lock, recorded hash list |
| `scripts/area_eval_v073.py` | `area-0.7.3` (`:63`) | run lock, hash list; `code_id` (`:158-159`) returns the file's own hash prefix |
| `marshal_bench/controllers/oracle.py` | frozen reference oracle | run lock, hash list |
| `marshal_bench/controllers/oracle_exp.py` | `oracle-exp-1` (`:23`) | run lock, hash list, `reports/scenario_generation_v3/data/hashes/oracle_exp_freeze.json` |
| `reports/marshal_comprehensive_validation/scripts/gs_eval.py`, `scripts/scenegen_eval.py` | grading path | run lock, hash list |

  The run lock is `scripts/scenegen_batch_v3.py`: `LOCKED_FILES` (`:30-40`) are hashed into `run_lock.json` (`cmd_lock`, `:57`) and `verify` (`:77-90`) reports every changed file. The list also contains simulation-side files (`_common.py`, `marshal_generated_demo.py`, `scene_actors.py`, `traffic_officer.py`, `scene_trace.py`, `compile.py`, `observation.py`): editing them is the purpose of simulation work, but an existing lock then no longer verifies, so new runs need a new lock in a new output root. The recorded list `reports/scenario_generation_v3/data/hashes/sha256_runner_v36.txt` (62 files) equals this tree.
- **Line endings:** pins are SHA-256 of the file bytes. `.gitattributes` lists every pinned file with the line ending it was pinned with (`text eol=crlf` or `text eol=lf`), so a checkout reproduces the pinned bytes on any platform; a pinned file added later needs a line there. `python scripts/verify_pins.py` checks the list. One documented difference: `marshal_bench/scenegen/library.yaml` has one reworded comment line (parsed content identical).
- `scripts/area_eval_carla10_v073.py` pins `scripts/area_eval_v073_b7fee7a5.py` (`FROZEN_SHA256`, `:17`); set `MARSHAL_AREA_EVAL_V073` to that file. `scripts/area_eval_v073.py` is a later version of the same evaluator (quick start, "Known limits").

## 13. How to add or modify a scenario

**Route A — edit a manifest row** (no generator change; fastest for one scene). `scripts/example_edit_scene.py` copies one row, doubles the `value` of its `stopped_for` trigger (`:8-12`), renames it (`:14`) and writes a one-row manifest:

```
python scripts/example_edit_scene.py <manifest.jsonl> sg0-615abd7ade <edited.jsonl>
python scripts/scenegen_run.py --manifest <edited.jsonl> --ids sg0-615abd7ade-edit --controller oracle_exp --port 2000 --out-root <runs_edit> --no-frames
```

Rules for a hand edit:

- Edit `events` and `entities`; these are what `compile_scene` passes to the executor (`compile.py:73`). `commands`, `actor_events` and `occlusion` are not read at run time.
- Give the row a new `scenario_id`. The example does not recompute `config_hash`; `run_one` treats an existing episode folder with the same id and hash as done (`scenegen_run.py:52-56`).
- Keep `status` = `VALID`, keep every `after` pointing at an existing event id, keep a fallback on `front_gap_le` and `stopped_for`.
- The offline checks of section 11 are not rerun on an edited row. `expected.phases` and `evaluator.family` must still describe the correct behaviour, because grading takes the contract from them.
- New actor kinds or roles need a branch in `_Gen.setup` (`:215-315`) and, if they move, a path record and a `_move` branch.

**Route B — extend the generator.**

1. Add or change a motif in `library.yaml` (`motifs:`) and its program in `generate._motif_program` (`generate.py:136`); entities use the boundary frame (section 16).
2. If the motif needs a new trigger, extend `_events` (`:804`), `validate_events` (`:846`), `worst_case_times` (`:886`) and `_Gen._due` (executor `:420`) together.
3. Add the placement and visibility conditions to `feasibility` (`:1000`), and a layout need to `_layout_ok` (`:449`) if the road must offer something.
4. Check `evaluator_mapping` (`:1163`): a phase list outside the four families is rejected as `EVALUATOR_UNSUPPORTED`.
5. Add the spawn branch in `_Gen.setup`. A need named `asset:<name>` rejects the scene as `UNSUPPORTED_ASSET` (`:680-682`).
6. Regenerate into a scratch directory and compare (section 14). A generator change can alter manifests; keep the existing output reachable behind a switch (`enable_v2`, `generate.py:34-40`, is the pattern in use) so that the frozen manifests still reproduce.

Gesture-intervention scenes are a third, narrow route: `marshal_bench/intervention/scenes.py` cuts one base scene per station and seed (`base_scene`, `:55`) and changes one declared factor (`make_condition` `:65-95`, `variant` `:163`); `scripts/gi_run.py build` writes the manifest (`_build`, `:28`) and `gi_run.py run` (`_run`, `:213`) executes it through `scenegen_run.run_one` with two patches (director yaw `:233-237`, parking place of a control truck `:241-245`). It reads the three v2 manifests from a fixed place (`scenes.py:29`).

## 14. Regression tests and frozen manifests

```
python -m pytest -q
python -m pytest -q tests/test_scenegen.py tests/test_decoration_clearance.py tests/test_observation_validity.py
```

`pytest.ini` restricts collection to `tests/`; the root `conftest.py` gives each run its own scratch directory under `tmp/`. The suite needs no simulator. Expected totals and the reasons for skipped tests are in the quick start, section 2.

| Area | Tests |
|---|---|
| Generator | `tests/test_scenegen.py` (arithmetic, determinism, uniqueness, event graph, expected behaviour), `tests/test_gesture_intervention.py` (scene construction; needs the v2 manifests) |
| Executor and runner | `tests/test_scenegen.py:149`, `:167`, `:178` (drive `_Gen.tick` with a stub ego: every event fires by condition for a compliant driver and by fallback for one that never stops; need the `carla` package, no server), `tests/test_decoration_clearance.py` (`push_clear`), `tests/test_observation_validity.py`, `tests/test_gesture_render_guard.py`, `tests/test_scenegen_batch_v3.py` (lock / resume) |
| Evaluators | `tests/test_phase_eval_freeze.py`, `tests/test_phase_eval_restop.py`, `tests/test_invalid_scene_not_graded.py` and `tests/test_area_eval_own_log_gt.py` (area evaluator; need the `carla` package), `tests/test_scenegen_full_run_summary.py` |
| Reference controllers | `tests/test_oracle_exp.py`, `tests/test_oracle_ped_guard.py` |

Actor spawning (`_Gen.setup`) and scripted motion (`_Gen._move`) against a simulator are not covered by a test; check them by running a scene.

Check that a change did not alter the frozen manifests: regenerate each seed into a scratch directory with the command of quick start section 2 and compare the SHA-256 of `manifest.jsonl` with the table there (the same value is written to `summary.json` as `manifest_sha256`, `scripts/scenegen.py:96`).

```
python scripts/scenegen.py generate --seed 0 --layout-expansion --v2 --layouts marshal_bench/scenegen/layouts_town03_v2.json --out <scratch> --force
sha256sum <scratch>/seed_0_layoutx/manifest.jsonl
python scripts/scenegen.py validate --manifest <scratch>/seed_0_layoutx/manifest.jsonl --v2 --layouts marshal_bench/scenegen/layouts_town03_v2.json
```

Expected first 16 hex digits: seed 0 `1e9ef8299cbf426d`, seed 1 `1c3a0267cd202342`, seed 2 `cac7aa70451ded5f`. `validate` (`scripts/scenegen.py:102-112`) rebuilds every row from (seed, template, index) and counts `config_hash` mismatches; the quick start exercises it for the first-generation generator only, so the `--v2` form above is not verified. Executor changes do not alter manifests: check them by running one scene before and after (quick start sections 4 and 8) and by scanning the traces with `scripts/icml_agent_audit.py`.

## 15. Known open issues in actor behaviour

Findings of an automated kinematic audit of recorded traces (oriented-box overlap, finite-difference speed), not of visual review. Counts are episodes of the reference run of 3,412 valid scenes with two oracle controllers (6,824 episodes; each scene is counted twice) unless another set is named. Source and method: `reports/marshal_icml_benchmark/_work/agents/AGENT_AUDIT_NOTES.md`. The counts are taken from those notes and were not recomputed; the code locations were checked against this tree.

| # | Issue | Where in code | Affected episodes | Proposed smallest fix | Status |
|---|---|---|---|---|---|
| D1 | Two cross-traffic cars end on the same point and stay inside each other | every car of one entity follows the same polyline and is clamped at its last point: executor `:283-293`, `:555-563` | 876 | give the route an exit like the lead truck's `park_after` (`:262`) at `:292`, or end car k 8 m before car k−1 | open |
| D2 | Cross traffic drives through static scene actors in the junction (crash pair, police car, cones, parked cars, pedestrians) | physics off and `set_transform` (`:130`, `:550-563`); crossing lane chosen only by distance to the nominal s (`generate.py:469-482`), not against static footprints (police car `generate.py:158`, crash pair `:203`) | 190 crash pair, 170 police car, 196 cones, 90 parked, 12 standing, 142 background pedestrians | in `_place_crossing_actors` accept a crossing lane only if its s is clear of every static vehicle, prop and standing person; otherwise reject the scene | open |
| D3 | Cones spawned inside the police car and on the barrier when the closure is in the adjacent lane | prop layout selected by `lat == 0.0` (executor `:225-228`) | 188 | choose the layout from an explicit entity field: across the lane around `e["lat"]` for a closure, along the lane for a taper | open |
| D4 | Oncoming car drives through a staged or moving cross-traffic car | oncoming starts at s + 20 m and runs a straight line from t = 0 (`:246-251`, `:564-573`) through the place where cross traffic waits (`:283-288`) | 96 | no oncoming decoration in scenes with cross traffic or a first arrival (`generate.py:621-622`), or start it upstream of the junction | open |
| D5 | Background pedestrians overlap each other at spawn; parked cars overlap each other | independent uniform draws without spacing (`generate.py:617`, `:620`); `_clear_decoration` handles only pedestrian against parked car (`:339-375`) | 199 pedestrian pairs, 30 parked pairs | minimum spacing in the generator, or extend `_clear_decoration` to pedestrian pairs | open |
| D6 | Background pedestrians placed in the crossing road, where cross traffic runs through them | s drawn from −40 to +25 m at lat −11 to −13 m (`generate.py:617`), i.e. also beside and beyond the junction | 142 | draw only upstream of the boundary (s ≤ −2 m), or drop one that projects onto a driving lane (executor `:301`) | open |
| D7 | Control truck sweeps through the officer (gesture-intervention scenes) | the control truck keeps the occluder's waiting spot and parks beyond the officer on the same line (`scripts/gi_run.py:241-244`; executor `:510-516`, `:574-588`) | 30 and 12 episodes in the two gesture-intervention run sets | start the control truck on a line that clears the officer by its half width + 1 m; reject an occlusion whose start–park segment passes within 2.5 m of a person | open |
| D8 | Recorded velocity of every scripted vehicle is 0 while it moves | physics off and `set_transform` (`:130`, `:561`, `:572`, `:587`); trace stores `get_velocity()` (`scene_trace.py:32`, `:42`) | every moving tick of oncoming, cross traffic and trucks | add a derived `kinematic_speed_mps` field in `scene_trace.py` | open |
| D9 | The legacy compliance verdict fails on a collision far outside the scene | every callback is registered with the compliance criterion, no window (`_common.py:2549-2584`, call at `:2575`) | 365 gesture-intervention episodes | register a collision with the criterion only inside the measurement window | open |
| D10 | Collision callbacks arrive after the last tick and are still recorded | the sensor listens until teardown (`_common.py:2586`, `:3312-3321`); the result is assembled in between (`:3185` onward) | 77 of 84 and 236 of 305 gesture-intervention episodes with collisions | stop the collision sensor directly after the tick loop, before `scenario_finished` is logged (`:3185`) | open |

D9 and D10 concern the legacy verdict in `result.json`, not the phase-wise grade (the reference run has no collision event). Implemented as designed, where a decision on appearance is needed rather than a fix: no speed ramps (section 9), the occluder's 1.2 s shuttle and reverse exit, the passing truck's move back to a parking place (`:521`, `:567-570`), motionless background pedestrians facing one way (`:301`), end states of routes and walks. Not determined offline: whether a scripted vehicle leaves the road (the traces hold no road geometry).

## 16. Conventions

- **Do not edit hash-pinned evaluators and oracles** (section 12). Simulation-side files may be edited; say so in the change description, because locked runs must be locked again.
- **New versions beside old ones.** A changed evaluator, oracle or gesture goes into a new file or entry with its own version string (`scripts/area_eval_v071.py` / `_v072.py` / `_v073.py`, `oracle.py` / `oracle_exp.py`, the entries of `gestures_go.GESTURES`); the old one stays byte-identical. Register a new controller in `marshal_bench/controllers/__init__.py:make_controller` (`:69-137`) or pass a `module:ClassName` path (`:130-131`); `scenegen_run.py` accepts only the names in `ALLOWED` (`:27-28`).
- **Generated data stays out of the repository:** manifests, `accepted.csv` / `rejected.csv`, episode folders, frames and videos go to a scratch or `tmp/` directory (`tmp/`, `outputs/`, `**/frames/` are in `.gitignore`). A lock file and a gesture-intervention manifest are never overwritten (`scenegen_batch_v3.py:61-62`, `gi_run.py:36-37`); use a new directory.
- **Pinned line endings:** keep the entries of `.gitattributes`; do not let an editor or tool convert the line endings of a pinned file.
- **Frames and units.**
  - World and trace: CARLA world coordinates, left-handed, z up, metres; yaw, pitch, roll in degrees, yaw positive clockwise seen from above. In an actor's own frame x is forward and y is right. `bb_extent` is the half size and `bb_offset` the box centre in the actor frame (`scene_trace.py:40-41`).
  - Scene (boundary) frame of a row: `s` in metres along the approach, boundary at `s = 0`, upstream negative; `lat` in metres to the right of the lane centre. Conversion in `_Gen.loc` (executor `:97-108`) with `boundary_xy` and `yaw_deg` from `compile.boundary_and_spawn`.
  - Time: simulation seconds, 20 Hz (0.05 s per tick), first trace record at 0.05 s; a full episode has 901 trace records. Event times, `sim_time` in the trace and telemetry use the same clock.
  - Speeds: m/s in the trace (`speed_mps`) and in entity and path values; km/h in `ego.speed_kmh`, the config `target_speed` and telemetry `ego_speed_kmh`. `scenegen_eval.py` converts to m/s for the phase evaluator (`:141`).
- **No controller name in the generator.** `generate.py` and `library.yaml` take no controller argument; a scene must not depend on which controller drives it. The generator does use the expected behaviour it derives (`derive_expected`, `generate.py:279`) when it builds a scene.
- **Privileged channel.** `config["scene"]["_gs_runtime"]` (executor `:91-94`, filled by `_publish`) carries the expected phases bound to event times for the oracles and scripted fixtures. Do not route it into the observation of an evaluated model.
