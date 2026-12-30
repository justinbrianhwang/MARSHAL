"""Per-actor staging reference of route-blocking actors (CARLA 1.0 spawn pose).

CARLA 1.0 reports (0, 0, 0) for a newly spawned actor until the next world
tick. The staging reference must therefore come from the first observation
made after the spawn frame, compared against the requested transform; actual
movement, pushes and vanished actors must still be detected.
"""
from types import SimpleNamespace

from marshal_bench.scenarios._common import (
    STAGING_CONTACT_GRACE_FRAMES,
    STAGING_DRIFT_LIMIT_M,
    STAGING_REFERENCE_MAX_WAIT_FRAMES,
    BlockingStaging,
    _SpawnRecorder,
    _snapshot_positions,
    staging_setup_errors,
)

G = STAGING_CONTACT_GRACE_FRAMES


def _req(x, y, frame, final=None):
    r = {"requested_spawn": {"x": x, "y": y, "z": 0.3, "yaw": 0.0}, "spawn_frame": frame}
    if final is not None:
        r["requested_final"] = {"x": final[0], "y": final[1], "z": 0.3, "yaw": 0.0}
    return r


def _run(tracker, frames, end=None, contacts=()):
    """frames: [(frame, {id: (x, y)}, _)] -> all violations (observe, then finish at ``end``). ``contacts`` =
    [(frame_seen, collision_frame, other_id)]: a collision becomes visible to the runner at frame_seen."""
    out = []
    for frame, pos, _ in frames:
        out += tracker.observe(frame, pos, [(cf, o) for seen, cf, o in contacts if seen <= frame])
    if end is not None:
        out += tracker.finish(end, [(cf, o) for _seen, cf, o in contacts])
    return out


def _kinds(v):
    return [(k, kind) for k, kind, _m, _c in v]


def test_stationary_vehicle_with_invalid_spawn_read_is_clean():
    # frame 100 = spawn frame: CARLA 1.0 still reports the origin -> never used
    t = BlockingStaging([1], {1: _req(250.0, 10.0, 100)}, setup_frame=100)
    v = _run(t, [(100, {1: (0.0, 0.0)}, False)] + [(f, {1: (250.0, 10.0)}, False) for f in range(101, 140)], end=140)
    rec = t.records[1]
    assert v == []
    assert rec["status"] == "established"
    assert rec["first_valid_frame"] == 101
    assert rec["initial_discrepancy_m"] == 0.0
    assert rec["max_displacement_m"] == 0.0
    assert staging_setup_errors(v) == []


def test_invalid_pose_before_first_tick_is_not_a_reference():
    # The defect: referencing the pre-tick (0, 0) read reports ~250 m drift.
    t = BlockingStaging([1], {1: _req(250.0, 10.0, 100)}, setup_frame=100)
    assert t.observe(100, {1: (0.0, 0.0)}) == []
    assert t.records[1]["first_valid_frame"] is None
    assert _run(t, [(101, {1: (250.0, 10.0)}, False)], end=101) == []


def test_vehicle_that_moved_on_its_first_tick_is_flagged():
    t = BlockingStaging([1], {1: _req(250.0, 10.0, 100)}, setup_frame=100)
    v = _run(t, [(101, {1: (262.0, 10.0)}, False)] + [(101 + i, {1: (262.0, 10.0)}, False) for i in range(1, G + 1)])
    assert _kinds(v) == [(1, "initial_displacement")]
    assert abs(v[0][2] - 12.0) < 1e-9
    assert t.records[1]["initial_discrepancy_m"] == 12.0
    assert t.records[1]["violations"][0]["frame"] == 101
    assert staging_setup_errors(v) == [
        "staging integrity: blocking actor 1 first observed 12.0 m from its requested transform"]


def test_movement_during_asynchronous_setup_is_caught_at_the_first_observation():
    # async world: many frames pass between spawn and the first in-episode observation
    t = BlockingStaging([1], {1: _req(250.0, 10.0, 100)}, setup_frame=1600)
    v = _run(t, [(1700, {1: (255.0, 10.0)}, False)], end=1701)
    assert _kinds(v) == [(1, "initial_displacement")]


