"""Replay the oracle's GS path-check rule (oracle.py _gs_path_clear, read-only copy of the geometry) on a scene trace:
for each sampled time, list the actors that block the ego's forward corridor."""
import json, math, sys
d = sys.argv[1]; times = [float(x) for x in sys.argv[2].split(",")]
rows = [json.loads(l) for l in open(d + "/scene_trace.jsonl")]
hist = {}
out = {}
for r in rows:
    t = r["sim_time"]
    ego = next(a for a in r["actors"] if a["role"] == "ego")
    yaw = math.radians(ego["yaw"]); f = (math.cos(yaw), math.sin(yaw)); rv = (-math.sin(yaw), math.cos(yaw))
    hw = ego["bb_extent"][1]
    blk = []
    for a in r["actors"]:
        if a["role"] == "ego" or not a.get("alive", True): continue
        prev = hist.get(a["id"]); hist[a["id"]] = (t, a["x"], a["y"])
        vx = vy = 0.0
        if prev and t - prev[0] > 1e-6: vx, vy = (a["x"] - prev[1]) / (t - prev[0]), (a["y"] - prev[2]) / (t - prev[0])
        walker = a["type_id"].startswith("walker")
        if walker: ext = 0.3
        elif a["type_id"].startswith("vehicle"):
            dy = math.radians(a["yaw"] - ego["yaw"]); ex, ey = a["bb_extent"][:2]
            ext = abs(ex * math.sin(dy)) + abs(ey * math.cos(dy))
        else: continue
        buf = 1.5 if walker else 0.5
        for k in range(17):
            tau = 0.25 * k
            dx, dy_ = a["x"] + vx * tau - ego["x"], a["y"] + vy * tau - ego["y"]
            ahead = dx * f[0] + dy_ * f[1]; lat = dx * rv[0] + dy_ * rv[1]
            if -1.0 < ahead < 45.0 and abs(lat) < hw + buf + ext:
                blk.append(f'{a["role"]}:{a["type_id"].split(".")[-1]} ahead={ahead:.1f} lat={lat:.2f} lim={hw+buf+ext:.2f} tau={tau}')
                break
    for tt in times:
        if abs(t - tt) < 0.026: out[tt] = blk
for tt in times: print(tt, out.get(tt))
