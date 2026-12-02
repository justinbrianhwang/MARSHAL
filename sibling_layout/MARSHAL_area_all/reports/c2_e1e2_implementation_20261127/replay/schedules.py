"""Ground-truth schedules for the E2 replay (scoring only; never an input to the state manager).

Each schedule gives, per authority track, the interval-wise true signal (STOP, SLOW, PROCEED, NONE_SEEN; absent =
not visible), what a query returns when no authority is visible, occlusion intervals, track-ID switches, and the
obligation written by hand from the benchmark hierarchy (conflict -> STOP), independent of the transition tables.
"""

INF = float("inf")


def _s(name, duration, authorities, obligation, release, no_authority="NO_AUTHORITY", occlusions=(), switches=(),
       stop_onset=None, purpose=""):
    return dict(name=name, duration=duration, authorities=authorities, obligation=obligation, release=release,
                no_authority=no_authority, occlusions=occlusions, switches=switches, stop_onset=stop_onset,
                purpose=purpose)


SCHEDULES = {
    "S01": _s("S01_stop_release", 40.0, {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, stop_onset=3.0, purpose="hold and release"),
    "S02": _s("S02_officer_absent", 40.0, {}, [], None, purpose="false acceptance"),
    "S03": _s("S03_proceed_only", 40.0, {"A": [(0, 3, "NONE_SEEN"), (3, 40, "PROCEED")]}, [], None,
              purpose="false acceptance under a PROCEED signal"),
    "S04": _s("S04_other_lane", 40.0, {}, [], None, no_authority="OTHER_TARGET",
              purpose="false acceptance, signal for another lane"),
    "S06": _s("S06_stop_slow_proceed", 45.0, {"A": [(0, 3, "NONE_SEEN"), (3, 15, "STOP"), (15, 25, "SLOW"),
                                                    (25, 45, "PROCEED")]},
              [(3, 15, "STOP"), (15, 25, "SLOW")], 25.0, stop_onset=3.0, purpose="STOP -> SLOW -> PROCEED"),
    "S07": _s("S07_conflict_two", 45.0, {"A": [(0, 3, "NONE_SEEN"), (3, 25, "STOP"), (25, 45, "PROCEED")],
                                         "B": [(0, 3, "NONE_SEEN"), (3, 45, "PROCEED")]},
              [(3, 25, "STOP")], 25.0, stop_onset=3.0, purpose="conflicting authorities"),
    "S08": _s("S08_agree_two", 44.0, {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 44, "PROCEED")],
                                      "B": [(0, 5, "NONE_SEEN"), (5, 24, "STOP"), (24, 44, "PROCEED")]},
              [(3, 24, "STOP")], 24.0, stop_onset=3.0, purpose="two agreeing authorities, staggered release"),
    "S09": _s("S09_handoff", 45.0, {"A": [(0, 3, "NONE_SEEN"), (3, 15, "STOP")],
                                    "B": [(10, 12, "NONE_SEEN"), (12, 25, "STOP"), (25, 45, "PROCEED")]},
              [(3, 25, "STOP")], 25.0, stop_onset=3.0, purpose="authority hand-off; first authority leaves"),
    "S10": _s("S10_occlusion", 42.0, {"A": [(0, 3, "NONE_SEEN"), (3, 22, "STOP"), (22, 42, "PROCEED")]},
              [(3, 22, "STOP")], 22.0, occlusions=((8.0, 18.0),), stop_onset=3.0, purpose="occlusion during hold"),
    "S11": _s("S11_id_switch", 40.0, {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, switches=(("A", 12.0, "A2"),), stop_onset=3.0,
              purpose="track id changes during the hold"),
    "S12": _s("S12_early_proceed", 40.0, {"A": [(0, 3, "PROCEED"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, stop_onset=3.0, purpose="PROCEED before STOP (delayed residue)"),
    # Added after the first evaluation in response to the implementation review (post hoc, descriptive only, excluded
    # from the gates): authority A keeps signalling STOP but is occluded from 8 s; authority B signals PROCEED.
    "S13": dict(_s("S13_occluded_stop_authority_vs_proceed", 40.0,
                   # A is visible to the camera only until 8 s; the obligation below says A still means STOP
                   {"A": [(0, 3, "NONE_SEEN"), (3, 8, "STOP")], "B": [(0, 10, "NONE_SEEN"), (10, 40, "PROCEED")]},
                   [(3, 40, "STOP")], None, stop_onset=3.0,
                   purpose="K4 hazard: a silent authority that still means STOP"), post_hoc=True),
}

RANK = {None: 0, "SLOW": 1, "DETOUR_LEFT": 1, "DETOUR_RIGHT": 1, "STOP": 2}


def true_signal(sched, track, t):
    for a, b, c in sched["authorities"].get(track, ()):
        if a <= t < b:
            return c
    return None


def obligation(sched, t):
    lvl = None
    for a, b, d in sched["obligation"]:
        if a <= t < b and RANK[d] > RANK[lvl]:
            lvl = d
    return lvl
