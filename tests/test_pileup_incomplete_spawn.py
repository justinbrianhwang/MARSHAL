"""A pileup that cannot spawn all its vehicles is recorded as an infeasible scene and is not repaired (offline fakes)."""
from types import SimpleNamespace as NS

import marshal_bench.actors.scene_actors as SA


class _Carla:
    Location = staticmethod(lambda x=0.0, y=0.0, z=0.0: NS(x=x, y=y, z=z))
    Rotation = staticmethod(lambda yaw=0.0, pitch=0.0, roll=0.0: NS(yaw=yaw))
    Transform = staticmethod(lambda loc, rot: NS(location=loc, rotation=rot))


class _World:
    """Spawns succeed only for the first `ok` pileup slots (x < 6.5 m along the route)."""
    def __init__(self, ok):
        self.ok_x = 6.0 * ok - 5.5

    def try_spawn_actor(self, bp, tf):
        return NS(type_id=bp, set_simulate_physics=lambda _b: None) if tf.location.x < self.ok_x else None

    def get_blueprint_library(self):
        return None


def _spawn(monkeypatch, ok, n=3):
    wp = NS(transform=NS(location=NS(x=0.0, y=0.0, z=0.0), rotation=NS(yaw=0.0),
                         get_forward_vector=lambda: NS(x=1.0, y=0.0), get_right_vector=lambda: NS(x=0.0, y=1.0)))
    monkeypatch.setattr(SA, "import_carla", lambda: _Carla)
    monkeypatch.setattr(SA, "route_waypoint", lambda *a: wp)
    monkeypatch.setattr(SA, "_four_wheelers", lambda _lib: ["vehicle.a", "vehicle.b"])
    called = []
    monkeypatch.setattr(SA, "_validate_and_place", lambda *a: called.append(1))
    SA.pop_feasibility_reports()
    SA.spawn_crash_pileup(_World(ok), NS(location=NS(x=0.0, y=0.0, z=0.0)), n=n, distance=40.0, seed=0, detour_side="left")
    return SA.pop_feasibility_reports(), called


def test_incomplete_pileup_is_infeasible_and_not_repaired(monkeypatch):
    reps, called = _spawn(monkeypatch, ok=2)
    assert len(reps) == 1 and reps[0]["feasible"] is False and reps[0]["repaired"] is False
    assert "2/3" in reps[0]["reason"] and not called


def test_complete_pileup_goes_to_validation(monkeypatch):
    reps, called = _spawn(monkeypatch, ok=3)
    assert reps == [] and called == [1]
