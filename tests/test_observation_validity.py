"""Observation validity of gesture windows (marshal_bench.scenegen.observation)."""
from marshal_bench.scenegen import observation as ob

CAM = (0.0, 0.0, 0.0)            # camera at the origin looking along +x
AHEAD = (20.0, 3.0)              # a person 20 m ahead, 3 m to the side: in view, about 140 px


def win(n=40, actor=AHEAD, requested=AHEAD, boxes=(), checks=("pass",), cam=CAM, gesture="STOP", move=None):
    out = []
    for i in range(n):
        a = actor if move is None else move(i)
        out.append(ob.Sample(t=5.0 + 0.05 * i, gesture=gesture, armed=True, cam=cam,
                             actor=None if a is None else (a[0], a[1], 0.0), requested=requested,
                             boxes=list(boxes), check=checks[i] if i < len(checks) else None))
    return out


def status(w, **kw):
    rec = ob.measure(w, ego_contact=kw.get("contact", False), ego_contact_t=kw.pop("contact_t", 0.0 if kw.get("contact") else None))
    return ob.classify(rec, ego_contact=kw.pop("contact", False), **kw), rec


def test_visible_and_checked_is_valid():
    st, rec = status(win())
    assert st == ob.VALID and rec["observable_ticks"] == 40 and rec["executed_checks"] == 1


def test_zero_checks_while_observable_is_not_a_pass():
    st, _ = status(win(checks=()))
    assert st == ob.UNVERIFIED


def test_failed_render_check():
    st, _ = status(win(checks=("fail",)))
    assert st == ob.RENDER


def test_unavailable_check_is_unverified():
    st, _ = status(win(checks=("unavailable",)))
    assert st == ob.UNVERIFIED


def test_actor_sliding_out_of_view_is_displacement():
    # the sg2-51baf75698 pattern: the person leaves its requested place and is never in view
    st, rec = status(win(actor=(-5.0, 20.0), checks=()), reference_observable=False)
    assert st == ob.DISPLACED and rec["expected_visible_ticks"] == 40 and rec["visible_ticks"] == 0


def test_displacement_caused_by_ego_contact_is_model_caused():
    st, _ = status(win(actor=(-5.0, 20.0), checks=()), contact=True)
    assert st == ob.MODEL


def test_actor_vanishing_is_displacement():
    st, rec = status(win(move=lambda i: AHEAD if i < 10 else None))
    assert st == ob.DISPLACED and rec["absent_ticks"] == 30


def test_unobserved_but_reference_observed_is_model_caused():
    # the ego looks away (camera turned): the scene was observable in the compliant reference run
    st, _ = status(win(cam=(0.0, 0.0, 180.0), checks=()), reference_observable=True)
    assert st == ob.MODEL


SIDE = (5.0, 20.0)               # ahead of the ego but 76 deg off its heading: outside the 90 deg field of view


def test_unobserved_in_reference_run_is_scene_fault():
    st, _ = status(win(actor=SIDE, requested=SIDE, checks=()), reference_observable=False)
    assert st == ob.LOST


def test_unobserved_without_reference_is_unverified():
    st, _ = status(win(actor=SIDE, requested=SIDE, checks=()), reference_observable=None)
    assert st == ob.UNVERIFIED


def truck(intended):
    return ("truck", intended, ob.box(10.0, 1.5, 0.0, 2.0, 1.5))


def test_hidden_by_declared_occluder_is_intended():
    st, rec = status(win(boxes=[truck(True)], checks=("pass",)))
    assert st == ob.OCCLUDED and rec["visible_ticks"] == 40 and rec["observable_ticks"] == 0


def test_hidden_by_undeclared_actor_in_reference_run_is_scene_fault():
    st, rec = status(win(boxes=[truck(False)]), reference_observable=False)
    assert st == ob.LOST and rec["unintended_occluders"] == ["truck"]


def test_hidden_by_undeclared_actor_but_seen_in_reference_is_model_caused():
    st, _ = status(win(boxes=[truck(False)]), reference_observable=True)
    assert st == ob.MODEL


