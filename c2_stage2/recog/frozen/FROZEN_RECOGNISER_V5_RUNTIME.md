# Frozen recogniser v5 — runtime dependency and pilot addendum

Frozen 2026-11-28T16:37:11+09:00, before any E4 episode, in response to review/REV5_FINDINGS.md. Complements FROZEN_RECOGNISER_V5.md (unchanged). Recipe for combined hashes as there.

## Live runtime modules and model weights

| file | sha256 |
|---|---|
| `c2/recognition/s8.py` | 4b0f6ff776a7e45881b9dd3fa5140c68f94a6cff3ae02a8ff5c8db0eb370db11 |
| `c2_stage2/recog/pose_tracks.py` | b9ef7251adc9bb6143ded3bd1e0b86ca17bbd655fad0b15aa5c9cf142080e0a8 |
| `c2_stage2/recog/run_temporal.py` | 466765e2f86cf8fc671d363b5a983c8f8d36d672c2c892de66df1bd75dd4e406 |
| `c2/adapters/directive.py` | 566504ac2baf2814ff0261944a6766da988942013b84260a464bf53802e07951 |
| `c2/adapters/controller.py` | edb38f2b9b7b43433f7f05725b2223346773c1fa392aa1182dbd5124f7681fe1 |
| `c2/adapters/reactive.py` | e945572fa65d4493545677ec6025d68d88fff83026fc773e1c80665f9cdf5ed2 |
| `../MARSHAL_area_all/reports/c2_e1_recognition_20261127/e1/prompts.py` | 3bae64215b6d22f4db524419e031698a47e1419645b66b72f4ccb7b7a295caa6 |
| `../MARSHAL_area_all/reports/c2_e1_recognition_20261127/e1/client.py` | 60015a45842b12ae9d382b5d9f58b542d2b7731777459312ed78f482b3ed4bf2 |
| `/c/Users/sunju/.cache/torch/hub/checkpoints/retinanet_resnet50_fpn_v2_coco-5905b1c5.pth` | 5905b1c544219215e544dbe319720397bc4e68de61a733a59350d7976645b769 |

## Live interpreter (transfuser_ui)

```
python 3.12.13
numpy 1.26.4
torch 2.11.0+cu128
torchvision 0.26.0+cu128
scikit-learn 1.8.0
Pillow 12.2.0
mediapipe: not installed in this interpreter (see "Pose sidecar" below)
```

## Pilot inputs and reported outputs (pilot sets are reported only, never used for selection)