def test_vehicle_pushed_by_another_actor_is_flagged():
    t = BlockingStaging([1], {1: _req(0.5, 0.5, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (0.5, 0.5)}, False), (12, {1: (1.5, 0.5)}, False), (13, {1: (4.5, 0.5)}, False),
                 (14, {1: (6.5, 0.5)}, False)], end=40)
    assert _kinds(v) == [(1, "displacement")]   # once per actor
    assert t.records[1]["max_displacement_m"] == 6.0
    assert staging_setup_errors(v) == [
        "staging integrity: blocking actor 1 moved 4.0 m with no ego contact"]


def test_vehicle_moved_by_ego_collision_is_recorded_but_not_an_error():
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (30.0, 0.0)}, 0), (40, {1: (33.5, 0.0)}, 0), (40 + G, {1: (34.0, 0.0)}, 0)],
             contacts=[(38, 38, 1)])
    assert _kinds(v) == [(1, "displacement")]
    assert t.records[1]["violations"][0]["explained_by_ego_contact"] is True
    assert staging_setup_errors(v) == []


def test_collision_callback_arriving_after_the_movement_frame_still_counts():
    # frame 40: the ego hit the blocker and it moved; the callback is only seen at frame 42
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (30.0, 0.0)}, 0)] + [(40 + i, {1: (33.6, 0.0)}, 0) for i in range(0, G + 1)],
             contacts=[(42, 40, 1)])
    assert _kinds(v) == [(1, "displacement")]
    rec = t.records[1]["violations"][0]
    assert rec["frame"] == 40 and rec["classified_frame"] == 40 + G and rec["explained_by_ego_contact"] is True
    assert staging_setup_errors(v) == []


def test_chain_push_after_an_ego_collision_with_another_actor_is_explained():
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (30.0, 0.0)}, 0), (70, {1: (33.0, 0.0)}, 0)], end=90, contacts=[(50, 50, 77)])
    assert [c for *_x, c in v] == [True]


def test_unrelated_collision_after_the_movement_does_not_excuse_it():
    # the blocker moves at frame 40; the ego hits a different actor at frame 42 (inside the grace window)
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (30.0, 0.0)}, 0)] + [(40 + i, {1: (35.0, 0.0)}, 0) for i in range(0, G + 1)],
             contacts=[(42, 42, 77)])
    assert [c for *_x, c in v] == [False]
    assert staging_setup_errors(v) == ["staging integrity: blocking actor 1 moved 5.0 m with no ego contact"]


def test_old_collision_with_another_actor_does_not_excuse_a_later_movement():
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (30.0, 0.0)}, 0), (200, {1: (35.0, 0.0)}, 0)], end=220, contacts=[(20, 20, 77)])
    assert [c for *_x, c in v] == [False]


def test_setup_displacement_is_never_excused_by_a_collision():
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (36.0, 0.0)}, 0)], end=30, contacts=[(11, 11, 1)])
    assert _kinds(v) == [(1, "initial_displacement")] and v[0][3] is False


def test_collision_seen_only_at_episode_end_still_explains_a_last_frame_movement():
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (30.0, 0.0)}, 0), (99, {1: (34.0, 0.0)}, 0)], end=99, contacts=[(100, 99, 1)])
    assert [c for *_x, c in v] == [True]


def test_movement_inside_the_grace_window_at_episode_end_is_classified():
    t = BlockingStaging([1], {1: _req(30.0, 0.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (30.0, 0.0)}, False), (20, {1: (40.0, 0.0)}, False)], end=21)
    assert _kinds(v) == [(1, "displacement")]
    assert staging_setup_errors(v) == ["staging integrity: blocking actor 1 moved 10.0 m with no ego contact"]


