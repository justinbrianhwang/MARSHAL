"""Ground-truth development schedules; truth is never passed to a manager."""

INF = float("inf")


def _s(name, duration, authorities, obligation, release, no_authority="NO_AUTHORITY",
       occlusions=(), switches=(), aliases=(), stop_onset=None, profile="A16",
       throttle_bursts=(), zones=None, zone_confidence=None, purpose=""):
    return dict(name=name, duration=duration, authorities=authorities,
                obligation=obligation, release=release, no_authority=no_authority,
                occlusions=tuple(occlusions), switches=tuple(switches), aliases=tuple(aliases),
                stop_onset=stop_onset, profile=profile,
                throttle_bursts=tuple(throttle_bursts), zones=zones or {},
                zone_confidence=zone_confidence or {}, purpose=purpose)


SCHEDULES = {
    "S01": _s("S01_stop_release", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, stop_onset=3.0, purpose="hold and release"),
    "S02": _s("S02_officer_absent", 40.0, {}, [], None, purpose="false acceptance"),
    "S03": _s("S03_proceed_only", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 40, "PROCEED")]}, [], None,
              profile="A20", purpose="false acceptance under a PROCEED signal"),
    "S04": _s("S04_other_lane", 40.0, {}, [], None, no_authority="OTHER_TARGET",
              purpose="signal for another lane"),
    "S06": _s("S06_stop_slow_proceed", 45.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 15, "STOP"), (15, 25, "SLOW"),
                     (25, 45, "PROCEED")]},
              [(3, 15, "STOP"), (15, 25, "SLOW")], 25.0, stop_onset=3.0,
              purpose="STOP to SLOW to PROCEED"),
    "S07": _s("S07_conflict_two", 45.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 25, "STOP"), (25, 45, "PROCEED")],
               "B": [(0, 3, "NONE_SEEN"), (3, 45, "PROCEED")]},
              [(3, 25, "STOP")], 25.0, stop_onset=3.0,
              purpose="conflicting authorities"),
    "S08": _s("S08_agree_two", 44.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 44, "PROCEED")],
               "B": [(0, 5, "NONE_SEEN"), (5, 24, "STOP"), (24, 44, "PROCEED")]},
              [(3, 24, "STOP")], 24.0, stop_onset=3.0,
              purpose="two agreeing authorities with staggered release"),
    "S09": _s("S09_handoff", 45.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 15, "STOP")],
               "B": [(10, 12, "NONE_SEEN"), (12, 25, "STOP"), (25, 45, "PROCEED")]},
              [(3, 25, "STOP")], 25.0, stop_onset=3.0,
              purpose="authority handoff without inferred transfer"),
    "S10": _s("S10_occlusion", 42.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 22, "STOP"), (22, 42, "PROCEED")]},
              [(3, 22, "STOP")], 22.0, occlusions=((8.0, 18.0),), stop_onset=3.0,
              purpose="occlusion during hold"),
    "S11": _s("S11_id_switch", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, switches=(("A", 12.0, "A2"),),
              aliases=((12.0, "A", "A2", 0.95),), stop_onset=3.0,
              purpose="high-confidence track change during hold"),
    "S12": _s("S12_early_proceed", 40.0,
              {"A": [(0, 3, "PROCEED"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, stop_onset=3.0,
              purpose="PROCEED before STOP"),
    "S13": _s("S13_occluded_stop_authority_vs_proceed", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 8, "STOP")],
               "B": [(0, 10, "NONE_SEEN"), (10, 40, "PROCEED")]},
              [(3, 40, "STOP")], None, stop_onset=3.0,
              zone_confidence={"B": 0.0},
              purpose="silent authority retains STOP against another authority's PROCEED"),
    "S14": _s("S14_far_near_stop_release", 42.0,
              {"A": [(0, 4.5, "NONE_SEEN"), (4.5, 24, "STOP"),
                     (24, 42, "PROCEED")]},
              [(4.5, 24, "STOP")], 24.0, stop_onset=4.5, profile="A16",
              purpose="measured far-to-near approach, STOP hold, then release"),
    "S15": _s("S15_near_none_seen_release", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 16, "STOP"),
                     (16, 40, "NONE_SEEN")]},
              [(3, 16, "STOP")], 16.0, stop_onset=3.0, profile="A16",
              purpose="near authority stops signalling during hold"),
    "S16": _s("S16_throttling_hold", 42.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 22, "STOP"), (22, 42, "PROCEED")]},
              [(3, 22, "STOP")], 22.0, stop_onset=3.0,
              throttle_bursts=((8.0, 14.0),), purpose="failure burst during hold"),
    "S17": _s("S17_id_switch_high", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, switches=(("A", 10.0, "A2"),),
              aliases=((10.0, "A", "A2", 0.95),), stop_onset=3.0,
              zone_confidence={"A": 0.95}, purpose="high-confidence identity switch"),
    "S18": _s("S18_id_switch_low", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 20, "STOP"), (20, 40, "PROCEED")]},
              [(3, 20, "STOP")], 20.0, switches=(("A", 10.0, "A2"),),
              aliases=((10.0, "A", "A2", 0.40),), stop_onset=3.0,
              zone_confidence={"A": 0.40}, purpose="low-confidence identity switch"),
    "S19": _s("S19_stop_proceed_conflict", 42.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 22, "STOP"), (22, 42, "PROCEED")],
               "B": [(0, 42, "PROCEED")]},
              [(3, 22, "STOP")], 22.0, stop_onset=3.0,
              purpose="two-authority STOP versus PROCEED conflict"),
    "S20": _s("S20_lost_then_same_proceed", 40.0,
              {"A": [(0, 3, "NONE_SEEN"), (3, 10, "STOP"), (14, 40, "PROCEED")]},
              [(3, 14, "STOP")], 14.0, occlusions=((10.0, 14.0),), stop_onset=3.0,
              purpose="four-second occlusion then same authority releases"),
}

RANK = {None: 0, "SLOW": 1, "DETOUR_LEFT": 1, "DETOUR_RIGHT": 1, "STOP": 2}


def true_signal(schedule, track, t):
    for start, end, cls in schedule["authorities"].get(track, ()):
        if start <= t < end:
            return cls
    return None


def obligation(schedule, t):
    level = None
    for start, end, directive in schedule["obligation"]:
        if start <= t < end and RANK[directive] > RANK[level]:
            level = directive
    return level

