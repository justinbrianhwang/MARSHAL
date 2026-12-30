"""Measured stopping of the benchmark's ego vehicle (vehicle.tesla.model3, default physics) in CARLA 1.0.

    python scripts/icml_braking.py <out csv> [--port 2000]

On the straight approach of station signal_off (Town03) the car is brought to a target speed with a proportional
throttle, held there for 1 s, then throttle 0 and a constant brake input are applied. Recorded from the tick of the
brake command: distance and time to standstill (< 0.05 m/s), time until deceleration first exceeds 0.5 m/s2 (actuation
delay), mean deceleration v0^2 / (2 d) and peak deceleration over a 0.25 s window. 20 Hz synchronous stepping, the
benchmark's setting. The simulator is left in the mode it was found in.
"""
import csv
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import carla  # noqa: E402

DT = 0.05
SPEEDS_KMH = (15, 20, 25, 30, 40)
BRAKES = (1.0, 0.5, 0.3)
REPS = 2


def run(world, bp, tf, v_kmh, brake):
    car = world.spawn_actor(bp, tf)
    try:
        v0 = v_kmh / 3.6
        speed = lambda: math.hypot(car.get_velocity().x, car.get_velocity().y)
        for _ in range(20):
            world.tick()
        held = 0
        for _ in range(600):
            err = v0 - speed()
            car.apply_control(carla.VehicleControl(throttle=max(0.0, min(0.75, 0.12 + 0.6 * err)), steer=0.0))
            world.tick()
            held = held + 1 if abs(v0 - speed()) < 0.25 else 0
            if held >= 20:
                break
        else:
            return None
        p0, vs, n, t_act, d = car.get_location(), [speed()], 0, None, 0.0
        while n < 400:
            car.apply_control(carla.VehicleControl(throttle=0.0, brake=brake, steer=0.0))
            world.tick()
            n += 1
            vs.append(speed())
            if t_act is None and (vs[-2] - vs[-1]) / DT > 0.5:
                t_act = n * DT
            if vs[-1] < 0.05:
                break
        p1 = car.get_location()
        d = math.hypot(p1.x - p0.x, p1.y - p0.y)
        peak = max((vs[i] - vs[i + 5]) / (5 * DT) for i in range(max(1, len(vs) - 5)))
        return dict(target_kmh=v_kmh, brake=brake, v0_mps=round(vs[0], 3), stop_distance_m=round(d, 3), stop_time_s=round(n * DT, 2),
                    actuation_delay_s=t_act, mean_decel_mps2=round(vs[0] ** 2 / (2 * d), 3) if d > 0 else None,
                    peak_decel_mps2=round(peak, 3), stopped=vs[-1] < 0.05)
    finally:
        car.destroy()
        world.tick()


def main():
    out = sys.argv[1]
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 2000
    client = carla.Client("127.0.0.1", port)
    client.set_timeout(60)
    world = client.get_world()
    s0 = world.get_settings()
    s = world.get_settings()
    s.synchronous_mode, s.fixed_delta_seconds = True, DT
    world.apply_settings(s)
    try:
        wp = world.get_map().get_waypoint(carla.Location(69.0, 130.1, 0.0))
        tf = carla.Transform(carla.Location(wp.transform.location.x, wp.transform.location.y, wp.transform.location.z + 0.4),
                             wp.transform.rotation)
        bp = world.get_blueprint_library().find("vehicle.tesla.model3")
        rows = []
        for v in SPEEDS_KMH:
            for b in BRAKES:
                for rep in range(REPS):
                    r = run(world, bp, tf, v, b)
                    if r:
                        rows.append(dict(rep=rep, **r))
                        print(rows[-1], flush=True)
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    finally:
        world.apply_settings(s0)


if __name__ == "__main__":
    main()
