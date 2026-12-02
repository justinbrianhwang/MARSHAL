"""Pose sidecar for the live channel: the same MediaPipe Pose call as pose_tracks.PoseRunner, run in the interpreter
that produced the development poses (mediapipe 0.10.21). Protocol: one JSON line per request on stdin
{"w": int, "h": int, "rgb": base64 of the RGB crop bytes}; one JSON line per reply on stdout
{"lm": [[x, y, vis] x 33] | null, "wl": [[x, y, z] x 33] | null, "lat": seconds}.

    <python with mediapipe> c2_stage2/recog/pose_server.py
"""
import base64
import json
import sys
import time

import mediapipe as mp
import numpy as np

pose = mp.solutions.pose.Pose(static_image_mode=True, model_complexity=1, min_detection_confidence=0.3)
print(json.dumps({"ready": True, "mediapipe": mp.__version__}), flush=True)
for line in sys.stdin:
    q = json.loads(line)
    arr = np.frombuffer(base64.b64decode(q["rgb"]), np.uint8).reshape(q["h"], q["w"], 3)
    t0 = time.perf_counter()
    r = pose.process(arr)
    lat = time.perf_counter() - t0
    if r.pose_landmarks is None:
        out = {"lm": None, "wl": None, "lat": lat}
    else:
        out = {"lm": [[p.x, p.y, p.visibility] for p in r.pose_landmarks.landmark],
               "wl": [[p.x, p.y, p.z] for p in r.pose_world_landmarks.landmark], "lat": lat}
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
