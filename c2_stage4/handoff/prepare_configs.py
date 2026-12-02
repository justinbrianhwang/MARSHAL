"""Write local copies of the frozen recogniser configs with only `pose_python` replaced by $POSE_PY.

    $PY c2_stage4/handoff/prepare_configs.py   -> c2_stage4/handoff/local_configs/{stage3,stage4}/*.json

The frozen files are not modified. The script verifies that every copy differs from its frozen source in that one
field only, and prints the SHA-256 of each frozen source so it can be checked against replication/FREEZE_SHA256.txt.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "local_configs"
SRC = {"stage3": ["c2_stage3/configs/RECOGNISER_V6_FROZEN.json"],
       "stage4": [f"c2_stage4/configs/RECOGNISER_V7_DEV_P4_{x}.json" for x in ("FEASIBILITY", "STAGE3", "NONE")]}
pose = os.environ.get("POSE_PY")
if not pose:
    raise SystemExit("set POSE_PY (python of the mediapipe environment); see c2_stage4/handoff/env.example.sh")
if not Path(pose).exists():
    raise SystemExit(f"POSE_PY does not exist: {pose}")
for sub, files in SRC.items():
    (OUT / sub).mkdir(parents=True, exist_ok=True)
    for rel in files:
        raw = (WS / rel).read_bytes()
        cfg = json.loads(raw)
        new = dict(cfg, pose_python=pose)
        diff = [k for k in set(cfg) | set(new) if cfg.get(k) != new.get(k)]
        assert set(diff) <= {"pose_python"}, diff
        (OUT / sub / Path(rel).name).write_text(json.dumps(new, indent=2), encoding="utf-8")
        print(hashlib.sha256(raw).hexdigest(), rel, "-> local copy, changed:", diff or "nothing")
sys.exit(0)
