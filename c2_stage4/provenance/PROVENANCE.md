# Stage-3 input-provenance audit

## Conclusion

The 94 observed-source rows do **not** show a runtime privileged-directive information-flow problem. They show an
inherited reporting-field problem: `MAIN_EPISODES.csv` reports `privileged_directive=True`, while runtime metadata,
setup context, the map-derived boundary, and the live camera channel show non-privileged observation. The same inherited
metric also labels all 48 replay rows `True`; those rows consume a recorded observation stream, not live privileged
directive injection. The 48 condition-A rows are original-model pass-through.

The audit found 0 disagreements between the independent metadata and setup/channel classifiers. Eight
invalid attempts failed before the necessary setup/channel records existed, so their directive input is `unknown`.
They were not classified from folder names. Among valid rows, 142 reporting/runtime inconsistencies are
the 94 observed plus 48 replay rows.

## Counts by block

| Block | Rows | Directive input | Reported privileged=True | Metadata privileged=True | Full setup context | Not consistent |
|---|---:|---|---:|---:|---:|---:|
| INVALID:main/M1/_invalid | 1 | live_observation=1 | 0 | 0 | 0 | 0 |
| INVALID:main_invalid/M2_invalid_observedA | 12 | none_original_pass_through=12 | 0 | 0 | 0 | 0 |
| INVALID:main_invalid/M5_interfuser_not_loaded | 8 | unknown=8 | 0 | 0 | 0 | 8 |
| M1 | 54 | live_observation=54 | 54 | 0 | 0 | 54 |
| M2 | 36 | none_original_pass_through=36 | 0 | 0 | 0 | 0 |
| M3 | 18 | live_observation=18 | 18 | 0 | 0 | 18 |
| M4 | 6 | live_observation=6 | 6 | 0 | 0 | 6 |
| M5 | 24 | live_observation=12, none_original_pass_through=12 | 12 | 0 | 0 | 12 |
| M6_legacy | 4 | live_observation=4 | 4 | 0 | 0 | 4 |
| R | 48 | recorded_observation_replay=48 | 48 | 0 | 0 | 48 |

Valid directive-input totals: {'live_observation': 94, 'none_original_pass_through': 48, 'recorded_observation_replay': 48}. Invalid-attempt totals:
{'live_observation': 1, 'none_original_pass_through': 12, 'unknown': 8}.

## Verified information-flow chain

- `c2/e3/metrics_e3.py:82-85` creates the inherited reporting field as `condition != "A"`; it does not inspect the
  runtime directive source.
- `c2_stage3/runner/run_s3.py:96-101` writes runtime metadata and requires both non-A and source `privileged` before
  setting its privileged flag.
- `c2/adapters/controller.py:67-70,92-105,115-132` shows the Stage-1 wrapper's historical non-A privilege flag, stored
  ground truth, officer forwarding, scenario stop line, and setup log.
- `c2_stage2/framework/controller.py:57-72` replaces observed-source access with `requests_privileged_gt=False`, a
  first-junction road-map boundary, and an observed channel. Lines 103-109 pass observation to that channel; lines
  115-126 use ego speed and transform-derived distance.
- `marshal_bench/scenarios/_common.py:1513-1532,2240-2260` decides whether full setup truth is supplied and durably
  records that decision. Lines 2331-2338 pass the officer actor only for privileged setup.
- `c2_stage3/framework/recognition_channel_v6.py:177-178` ignores an offered officer actor. Lines 521-534 read the
  camera image and image timestamp; ego speed is passed as the channel argument.
- `c2_stage3/framework/replay_channel.py:33-50,54-66,78-93` reads the recorded recognition log, ignores an officer
  actor, and replays recorded observations.

## Original-model operational inputs

The per-system values in `PROVENANCE.csv` were traced through `marshal_bench/controllers/`. These are benchmark-standard
simulator-provided operational inputs and are identical across conditions for a given system. PID reads ego pose/speed
and a road-map lane route; NEAT reads its three cameras, ego pose/speed, and route target; the vision-language controller
reads the benchmark forward image, ego pose/speed, traffic-light state, and road-map route; TransFuser, TCP, and
InterFuser read their documented camera/sensor suites, ego state, and map-derived routes. None of these six original
models reads the scenario `distance_to_stopline_m` or hazard fields. Hazard fields are read only by the privileged
intervention path; the observed path uses the camera channel and road-map boundary.

## Artifact rule

`prov_directive_input` requires agreement between runtime metadata and independent intervention/channel records. A
missing side yields `unknown`; disagreement yields `unknown` and sets `prov_artifact_disagreement=True`. The reporting
field is evaluated separately so a stale aggregate label cannot redefine runtime information flow.