def test_vehicle_legitimately_spawned_at_origin_is_valid():
    # Validity is by frame, not by coordinates: an actor at (0, 0) is fine.
    t = BlockingStaging([5], {5: _req(0.0, 0.0, 7)}, setup_frame=7)
    v = _run(t, [(7, {5: (0.0, 0.0)}, False), (8, {5: (0.0, 0.0)}, False), (9, {5: (0.1, 0.0)}, False)], end=9)
    assert v == []
    assert t.records[5]["first_valid_frame"] == 8
    assert t.records[5]["initial_discrepancy_m"] == 0.0


def test_actor_removed_right_after_spawn_is_an_explicit_error():
    t = BlockingStaging([3], {3: _req(10.0, 0.0, 20)}, setup_frame=20)
    frames = [(20 + i, {}, False) for i in range(0, STAGING_REFERENCE_MAX_WAIT_FRAMES + 1)]
    assert _run(t, frames) == []                   # still inside the wait window
    v = t.observe(20 + STAGING_REFERENCE_MAX_WAIT_FRAMES + 1, {}, [(25, 3)])
    assert _kinds(v) == [(3, "reference_failed")]
    assert t.records[3]["status"] == "error"
    assert "no valid observation" in t.records[3]["error"]
    # ego contact never explains a missing reference
    assert staging_setup_errors([(3, "reference_failed", None, True)]) == [
        "staging integrity: blocking actor 3 staging reference not established"]
    assert _run(t, [(60, {}, False)], end=61) == []   # reported once


def test_episode_ending_before_a_valid_observation_is_an_explicit_error():
    t = BlockingStaging([3], {3: _req(10.0, 0.0, 20)}, setup_frame=20)
    v = _run(t, [(21, {}, False)], end=22)
    assert _kinds(v) == [(3, "reference_failed")]
    assert t.records[3]["error"] == "episode ended before a valid observation"


def test_actor_destroyed_after_reference_is_flagged_once():
    t = BlockingStaging([3], {3: _req(10.0, 0.0, 20)}, setup_frame=20)
    v = _run(t, [(21, {3: (10.0, 0.0)}, False), (22, {}, False), (23, {}, False)], end=40)
    assert _kinds(v) == [(3, "actor_lost")]


def test_leftover_actor_from_an_earlier_scenario_is_ignored():
    # Actor 99 belongs to an earlier episode: not declared, so never tracked,
    # whatever it does; a new episode's tracker starts empty.
    t = BlockingStaging([1], {1: _req(5.0, 5.0, 10)}, setup_frame=10)
    v = _run(t, [(11, {1: (5.0, 5.0), 99: (0.0, 0.0)}, False), (12, {1: (5.0, 5.0), 99: (80.0, 0.0)}, False)], end=30)
    assert v == []
    assert set(t.records) == {1}
    t2 = BlockingStaging([2], {2: _req(1.0, 1.0, 50)}, setup_frame=50)
    assert set(t2.records) == {2} and t2.records[2]["first_valid_frame"] is None


def test_several_blocking_actors_are_tracked_independently():
    reqs = {1: _req(0.0, 0.0, 10), 2: _req(10.0, 0.0, 10), 3: _req(20.0, 0.0, 11)}
    t = BlockingStaging([1, 2, 3], reqs, setup_frame=11)
    v = _run(t, [
        (11, {1: (0.0, 0.0), 2: (10.0, 0.0), 3: (0.0, 0.0)}, False),   # 3 spawned in frame 11: not yet valid
        (12, {1: (0.0, 0.0), 2: (10.0, 0.0), 3: (20.0, 0.0)}, False),
        (13, {1: (0.0, 0.0), 2: (13.0, 0.0), 3: (20.0, 0.0)}, False),
    ], end=30)
    assert _kinds(v) == [(2, "displacement")]
    assert t.records[1]["first_valid_frame"] == 11
    assert t.records[3]["first_valid_frame"] == 12
    assert t.records[3]["initial_discrepancy_m"] == 0.0