def test_partial_occlusion_is_valid():
    w = win(checks=("pass",))
    for s in w[:20]:
        s.boxes = [truck(False)]
    st, rec = status(w)
    assert st == ob.VALID and rec["observable_ticks"] == 20


def test_expected_checks_follow_the_runner_period():
    assert ob.expected_checks([5.0 + 0.05 * i for i in range(41)]) == 3      # 5.0, 6.0, 7.0


def test_windows_split_on_gesture_change_and_disarm():
    a = win(n=10, gesture="STOP") + win(n=10, gesture="PROCEED")
    for s in a[8:10]:
        s.armed = False
    assert [len(w) for w in ob.windows(a)] == [8, 10]


def test_episode_status_priority_and_no_opportunity():
    assert ob.episode_status([]) == ob.NO_OPP
    assert ob.episode_status([ob.VALID, ob.MODEL]) == ob.MODEL
    assert ob.episode_status([ob.VALID, ob.DISPLACED, ob.UNVERIFIED]) == ob.DISPLACED
    assert ob.INVALID == {ob.RENDER, ob.DISPLACED, ob.LOST}


def test_gesture_shown_only_after_the_ego_passed_is_no_opportunity():
    behind = (0.0, 0.0, 0.0)
    st, rec = status(win(actor=(-60.0, 2.0), requested=(-60.0, 2.0), cam=behind, checks=()), reference_observable=False)
    assert st == ob.NO_OPP and rec["requested_ahead_ticks"] == 0


def test_gesture_shown_after_the_pass_stays_no_opportunity_when_the_ego_turns_later():
    # behind at the start; later the road turns and the person is geometrically ahead but far outside the view
    w = win(actor=(-60.0, 2.0), requested=(-60.0, 2.0), checks=())
    for s in w[20:]:
        s.cam = (0.0, 0.0, 115.0)
    st, rec = status(w, reference_observable=False)
    assert st == ob.NO_OPP and rec["requested_ahead_ticks"] > 0 and rec["expected_visible_ticks"] == 0


def test_tiny_person_far_ahead_is_not_an_observation():
    far = (90.0, 5.0)                # in view but about 12 px tall
    st, rec = status(win(actor=far, requested=far, checks=("pass",)), reference_observable=False)
    assert rec["visible_ticks"] == 40 and rec["legible_ticks"] == 0 and st == ob.LOST


def test_tiny_person_after_the_pass_is_no_opportunity():
    w = win(actor=(-60.0, 2.0), requested=(-60.0, 2.0), checks=("pass",))
    for s in w[20:]:
        s.cam = (-150.0, 0.0, 0.0)       # the road turned back: the person is 90 m ahead, about 12 px
    st, rec = status(w, reference_observable=False)
    assert rec["visible_ticks"] == 20 and rec["legible_ticks"] == 0 and st == ob.NO_OPP


def test_passing_the_person_by_mistake_is_still_model_caused():
    st, _ = status(win(actor=(-60.0, 2.0), requested=(-60.0, 2.0), checks=()), reference_observable=True)
    assert st == ob.MODEL


# --- runner integration (_common helpers) -------------------------------------------------------------------------
from types import SimpleNamespace as NS  # noqa: E402

from marshal_bench.actors import traffic_officer as to  # noqa: E402
from marshal_bench.scenarios import _common as C  # noqa: E402


def _tf(x, y, yaw=0.0):
    return NS(location=NS(x=x, y=y, z=0.0), rotation=NS(yaw=yaw))


class _Director:
    def __init__(self, actor_id, path, gesture="STOP", performed=None):
        self.actor = NS(id=actor_id, is_alive=True)
        self.path, self.gesture, self.t = path, gesture, 0
        self.performed = performed or (lambda t: (0, 0))

    def get_actor(self):
        return self.actor

    def get_transform(self):
        return _tf(*self.path(self.t))

    def gesture_check_armed(self, t):
        return t >= 1.0

    def get_metadata(self):
        p, q = self.performed(self.t)
        return {"gesture_id": self.gesture, "gesture_render_checks_performed": p, "gesture_render_checks_passed": q}


NO_VEHICLES = {"actors": []}     # a trace record without vehicles (None means the trace is unavailable)


