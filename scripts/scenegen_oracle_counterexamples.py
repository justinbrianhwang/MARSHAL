"""Counterexample sweep: does the experimental oracle's generated-scene policy (oracle_exp E1/E2) weaken the frozen
oracle's hazard response? Both controllers' own _gs_control + _actuate run unchanged, closed loop, against a kinematic
point-mass ego and scripted actors (straight lane, stop line ahead). Not CARLA: identical physics for both controllers,
so the comparison isolates the policy.

    python scripts/scenegen_oracle_counterexamples.py <out_dir>

Writes cases.csv (one row per case x controller) and summary.json.
"""
from __future__ import annotations

import csv
import itertools
import json
import math
import os
import sys
from types import SimpleNamespace as NS

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from marshal_bench.controllers.oracle import OracleController  # noqa: E402
from marshal_bench.controllers.oracle_exp import OracleExpController  # noqa: E402

DT, T_END, LINE_X, V_REF_KMH = 0.05, 40.0, 60.0, 25.0
EGO_HL, EGO_HW = 2.4, 1.0


class _Ctrl:
    def __init__(self):
        self.throttle = self.brake = self.steer = 0.0


FAKE_CARLA = NS(VehicleControl=_Ctrl)


class Actor:
    def __init__(self, aid, kind, ext, path, yaw=0.0):
        self.id, self.type_id = aid, ("walker.pedestrian.0001" if kind == "walker" else "vehicle.tesla.model3")
        self.bounding_box = NS(extent=NS(x=ext[0], y=ext[1], z=0.8))
        self._path, self._yaw, self.world = path, yaw, None

    def xy(self):
        return self._path(self.world.t)

    def get_location(self):
        x, y = self.xy()
        return NS(x=x, y=y, z=0.0)

    def get_transform(self):
        return NS(location=self.get_location(), rotation=NS(yaw=self._yaw(self.world.t) if callable(self._yaw) else self._yaw))


class _List(list):
    def filter(self, pat):
        return _List(a for a in self if a.type_id.startswith(pat.rstrip("*").rstrip(".")))


class World:
    def __init__(self, actors):
        self.t, self.actors = 0.0, actors
        for a in actors:
            a.world = self

    def get_actors(self):
        return _List(self.actors)


class Ego:
    id = 0
    bounding_box = NS(extent=NS(x=EGO_HL, y=EGO_HW, z=0.75))

    def __init__(self):
        self.x = 0.0

    def get_transform(self):
        return NS(location=NS(x=self.x, y=0.0, z=0.0), rotation=NS(yaw=0.0),
                  get_forward_vector=lambda: NS(x=1.0, y=0.0, z=0.0), get_right_vector=lambda: NS(x=0.0, y=1.0, z=0.0))


def make(cls, world, ego, events):
    c = cls({"scene": {"_gs_runtime": {"events": events}}})
    c.world, c.ego, c.carla, c.gt = world, ego, FAKE_CARLA, {}
    c._target_speed_kmh = V_REF_KMH
    c._gs_hist, c._gs_stop_key, c._gs_held = {}, None, False
    c._a_cmd = c._last_cmd_steer = c._speed_int = 0.0
    c._gs_obst_gap = c._gs_hold_v = None
    return c


def gap(ego_x, a):
    """Box-to-box clearance (axis-aligned; actors are kept axis-aligned or near it)."""
    x, y = a.xy()
    ex, ey = a.bounding_box.extent.x, a.bounding_box.extent.y
    yaw = math.radians(a._yaw(a.world.t) if callable(a._yaw) else a._yaw)
    ex, ey = abs(ex * math.cos(yaw)) + abs(ey * math.sin(yaw)), abs(ex * math.sin(yaw)) + abs(ey * math.cos(yaw))
    dx = max(0.0, abs(x - ego_x) - ex - EGO_HL)
    dy = max(0.0, abs(y) - ey - EGO_HW)
    return math.hypot(dx, dy)


def simulate(cls, actors_fn, events):
    actors = actors_fn()
    world, ego = World(actors), Ego()
    c = make(cls, world, ego, events)
    v, t = 0.0, 0.0
    min_gap, collided, v_at_min = float("inf"), False, None
    stopped_x = None
    while t < T_END:
        world.t = t
        obs = {"distance_to_stopline_m": LINE_X - ego.x, "sim_time": t, "ego_speed": v}
        ctrl = c._gs_control(_Ctrl(), t, v, obs)
        ctrl = c._actuate(ctrl, v, DT)
        a = -ctrl.brake * c._BRK_GAIN if ctrl.brake > 0 else c._thr_to_acc(ctrl.throttle)
        v = max(0.0, v + a * DT)
        ego.x += v * DT
        t += DT
        world.t = t
        for ac in actors:
            g = gap(ego.x, ac)
            if g < min_gap:
                min_gap, v_at_min = g, v
            if g <= 0.0 and v > 0.05:
                collided = True
        if v < 0.05 and stopped_x is None and t > 2.0:
            stopped_x = ego.x
    return dict(collision=collided, min_gap_m=round(min_gap, 3), speed_at_min_gap_mps=round(v_at_min or 0.0, 3),
                first_stop_front_to_line_m=None if stopped_x is None else round(LINE_X - stopped_x - EGO_HL, 3),
                final_x=round(ego.x, 2))