def test_placement_repair_pose_is_the_reference_for_the_discrepancy():
    # spawned at (0, 0), then moved by the placement repair to (0, 2.0)
    t = BlockingStaging([1], {1: _req(0.0, 0.0, 10, final=(0.0, 2.0))}, setup_frame=10)
    assert _run(t, [(11, {1: (0.0, 2.0)}, False)], end=20) == []
    assert t.records[1]["requested_spawn"]["y"] == 0.0
    assert t.records[1]["initial_discrepancy_m"] == 0.0


def test_actor_not_spawned_through_the_recorder_uses_its_setup_snapshot_pose():
    # present in the setup snapshot (simulated): that pose is the reference, and a later 4 m move is caught
    t = BlockingStaging([4], {}, setup_frame=30, setup_positions={4: (7.0, 7.0)})
    assert t.records[4]["spawn_frame_source"] == "pre_existing"
    assert t.records[4]["first_valid_frame"] == 30
    v = _run(t, [(31, {4: (11.0, 7.0)}, False)], end=40)
    assert _kinds(v) == [(4, "displacement")]


def test_actor_with_no_spawn_record_and_no_setup_pose_is_an_explicit_error():
    t = BlockingStaging([4], {}, setup_frame=30, setup_positions={})
    v = _run(t, [(31, {4: (7.0, 7.0)}, False)], end=40)
    assert _kinds(v) == [(4, "reference_failed")]
    assert t.records[4]["status"] == "error"


def test_requested_spawn_pose_is_compared_at_full_precision():
    req = _req(0.0, 0.0, 0)
    req["_xy"] = (0.0004, 0.0)
    t = BlockingStaging([1], {1: req}, setup_frame=0)
    assert _run(t, [(1, {1: (2.5004, 0.0)}, 0)], end=10) == []           # exactly 2.5 m from the full-precision pose


def test_limit_is_the_existing_staging_tolerance_and_distances_use_full_precision():
    t = BlockingStaging([1], {1: _req(0.0, 0.0, 0)}, setup_frame=0)
    assert t.limit_m == STAGING_DRIFT_LIMIT_M == 2.5
    assert _run(t, [(1, {1: (0.0004, 0.0)}, False), (2, {1: (2.5004, 0.0)}, False)], end=10) == []   # 2.5 m exactly
    t = BlockingStaging([1], {1: _req(0.0, 0.0, 0)}, setup_frame=0)
    v = _run(t, [(1, {1: (0.0004, 0.0)}, False), (2, {1: (2.5009, 0.0)}, False)], end=10)        # 2.5005 m
    assert _kinds(v) == [(1, "displacement")]


def test_unreadable_pose_for_one_frame_is_not_a_lost_actor():
    t = BlockingStaging([1], {1: _req(0.0, 0.0, 0)}, setup_frame=0)
    assert _run(t, [(1, {1: (0.0, 0.0)}, 0), (2, {1: None}, 0), (3, {1: (0.0, 0.0)}, 0)], end=20) == []
    assert t.records[1]["status"] == "established"


def test_recorded_spawn_with_unknown_spawn_frame_waits_for_a_frame_after_setup():
    req = _req(250.0, 10.0, None)
    t = BlockingStaging([1], {1: req}, setup_frame=30, setup_positions={1: (0.0, 0.0)})
    assert t.records[1]["spawn_frame_source"] == "setup_end"
    assert t.observe(30, {1: (0.0, 0.0)}) == []              # setup frame: not a valid reference
    v = _run(t, [(31, {1: (262.0, 10.0)}, 0)], end=40)
    assert _kinds(v) == [(1, "initial_displacement")]


def test_repaired_final_pose_is_used_at_full_precision():
    req = _req(0.0, 0.0, 0, final=(0.0, 2.0))
    req["_final_xy"] = (0.0004, 2.0)
    t = BlockingStaging([1], {1: req}, setup_frame=0)
    assert _run(t, [(1, {1: (2.5004, 2.0)}, 0)], end=10) == []


def test_summary_has_no_internal_fields():
    t = BlockingStaging([1], {1: _req(0.0, 0.0, 0)}, setup_frame=0)
    t.observe(1, {1: (0.0, 0.0)})
    assert all(not k.startswith("_") for r in t.summary() for k in r)