def _run(director, ego_contacts=(), boxes_rec=NO_VEHICLES, intended=(), contact_t=None):
    ctx = NS(ego_camera=NS(get_transform=lambda: _tf(0.0, 0.0)), intended_occluder_ids=set(intended))
    samples, pending = {}, []
    to._REQUESTED_XY[director.actor.id] = (20.0, 3.0)
    try:
        for i in range(60):
            t = 0.05 * (i + 1)
            c0 = C._render_counts(director)        # counts before this tick's check (the stub counts by time)
            director.t = t
            pending.append(C._observation_sample("officer", director, ctx, t, C._gesture_armed(director, t), c0, None))
            C._flush_observation(pending, boxes_rec, samples, ctx)
        return C._observation_result(samples, list(ego_contacts), contact_t)
    finally:
        to._REQUESTED_XY.pop(director.actor.id, None)


def test_runner_zero_checks_with_sliding_director_is_invalid():
    d = _Director(7, lambda t: (20.0, 3.0) if t < 1.0 else (-5.0, 20.0))
    res = _run(d)
    assert res["status"] == ob.DISPLACED and res["errors"] and "expected checks" in res["errors"][0]


def test_runner_ego_contact_with_director_is_model_caused_not_invalid():
    d = _Director(7, lambda t: (20.0, 3.0) if t < 1.0 else (-5.0, 20.0))
    res = _run(d, ego_contacts=[(100, 7)], contact_t={7: 0.5})
    assert res["status"] == ob.MODEL and res["errors"] == []


def test_runner_visible_director_with_a_performed_check_is_valid():
    d = _Director(7, lambda t: (20.0, 3.0), performed=lambda t: (1, 1) if t >= 1.5 else (0, 0))
    res = _run(d)
    assert res["status"] == ob.VALID and res["windows"][0]["executed_checks"] == 1


def test_runner_zero_checks_while_in_view_is_not_a_pass():
    d = _Director(7, lambda t: (20.0, 3.0))
    res = _run(d)
    assert res["status"] == ob.UNVERIFIED and res["reference_needed"] and res["errors"] == []


def test_runner_declared_occluder_is_intended():
    rec = {"actors": [{"role": "extra_0", "id": 99, "type_id": "vehicle.carlacola.actors", "alive": True,
                       "x": 10.0, "y": 1.5, "yaw": 0.0, "bb_extent": [2.0, 1.5, 1.0], "bb_offset": [0.0, 0.0, 0.0]}]}
    d = _Director(7, lambda t: (20.0, 3.0), performed=lambda t: (1, 1) if t >= 1.5 else (0, 0))
    assert _run(d, boxes_rec=rec, intended=[99])["status"] == ob.OCCLUDED
    assert _run(d, boxes_rec=rec)["status"] == ob.UNVERIFIED       # undeclared blocker: needs the reference run


def test_runner_without_gesture_actor_has_no_opportunity():
    assert C._observation_result({}, [])["status"] == ob.NO_OPP


def test_collinear_sight_line_not_blocked_by_a_disjoint_box_edge():
    # a box edge on the camera line but beyond the person does not occlude
    assert not ob._seg_cross((0.0, 0.0), (10.0, 0.0), (12.0, 0.0), (14.0, 0.0))
    assert ob._seg_cross((0.0, 0.0), (10.0, 0.0), (8.0, 0.0), (14.0, 0.0))


def test_unknown_vehicle_boxes_are_unverified_not_valid():
    w = win()
    for s in w:
        s.boxes = None
    st, rec = status(w)
    assert rec["occlusion_unknown_ticks"] == 40 and rec["legible_ticks"] == 0 and st == ob.UNVERIFIED


def test_failed_check_after_ego_contact_is_model_caused():
    st, _ = status(win(checks=("fail",)), contact=True)
    assert st == ob.MODEL


def test_displacement_checked_before_unavailable_checks():
    st, _ = status(win(checks=("unavailable",), move=lambda i: (20.0 + 0.1 * i, 3.0)))
    assert st == ob.DISPLACED


