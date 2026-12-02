"""Far-range follow-up (development frames, director < 80 px): does a dedicated 'traffic-directing arm signal'
field detect signalling authorities better than the gesture field? Variant SC3 = SC2 strip + an arm_signal field.
TC6 and SC2 replies from bench/ are reused for comparison (same samples).
    <transfuser_ui python> c2_stage3/recog_dev/bench_far.py -> bench/bench_SC3.jsonl"""
import json, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_calls as b

SC3 = ("The image is a strip of six enlarged crops of the same person from consecutive dashcam frames over the last "
       "1.5 s, seen from a car's forward dashcam (left = oldest, right = now). " + b.SC_RULES +
       " arm_signal = yes if the person is making ANY traffic-directing arm signal toward the road (an arm raised, "
       "held out, or waving), no if the arms hang down or the person is just standing or walking.\n"
       'Reply with ONLY this JSON, no other text: {"role":"police|flagger|civilian|none|unsure",'
       '"arm_signal":"yes|no|unsure","signal":"stop|proceed|left|right|slow|none|unsure",'
       '"to_this_car":"yes|no|unsure","facing":"toward_car|sideways|away|unsure"}')
b.PROMPTS["SC3"] = SC3
S = [s for s in b.stratified(b.samples(), 280, 7) if s["h"] < 80]
print("far samples", len(S), flush=True)
with ThreadPoolExecutor(3) as ex:
    list(ex.map(lambda s: b.run_one(s, "SC3", 0), S))
print("done")