| file | sha256 |
|---|---|
| `c2_stage2/recog/raw/ID-PILOT_TC6_qwen25.jsonl` | 13fdbcd1b062afa909c2d082ad103c209dd5ad55796e7c16fed85853f696085e |
| `c2_stage2/recog/raw/ID-PILOT-2_TC6_qwen25.jsonl` | 133d1d712ae0399a05225115b9acce7793f882a0a5c549004f177bf9475820ec |
| `c2/e1_dev2/recognition/ID-PILOT_S8M_qwen25.jsonl` | ebbb2dd799b9da60951407e9923ecf4022a577c0c28f6d1001e7b0be4878d5ab |
| `c2_stage2/recog/raw_s8m/ID-PILOT-2_S8M_qwen25.jsonl` | e08fa8aba76c5b4d227d6fa062497c0568fe9ee6a1a8b6bb22b68ed5cdedff26 |
| `c2/e1_dev2/capture_v1/frame_manifest_ID-PILOT.csv` | 32c1665019c91473cc87e06e71b9d484ba681b7fc82743f1e511f1da2f3f2e7e |
| `c2_stage2/recog/truth/frame_manifest_ID-PILOT-2.csv` | d4b9709b019c85646bbe727a6c6f14aeba1d74883f1728cee22600c141127f62 |
| `c2_stage2/recog/live_v5/CRITERIA_ID-PILOT.csv` | 3635c84fac04658bd08d96acddd879147208b984ed5ef8bf41ecff5db0a68eb8 |
| `c2_stage2/recog/live_v5/CRITERIA_ID-PILOT-2.csv` | 0bb0d30709fbc4b493f945dd22b062028e9cc594f3a00393085c76570362cee1 |
| `c2_stage2/recog/live_v5/ID-PILOT_observations.csv` | 3d0a9f8808baf093937a19e49bfeb379e5737cf7ecab88ba20c22751849d04ed |
| `c2_stage2/recog/live_v5/ID-PILOT-2_observations.csv` | 8c5ea7499e42a3f2739538314206cedbd4ac4965d459fde91f4fa9c4130cd563 |
| `c2_stage2/recog/live_v5/replay/ID-PILOT_REPLAY_HYBV_P3_W8_K0_PAR.csv` | 40c6c294b7f56a5046959e71187dacfc7163d77a3c8faa69d8b8293c22959afa |
| `c2_stage2/recog/live_v5/replay/ID-PILOT-2_REPLAY_HYBV_P3_W8_K0_PAR.csv` | 750c3e0671fbf3389ecd3b13c80a7471429ce5fd59dbf8aaba18e22f423cd959 |
| `c2_stage2/recog/pose/ID-PILOT` / `*.jsonl` (combined) | cc03cce04be4eb4c44df7d34b32d6d61ae7079a0709b8de7d1dbbcab10ab2920 |
| `c2_stage2/recog/pose/ID-PILOT-2` / `*.jsonl` (combined) | ba8e28668d505335f0e24412b52f39cca2d823dc3d9bb495e9629b053e1b320a |
| `c2_stage2/recog/dense_det/ID-PILOT` / `*.csv` (combined) | 667abbd7e27170806c79640a622203a322614e3b8a32cff4a3e2346fdc1f9092 |
| `c2_stage2/recog/dense_det/ID-PILOT-2` / `*.csv` (combined) | 82aace0e6aecadff933296d65a61c7340a4f61a55de40b98dbc2cdc3184559c5 |
| `c2/e1_dev2/capture_v1/ID-PILOT` / `projections.jsonl` (combined) | aea39a08ee723d5885de110bdda48edb76da07c1ef5b88e8e85bbb8ac205c10a |
| `c2_stage2/capture2/capture_v2/ID-PILOT-2` / `projections.jsonl` (combined) | 53c4b0aeffdae5b68cbe5ab3b924c97542dcadeafe343fc12c13027bda1a532f |

## Known pipeline-script limitation (REV5 finding 2, non-blocking)

run_gate_v5.sh waits for its four background replays without per-job status and writes into an existing folder; the saved v5 run was checked complete (all four logs report 72 configurations; DEV-2/DEV-3 outputs reproduced independently in REV5). A re-run must use a new empty folder.

## Pose sidecar (added 2026-11-28T16:38:41+09:00, before any E4 episode)

Recording the live interpreter showed that mediapipe is not installed in the simulator interpreter, so the live
pose step would have failed. Instead of installing it next to the simulator stack (it would add a second OpenCV
distribution), pose runs in a sidecar process under the interpreter that produced the development poses
(python 3.10.20 mediapipe 0.10.21 numpy 1.26.4). The live channel sends the same crop (pose_tracks.crop_for_pose) and applies the same landmark
conversion. Parity check: 30 boxes of DEV_3_R08_PROCEED_ONLY_00 re-posed through the sidecar from the simulator
interpreter: identical detection outcome 30/30, maximum absolute landmark difference 0.
`recognition_channel.py` changed after FROZEN_RECOGNISER_V5.md only by the sidecar class and its close hook; the
gate evidence (offline replay) does not depend on it. Runtime config = V5 config + `pose_python`.

| file | sha256 |
|---|---|
| `c2_stage2/framework/recognition_channel.py` | 1d05c4a9b94a829f0d0a9ef306875b578f54528554ad70f9610c6f109dec03fa |
| `c2_stage2/recog/pose_server.py` | 376de5d0069424c447556424b449e56f62224e3a30e1652bea56d86bb423c104 |
| `c2_stage2/recog/frozen/RECOGNISER_CONFIG_V5_RUNTIME.json` | f8e8e07e24a1a2c69988901be0440ed9aaf07a3cb3b90d3c5b8951eef50e62ab |