def test_runner_unavailable_trace_is_unverified_not_valid():
    d = _Director(7, lambda t: (20.0, 3.0), performed=lambda t: (1, 1) if t >= 1.5 else (0, 0))
    assert _run(d, boxes_rec=None)["status"] == ob.UNVERIFIED


def _slide_after(i0):
    return lambda i: (20.0, 3.0) if i < i0 else (20.0, 3.0 + 0.2 * (i - i0 + 1))


def test_displacement_before_a_later_contact_is_a_scene_fault():
    rec = ob.measure(win(move=_slide_after(10)), ego_contact=True, ego_contact_t=6.5)   # displaced (> 0.5 m) from t=5.6
    assert abs(rec["first_fault_t"] - 5.6) < 1e-9 and rec["fault_before_contact"] and rec["status"] == ob.DISPLACED


def test_displacement_after_contact_is_model_caused():
    rec = ob.measure(win(move=_slide_after(10)), ego_contact=True, ego_contact_t=5.45)
    assert not rec["fault_before_contact"] and rec["status"] == ob.MODEL


def test_runner_contact_time_decides_the_cause():
    d = _Director(7, lambda t: (20.0, 3.0) if t < 1.5 else (25.0, 3.0), performed=lambda t: (1, 1) if t >= 1.5 else (0, 0))
    ctx = NS(ego_camera=NS(get_transform=lambda: _tf(0.0, 0.0)), intended_occluder_ids=set())
    samples, pending = {}, []
    to._REQUESTED_XY[7] = (20.0, 3.0)
    try:
        for i in range(60):
            t = 0.05 * (i + 1)
            c0 = C._render_counts(d); d.t = t
            pending.append(C._observation_sample("officer", d, ctx, t, C._gesture_armed(d, t), c0, None))
            C._flush_observation(pending, NO_VEHICLES, samples, ctx)
        late = C._observation_result(samples, [(1, 7)], {7: 2.5})
        early = C._observation_result(samples, [(1, 7)], {7: 1.0})
        unknown = C._observation_result(samples, [(1, 7)], {})
    finally:
        to._REQUESTED_XY.pop(7, None)
    assert late["status"] == ob.DISPLACED and early["status"] == ob.MODEL and unknown["status"] == ob.UNVERIFIED


def test_displacement_just_over_the_limit_is_not_rounded_away():
    st, rec = status(win(move=lambda i: (20.0, 3.0) if i < 5 else (20.0, 3.5001)))
    assert rec["max_displacement_m"] == 0.5 and st == ob.DISPLACED
    st, _ = status(win(move=lambda i: (20.0, 3.0) if i < 5 else (20.0, 3.5)))
    assert st == ob.VALID


def test_contact_without_a_time_never_grants_model_cause():
    st, _ = status(win(actor=(-5.0, 20.0), checks=()), contact=True, contact_t=None)
    assert st == ob.UNVERIFIED
    rec = ob.measure(win(checks=("fail",)))          # measured without any contact
    assert ob.classify(rec, ego_contact=True) == ob.UNVERIFIED


def test_contact_after_the_twentieth_logged_collision_keeps_its_time(monkeypatch):
    import inspect
    from marshal_bench.scenarios import _common as C
    monkeypatch.setattr(C, "_scene_actor_group", lambda ctx, aid: None)
    records = []
    for i in range(25):                               # the collision log keeps at most 20 records
        ev = type("Ev", (), {"other_actor": type("A", (), {"id": 7 if i == 22 else 100 + i, "type_id": "walker"})()})()
        C._append_collision_identity(records, None, ev, 0.1 * i)
    assert len(records) == 20 and all(r["other_actor_id"] != 7 for r in records)
    # the runner records the first contact time per actor before, and independently of, the capped log
    src = inspect.getsource(C)
    assert src.index("contact_first_t.setdefault(") < src.index("_append_collision_identity(collision_events")
    samples = {("officer", 7): [ob.Sample(t=5.0 + 0.05 * k, gesture="STOP", armed=True, cam=CAM, actor=(-5.0, 20.0, 0.0),
                             requested=AHEAD, boxes=[], check=None) for k in range(40)]}
    res = C._observation_result(samples, [(1, 7)], {7: 1.0})
    assert res["status"] == ob.MODEL