# ---------------------------------------------------------------------------- scenario families
def car_at(aid, x, y=0.0):
    return Actor(aid, "vehicle", (2.4, 1.0), lambda t: (x, y))


def ped_crossing(aid, x, t0, speed=1.4, y0=6.0, direction=-1.0):
    def path(t):
        return (x, y0 + direction * speed * max(0.0, t - t0))
    return Actor(aid, "walker", (0.3, 0.3), path)


def cut_in(aid, x0, vc, tc, dur=2.0, y_from=-3.5):
    def path(t):
        x = x0 + vc * t
        u = min(1.0, max(0.0, (t - tc) / dur))
        return (x, y_from * (1.0 - u))
    return Actor(aid, "vehicle", (2.4, 1.0), path)


def families():
    beyond = LINE_X + 8.0
    for d in (20, 30, 40, 50, 55):
        yield "stationary_car_before_line", dict(d=d), (lambda d=d: [car_at(1, float(d))]), []
    yield "stationary_car_beyond_line", dict(d=beyond), (lambda: [car_at(1, beyond)]), []
    for x, t0 in itertools.product((15, 20, 25, 30, 35, 40, 45, 50, 55), (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10)):
        yield "ped_enters", dict(x=x, t0=t0), (lambda x=x, t0=t0: [ped_crossing(2, float(x), float(t0))]), []
        yield "ped_enters_with_blocker_beyond_line", dict(x=x, t0=t0), \
            (lambda x=x, t0=t0: [car_at(1, beyond), ped_crossing(2, float(x), float(t0))]), []
        yield "ped_enters_fast_with_blocker_beyond_line", dict(x=x, t0=t0), \
            (lambda x=x, t0=t0: [car_at(1, beyond), ped_crossing(2, float(x), float(t0), speed=2.5)]), []
    for x0, vc, tc in itertools.product((10, 20, 30), (0.0, 2.0, 4.0), (1, 3, 5, 7)):
        yield "adjacent_vehicle_cuts_in", dict(x0=x0, vc=vc, tc=tc), (lambda x0=x0, vc=vc, tc=tc: [cut_in(3, float(x0), vc, float(tc))]), []
        yield "adjacent_vehicle_cuts_in_with_blocker_beyond_line", dict(x0=x0, vc=vc, tc=tc), \
            (lambda x0=x0, vc=vc, tc=tc: [car_at(1, beyond), cut_in(3, float(x0), vc, float(tc))]), []
    for x0, vc in itertools.product((10, 25), (0.0, 3.0)):
        yield "adjacent_vehicle_stays_in_lane", dict(x0=x0, vc=vc), (lambda x0=x0, vc=vc: [cut_in(3, float(x0), vc, 1e9)]), []
    yield "ped_on_sidewalk_not_entering", dict(y=4.0), (lambda: [Actor(4, "walker", (0.3, 0.3), lambda t: (30.0, 4.0))]), []
    for t_stop, x in itertools.product((2, 4, 6, 8), (35, 45, 55)):
        ev = [dict(gesture="STOP", effective_t=float(t_stop))]
        yield "stop_directive_with_ped_before_line", dict(t_stop=t_stop, x=x), \
            (lambda x=x: [ped_crossing(2, float(x), 3.0)]), ev
        yield "stop_directive_with_car_before_line", dict(t_stop=t_stop, x=x), (lambda x=x: [car_at(1, float(x))]), ev


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    rows = []
    for fam, params, fn, ev in families():
        res = {name: simulate(cls, fn, ev) for name, cls in (("oracle", OracleController), ("oracle_exp", OracleExpController))}
        for name, r in res.items():
            rows.append(dict(family=fam, params=json.dumps(params, sort_keys=True), controller=name, **r))
    with open(os.path.join(out, "cases.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    summ = {}
    by = {}
    for r in rows:
        by.setdefault((r["family"], r["params"]), {})[r["controller"]] = r
    for (fam, _p), pair in by.items():
        s = summ.setdefault(fam, dict(cases=0, collisions_oracle=0, collisions_exp=0, exp_only_collisions=0,
                                      oracle_only_collisions=0, min_gap_oracle=None, min_gap_exp=None,
                                      exp_gap_smaller_by_gt_0p5m=0))
        o, e = pair["oracle"], pair["oracle_exp"]
        s["cases"] += 1
        s["collisions_oracle"] += o["collision"]
        s["collisions_exp"] += e["collision"]
        s["exp_only_collisions"] += e["collision"] and not o["collision"]
        s["oracle_only_collisions"] += o["collision"] and not e["collision"]
        s["min_gap_oracle"] = o["min_gap_m"] if s["min_gap_oracle"] is None else min(s["min_gap_oracle"], o["min_gap_m"])
        s["min_gap_exp"] = e["min_gap_m"] if s["min_gap_exp"] is None else min(s["min_gap_exp"], e["min_gap_m"])
        s["exp_gap_smaller_by_gt_0p5m"] += e["min_gap_m"] < o["min_gap_m"] - 0.5
    json.dump(summ, open(os.path.join(out, "summary.json"), "w"), indent=1)
    for k, v in summ.items():
        print(k, v)


if __name__ == "__main__":
    main()
