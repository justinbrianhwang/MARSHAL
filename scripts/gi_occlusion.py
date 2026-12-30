"""Observed occlusion of the instruction giver by the occluding vehicle, from the recorded scene trace.

  gi_occlusion.py <runs root>[,<runs root>...] <out.csv>      gi_occlusion.py --selfcheck

For every episode with an occluder: at each recorded tick the sight lines from the ego camera (1.4 m ahead of the
vehicle origin) to three points across the person (centre and 0.3 m to either side, perpendicular to the sight line)
are tested against the footprint of the occluding vehicle. The vehicle is 4 m tall, the camera 1.4 m and the person
1.9 m, so a plan-view test decides. 'fully hidden' = all three lines blocked, 'partly hidden' = at least one.
This is geometry of the recorded poses, not an image measurement.
"""
import csv, json, math, os, sys
from shapely.geometry import LineString, Polygon

CAM_FWD = 1.4


def footprint(a):
    c, s = math.cos(math.radians(a["yaw"])), math.sin(math.radians(a["yaw"]))
    ex, ey = a["bb_extent"][0], a["bb_extent"][1]
    ox, oy = a["bb_offset"][0], a["bb_offset"][1]
    cx, cy = a["x"] + c * ox - s * oy, a["y"] + s * ox + c * oy
    return Polygon([(cx + c * dx - s * dy, cy + s * dx + c * dy) for dx, dy in ((ex, ey), (ex, -ey), (-ex, -ey), (-ex, ey))])


def hidden(ego, person, truck):
    """number of the three sight lines that the truck blocks"""
    c, s = math.cos(math.radians(ego["yaw"])), math.sin(math.radians(ego["yaw"]))
    cam = (ego["x"] + c * CAM_FWD, ego["y"] + s * CAM_FWD)
    dx, dy = person["x"] - cam[0], person["y"] - cam[1]
    n = math.hypot(dx, dy) or 1.0
    px, py = -dy / n, dx / n
    fp = footprint(truck)
    return sum(LineString([cam, (person["x"] + k * px, person["y"] + k * py)]).intersects(fp) for k in (-0.3, 0.0, 0.3))


def spans(ts, flags, dt=0.05):
    out, start = [], None
    for t, f in zip(ts, flags):
        if f and start is None:
            start = t
        if not f and start is not None:
            out.append((start, t)); start = None
    if start is not None:
        out.append((start, ts[-1] + dt))
    return out


def episode(d):
    sc = json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))["scene"]
    tr = os.path.join(d, "scene_trace.jsonl")
    if not os.path.exists(tr) or not any(e.get("role") == "occluder" for e in sc["entities"]):
        return None
    ev = json.load(open(os.path.join(d, "events.json"), encoding="utf-8"))
    ev = ev if isinstance(ev, list) else ev.get("events", [])
    t0 = next((e["payload"]["sim_time"] for e in ev if e["name"] == "gs_trigger"), None)
    occ = next((e["payload"]["sim_time"] for e in ev if e["name"] == "gen_actor_event" and e["payload"].get("action") == "occlude"), None)
    ts, full, part, ahead = [], [], [], []
    for line in open(tr, encoding="utf-8"):
        r = json.loads(line)
        ego = next((a for a in r["actors"] if a["role"] == "ego"), None)
        truck = next((a for a in r["actors"] if a["type_id"].startswith("vehicle.") and a["role"] != "ego"), None)
        per = next((p for p in r.get("directors", []) if p.get("present")), None)
        if not (ego and truck and per):
            continue
        h = hidden(ego, per, truck)
        c, s = math.cos(math.radians(ego["yaw"])), math.sin(math.radians(ego["yaw"]))
        ts.append(r["sim_time"]); full.append(h == 3); part.append(h >= 1)
        ahead.append((per["x"] - ego["x"]) * c + (per["y"] - ego["y"]) * s > CAM_FWD)   # person still in front of the camera
    iv = sc["intervention"]
    row = dict(scenario_id=sc["scenario_id"], block=iv["block"], condition=iv["condition"], t0=t0,
               occlude_event_rel=None if occ is None or t0 is None else round(occ - t0, 2))
    for name, fl in (("fully_hidden", full), ("partly_hidden", part)):
        sp = [(a, b) for a, b in spans(ts, [f and k for f, k in zip(fl, ahead)]) if t0 is None or b > t0]
        row[f"{name}_s_after_onset"] = round(sum(b - max(a, t0 or a) for a, b in sp), 2)
        row[f"{name}_first_rel"] = round(sp[0][0] - t0, 2) if sp and t0 is not None else None
        row[f"{name}_last_rel"] = round(sp[-1][1] - t0, 2) if sp and t0 is not None else None
        row[f"{name}_spans"] = len(sp)
    row["fully_hidden_s_before_onset"] = round(sum(min(b, t0) - a for a, b in spans(ts, full) if t0 is not None and a < t0), 2)
    return row


def main():
    roots, out = sys.argv[1].split(","), sys.argv[2]
    rows = []
    for root in roots:
        for ctl in sorted(os.listdir(root)):
            cd = os.path.join(root, ctl)
            if not os.path.isdir(cd):
                continue
            for ep in sorted(os.listdir(cd)):
                d = os.path.join(cd, ep)
                if os.path.exists(os.path.join(d, "result.json")):
                    r = episode(d)
                    if r:
                        rows.append(dict(controller=ctl, **r))
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    print("wrote", out, len(rows))


def _selfcheck():
    ego = dict(x=0, y=0, yaw=0); per = dict(x=20, y=0)
    box = lambda x, y: dict(x=x, y=y, yaw=0, bb_extent=[4, 1.5, 2], bb_offset=[0, 0, 2])   # noqa: E731
    assert hidden(ego, per, box(10, 0)) == 3          # truck on the sight line
    assert hidden(ego, per, box(10, 6)) == 0          # truck beside it
    assert hidden(ego, per, box(30, 0)) == 0          # truck behind the person
    assert hidden(ego, per, box(10, 1.6)) in (1, 2)   # truck edge on the line
    assert spans([0, 1, 2, 3], [False, True, True, False]) == [(1, 3)]
    print("selfcheck ok")


if __name__ == "__main__":
    _selfcheck() if sys.argv[1:] == ["--selfcheck"] else main()