# ---------------------------------------------------------------------------
# world-side helpers
# ---------------------------------------------------------------------------
class _World:
    def __init__(self):
        self.frame = 41
        self.poses = {}
        self.spawned = []

    def get_snapshot(self):
        poses, frame = self.poses, self.frame

        def find(i):
            if i not in poses:
                return None
            if poses[i] == "unreadable":
                return SimpleNamespace(get_transform=lambda: (_ for _ in ()).throw(RuntimeError("pose")))
            x, y = poses[i]
            return SimpleNamespace(get_transform=lambda: SimpleNamespace(location=SimpleNamespace(x=x, y=y, z=0.0)))
        return SimpleNamespace(frame=frame, find=find)

    def try_spawn_actor(self, bp, tf):
        a = SimpleNamespace(id=100 + len(self.spawned))
        self.spawned.append(a)
        return a

    def get_map(self):
        return "map"


def _tf(x, y):
    return SimpleNamespace(location=SimpleNamespace(x=x, y=y, z=0.5), rotation=SimpleNamespace(yaw=90.0))


def test_spawn_recorder_records_requested_transform_and_frame_and_delegates():
    w = _World()
    rec = _SpawnRecorder(w)
    a = rec.try_spawn_actor("bp", _tf(3.0, 4.0))
    assert a is w.spawned[0]
    assert rec.requests[a.id] == {"requested_spawn": {"x": 3.0, "y": 4.0, "z": 0.5, "yaw": 90.0}, "spawn_frame": 41,
                                  "_xy": (3.0, 4.0)}
    assert rec.get_map() == "map"
    assert rec.try_spawn_actor.__self__ is rec


def test_snapshot_positions_reads_one_snapshot_and_omits_absent_actors():
    w = _World()
    w.frame = 77
    w.poses = {1: (2.0, 3.0), 3: "unreadable"}
    frame, pos = _snapshot_positions(w, [SimpleNamespace(id=1), SimpleNamespace(id=2), SimpleNamespace(id=3), None])
    assert frame == 77
    assert pos == {1: (2.0, 3.0), 3: None}    # one unreadable actor does not discard the frame
    w.get_snapshot = lambda: SimpleNamespace(frame=78, find=lambda i: (_ for _ in ()).throw(RuntimeError("find")))
    assert _snapshot_positions(w, [SimpleNamespace(id=1)]) == (78, {1: None})   # lookup error = no information


# ---------------------------------------------------------------------------
# director (TrafficOfficer) pose right after spawn
# ---------------------------------------------------------------------------
def _officer(world, actor_pose, actor_id=7):
    from marshal_bench.actors.traffic_officer import TrafficOfficer
    o = TrafficOfficer.__new__(TrafficOfficer)
    o.world = world
    o.transform = _tf(10.0, 20.0)
    o._base_transform = _tf(10.0, 20.0)
    o._spawn_frame = None                    # even if the spawn frame could not be read
    o._pose_pending = True
    o._actor = SimpleNamespace(id=actor_id, get_transform=lambda: _tf(*actor_pose()))
    return o


def test_officer_pose_before_it_is_simulated_is_the_commanded_spawn_pose():
    w = _World()
    w.frame = 500
    pose = [(0.0, 0.0)]                      # CARLA 1.0 report before the next tick
    o = _officer(w, lambda: pose[0])
    tf = o.get_transform()
    assert (tf.location.x, tf.location.y) == (10.0, 20.0)
    w.frame, pose[0] = 501, (10.02, 19.98)
    w.poses[7] = pose[0]                     # simulated: present in the snapshot
    tf = o.get_transform()
    assert (tf.location.x, tf.location.y) == (10.02, 19.98)
    assert o._pose_pending is False          # decided once


def test_officer_in_async_world_is_live_as_soon_as_it_is_in_the_snapshot():
    # async: the server already simulated the walker in the frame read right after the spawn call
    w = _World()
    w.frame = 900
    w.poses[7] = (10.3, 20.0)
    o = _officer(w, lambda: (10.3, 20.0))
    tf = o.get_transform()
    assert (tf.location.x, tf.location.y) == (10.3, 20.0)


