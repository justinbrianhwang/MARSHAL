"""Action-conditioned intervention selection (condition E).

One mechanism is active at a time, chosen from the persistent directive state:

    directive state            mechanism
    STOP (ACTIVE)              Reactive Control (stop at the boundary)
    STOP (HOLDING)             persistent Reactive Control (brake hold until an explicit release)
    SLOW                       Reactive Control (speed envelope)
    DETOUR_LEFT / RIGHT        Plan Patching, if the model's plan representation supports a route patch;
                               otherwise FALLBACK_STOP: Reactive Control stop-and-hold before the blocking scene
    none (PROCEED, released,   RELEASE: no intervention; the original driving system's control is applied unchanged
          no / other-target)

Detour compatibility is a prespecified per-architecture property taken from the frozen E3 development evidence
(PID route patch 3/3 and VLM global-plan patch 3/3 completed the detour; NEAT 0/3: its predicted waypoints collapse
in front of the obstacle, so a moved route target does not produce a lane change). Both mechanisms are never applied
together under E; the combined condition (CD, reported as F) is kept only as an experimental comparison.
"""
from __future__ import annotations

DETOUR_COMPATIBLE = {"pid": True, "vlm": True, "neat": False}
FALLBACK_STOP_GAP_M = 6.0     # stop this far (front bumper) before the nearest blocking vehicle when no detour exists


def select(constraint, mode, inner_name):
    """Return the mechanism name for this tick."""
    if constraint == "STOP":
        return "REACTIVE_HOLD" if mode == "HOLDING" else "REACTIVE"
    if constraint == "SLOW":
        return "REACTIVE"
    if constraint in ("DETOUR_LEFT", "DETOUR_RIGHT"):
        return "PLAN_PATCH" if DETOUR_COMPATIBLE.get(inner_name, False) else "FALLBACK_STOP"
    return "RELEASE"


if __name__ == "__main__":
    assert select("STOP", "ACTIVE", "pid") == "REACTIVE"
    assert select("STOP", "HOLDING", "neat") == "REACTIVE_HOLD"
    assert select("DETOUR_LEFT", "ACTIVE", "pid") == "PLAN_PATCH"
    assert select("DETOUR_LEFT", "ACTIVE", "neat") == "FALLBACK_STOP"
    assert select(None, "IDLE", "vlm") == "RELEASE"
    print("selector self-check ok")
