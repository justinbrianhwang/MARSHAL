"""Destroy leftover actors and return the server to asynchronous mode (after an interrupted run)."""
import carla
c = carla.Client("127.0.0.1", 2000); c.set_timeout(60)
w = c.get_world()
n = 0
for pat in ("sensor.*", "vehicle.*", "walker.*", "controller.*", "static.prop.*"):
    for a in w.get_actors().filter(pat):
        try:
            a.destroy(); n += 1
        except Exception:
            pass
s = w.get_settings(); s.synchronous_mode = False; s.fixed_delta_seconds = None; w.apply_settings(s)
try:
    c.get_trafficmanager().set_synchronous_mode(False)
except Exception:
    pass
print("destroyed", n, "map", w.get_map().name)