def test_officer_at_the_origin_is_reported_once_simulated():
    w = _World()
    w.frame = 7
    w.poses[7] = (0.0, 0.0)
    o = _officer(w, lambda: (0.0, 0.0))
    tf = o.get_transform()
    assert (tf.location.x, tf.location.y) == (0.0, 0.0)


def test_officer_keeps_the_commanded_pose_when_the_snapshot_cannot_be_read():
    w = _World()
    o = _officer(w, lambda: (0.0, 0.0))
    w.get_snapshot = lambda: (_ for _ in ()).throw(RuntimeError("rpc"))
    tf = o.get_transform()
    assert (tf.location.x, tf.location.y) == (10.0, 20.0)


def test_director_registry_entry_is_removed_on_destroy():
    from marshal_bench.actors import traffic_officer
    from marshal_bench.actors.traffic_officer import TrafficOfficer
    o = TrafficOfficer.__new__(TrafficOfficer)
    o._destroyed, o._aux_actors = False, []
    o._actor = SimpleNamespace(id=4242)
    o._gesture_engine = SimpleNamespace(clear_actor=lambda a: None)
    o._safe_destroy = lambda a: None
    traffic_officer._REQUESTED_XY[4242] = (1.0, 2.0)
    o.destroy()
    assert traffic_officer.requested_xy(4242) is None


def test_walker_scan_uses_the_director_spawn_position_and_reports_unknown_new_walkers():
    from marshal_bench.actors import scene_actors, traffic_officer
    traffic_officer._REQUESTED_XY[901] = (50.0, 60.0)

    def walker(i, x, y):
        return SimpleNamespace(id=i, get_location=lambda: SimpleNamespace(x=x, y=y, z=0.0))

    actors = _List([walker(901, 0.0, 0.0),     # director spawned since the last tick: reports the origin
                    walker(902, 0.0, 0.0),     # other new walker, no recorded pose: position unknown
                    walker(903, 52.0, 61.0)])  # simulated walker
    w = SimpleNamespace(get_actors=lambda: actors,
                        get_snapshot=lambda: SimpleNamespace(find=lambda i: None if i in (901, 902) else object()))
    unavailable = []
    assert scene_actors._walkers_near(w, (50.0, 60.0), radius=5.0, unavailable=unavailable) == [(50.0, 60.0), (52.0, 61.0)]
    assert unavailable == [902]
    # a far query must not place the unknown walker at the origin either
    assert scene_actors._walkers_near(w, (0.0, 0.0), radius=5.0) == []
    # one walker failing does not drop the others; without a snapshot only directors' commanded positions are used
    bad = SimpleNamespace(id=904, get_location=lambda: (_ for _ in ()).throw(RuntimeError("gone")))
    actors.insert(0, bad)
    unavailable = []
    assert scene_actors._walkers_near(w, (50.0, 60.0), radius=5.0, unavailable=unavailable) == [(50.0, 60.0), (52.0, 61.0)]
    assert unavailable == [904, 902]
    w3 = SimpleNamespace(get_actors=lambda: (_ for _ in ()).throw(RuntimeError("rpc")), get_snapshot=lambda: None)
    unavailable = []
    assert scene_actors._walkers_near(w3, (50.0, 60.0), unavailable=unavailable) == []
    assert unavailable == [scene_actors.WALKER_LIST_UNREADABLE]
    w2 = SimpleNamespace(get_actors=lambda: actors, get_snapshot=lambda: (_ for _ in ()).throw(RuntimeError("rpc")))
    unavailable = []
    assert scene_actors._walkers_near(w2, (50.0, 60.0), radius=5.0, unavailable=unavailable) == [(50.0, 60.0)]
    assert unavailable == [904, 902, 903]
    del traffic_officer._REQUESTED_XY[901]


class _List(list):
    def filter(self, _pat):
        return self
