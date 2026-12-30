"""Observation validity of gesture windows (pure functions; used by the runner and by the offline audit).

A gesture window is a span of ticks in which a person shows a non-IDLE gesture and the render check is armed
(onset + verify delay up to the end of the gesture). The ego must be able to observe that gesture. A window with
zero performed render checks is never a pass by itself; it is classified here.

Statuses (episode level, worst window wins, in this order):
  INVALID_GESTURE_RENDERING           a performed render check failed
  INVALID_ACTOR_DISPLACEMENT          the gesture actor left its requested position (or vanished) without ego contact
  INVALID_UNEXPECTED_VISIBILITY_LOSS  actor in place, never observable, and the reference (compliant) run could not
                                      observe it either; or occluded only by actors not declared as occluders
  UNVERIFIED                          the window could not be checked (check unavailable, inconsistent counts, no
                                      reference yet for an unobserved window)
  MODEL_CAUSED_VISIBILITY_LOSS        actor in place, never observable in this episode, observable in the reference
                                      run (the ego's own motion removed the view); or the ego displaced the actor
  INTENDED_OCCLUSION                  in view but hidden only by declared occluders
  VALID_OBSERVATION                   legible (in view, not occluded, projected height >= MIN_PERSON_PX) and at least
                                      one render check performed, none failed
  NO_OBSERVATION_OPPORTUNITY          no gesture actor, no armed window before the episode ended, or a window shown only
                                      while the person was behind the ego (e.g. a fallback release after the ego passed)

Only the INVALID_* statuses make a scene invalid. MODEL_CAUSED_VISIBILITY_LOSS keeps the scene valid, so a system
cannot turn its own error into an INVALID scene.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

HFOV_DEG, IMG_W, PERSON_H, MIN_PERSON_PX = 90.0, 1280, 1.75, 40.0
FOCAL = (IMG_W / 2) / math.tan(math.radians(HFOV_DEG / 2))
DISPLACEMENT_LIMIT_M = 0.5
VERIFY_PERIOD_S = 1.0

VALID = "VALID_OBSERVATION"
DISPLACED = "INVALID_ACTOR_DISPLACEMENT"
LOST = "INVALID_UNEXPECTED_VISIBILITY_LOSS"
RENDER = "INVALID_GESTURE_RENDERING"
NO_OPP = "NO_OBSERVATION_OPPORTUNITY"
OCCLUDED = "INTENDED_OCCLUSION"
MODEL = "MODEL_CAUSED_VISIBILITY_LOSS"
UNVERIFIED = "UNVERIFIED"
PRIORITY = [RENDER, DISPLACED, LOST, UNVERIFIED, MODEL, OCCLUDED, VALID, NO_OPP]
INVALID = {RENDER, DISPLACED, LOST}


@dataclass
class Sample:
    """One tick of one gesture actor. Poses are (x, y, yaw_deg); boxes are (label, intended, [(x, y) x4])."""
    t: float
    gesture: str
    armed: bool                         # render check armed (non-IDLE, past onset + delay, within duration)
    cam: tuple                          # camera pose
    actor: Optional[tuple]              # actor pose, None if absent
    requested: tuple                    # requested (x, y)
    boxes: list = field(default_factory=list)
    check: Optional[str] = None         # None | "pass" | "fail" | "unavailable" (performed this tick)


def project(cam, xy):
    """Depth (m), bearing (deg), in horizontal field of view, projected person height (px)."""
    yaw = math.radians(cam[2])
    dx, dy = xy[0] - cam[0], xy[1] - cam[1]
    depth = dx * math.cos(yaw) + dy * math.sin(yaw)
    lat = -dx * math.sin(yaw) + dy * math.cos(yaw)
    if depth <= 0.05:
        return depth, 180.0, False, 0.0
    bearing = math.degrees(math.atan2(abs(lat), depth))
    return depth, bearing, bearing <= HFOV_DEG / 2, FOCAL * PERSON_H / depth


def _seg_cross(p, q, a, b):
    def o(u, v, w):
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    def on(u, v, w):                    # w inside the bounding interval of segment uv
        return (min(u[0], v[0]) - 1e-9 <= w[0] <= max(u[0], v[0]) + 1e-9
                and min(u[1], v[1]) - 1e-9 <= w[1] <= max(u[1], v[1]) + 1e-9)
    d1, d2, d3, d4 = o(a, b, p), o(a, b, q), o(p, q, a), o(p, q, b)
    if abs(d1) < 1e-12 and abs(d2) < 1e-12:     # collinear: the segments must overlap
        return on(p, q, a) or on(p, q, b) or on(a, b, p) or on(a, b, q)
    return (d1 * d2 <= 0) and (d3 * d4 <= 0)


def _inside(pt, poly):
    s = [((b[0] - a[0]) * (pt[1] - a[1]) - (b[1] - a[1]) * (pt[0] - a[0])) for a, b in zip(poly, poly[1:] + poly[:1])]
    return all(v >= 0 for v in s) or all(v <= 0 for v in s)


def occluders(cam, xy, boxes):
    """Boxes crossing the camera-to-actor sight line (2-D, closed test)."""
    hit = []
    for label, intended, poly in boxes:
        if _inside(cam[:2], poly) or _inside(xy, poly) or any(
                _seg_cross(cam[:2], xy, a, b) for a, b in zip(poly, poly[1:] + poly[:1])):
            hit.append((label, intended))
    return hit


def box(x, y, yaw_deg, ex, ey, ox=0.0, oy=0.0):
    yaw = math.radians(yaw_deg)
    c, s = math.cos(yaw), math.sin(yaw)
    cx, cy = x + c * ox - s * oy, y + s * ox + c * oy
    return [(cx + c * dx - s * dy, cy + s * dx + c * dy) for dx, dy in ((ex, ey), (ex, -ey), (-ex, -ey), (-ex, ey))]


def expected_checks(times):
    """Checks the runner performs over the given in-view tick times (one per VERIFY_PERIOD_S)."""
    n, last = 0, None
    for t in times:
        if last is None or t - last >= VERIFY_PERIOD_S - 1e-9:
            n, last = n + 1, t
    return n


def windows(samples):
    """Split one actor's samples into armed windows of a constant gesture."""
    out, cur = [], []
    for s in samples:
        if s.armed and cur and s.gesture == cur[-1].gesture:
            cur.append(s)
        else:
            if cur:
                out.append(cur)
            cur = [s] if s.armed else []
    if cur:
        out.append(cur)
    return out


def measure(win, *, ego_contact=False, ego_contact_t=None):
    """Per-window record: every quantity the status needs, plus the status without a reference run.

    expected_* uses the actor's requested position seen from the actual camera (what the scene would show if the actor
    stayed in place); visible_* / observable_* use the actual position (observable = in view and not occluded).
    """
    vis_t, obs_t, exp_t, occ_any, occ_unintended = [], [], [], set(), set()
    ahead, legible, exp_legible, occ_unknown = 0, 0, 0, 0
    disp, absent, dist, px, bear = 0.0, 0, [], [], []
    fault_t = None                      # first tick with a displacement, an absence or a failed check
    for s in win:
        if fault_t is None and (s.check == "fail" or s.actor is None
                                or math.dist(s.actor[:2], s.requested) > DISPLACEMENT_LIMIT_M):
            fault_t = s.t
        d_req, _, fov_req, px_req = project(s.cam, s.requested)
        ahead += d_req > 0.05
        if fov_req:
            exp_t.append(s.t)
            exp_legible += px_req >= MIN_PERSON_PX
        if s.actor is None:
            absent += 1
            continue
        disp = max(disp, math.dist(s.actor[:2], s.requested))
        depth, b, fov, p = project(s.cam, s.actor[:2])
        dist.append(math.dist(s.cam[:2], s.actor[:2])); bear.append(b)
        if fov:
            px.append(p)
            vis_t.append(s.t)
            if s.boxes is None:         # vehicle boxes unavailable this tick: occlusion unknown, never legible
                occ_unknown += 1
                continue
            hit = occluders(s.cam, s.actor[:2], s.boxes)
            occ_any.update(lbl for lbl, _ in hit)
            occ_unintended.update(lbl for lbl, intended in hit if not intended)
            if not hit:
                obs_t.append(s.t)
                legible += p >= MIN_PERSON_PX
    checks = [s.check for s in win if s.check]
    span = (lambda ts: (round(ts[0], 2), round(ts[-1], 2)) if ts else None)
    rec = dict(
        gesture=win[0].gesture, t_start=round(win[0].t, 2), t_end=round(win[-1].t, 2), ticks=len(win),
        requested_ahead_ticks=ahead,
        requested_ahead_at_start=bool(win) and project(win[0].cam, win[0].requested)[0] > 0.05,
        expected_visible_ticks=len(exp_t), expected_legible_ticks=exp_legible, expected_window=span(exp_t), expected_checks=expected_checks(exp_t),
        visible_ticks=len(vis_t), actual_window=span(vis_t), observable_ticks=len(obs_t), legible_ticks=legible,
        reconstructed_checks=expected_checks(vis_t), executed_checks=len(checks),
        passed_checks=checks.count("pass"), failed_checks=checks.count("fail"),
        unavailable_checks=checks.count("unavailable"),
        max_displacement_m=round(disp, 3), displaced=disp > DISPLACEMENT_LIMIT_M,   # decided before rounding
        absent_ticks=absent, occlusion_unknown_ticks=occ_unknown,
        min_dist_m=round(min(dist), 2) if dist else None, max_dist_m=round(max(dist), 2) if dist else None,
        max_px_in_view=round(max(px), 1) if px else None, min_px_in_view=round(min(px), 1) if px else None,
        min_bearing_deg=round(min(bear), 1) if bear else None,
        occluded_by=sorted(occ_any), unintended_occluders=sorted(occ_unintended),
    )
    # the ego contact explains a fault only if it came no later than the fault (one tick of callback latency)
    rec.update(ego_contact_t=ego_contact_t, first_fault_t=fault_t,
               fault_before_contact=ego_contact_t is not None and fault_t is not None
               and ego_contact_t > fault_t + 0.05 + 1e-9,
               contact_time_known=ego_contact_t is not None)
    rec["status"] = classify(rec, ego_contact=ego_contact, reference_observable=None)
    return rec


def classify(rec, *, ego_contact=False, reference_observable=None):
    """Status of one measured window. reference_observable: did the compliant reference run observe this window
    (True/False), or None when no reference is available yet. The reference run itself passes False: if the
    compliant run cannot observe the gesture, the scene is at fault."""
    displaced = rec.get("displaced", rec["max_displacement_m"] > DISPLACEMENT_LIMIT_M) or rec["absent_ticks"]
    if ego_contact and (displaced or rec["failed_checks"]):
        if not rec.get("contact_time_known"):
            return UNVERIFIED           # a contact whose time is unknown cannot be ordered against the fault
        if not rec.get("fault_before_contact"):
            return MODEL                # after an ego contact the loss counts against the model, never the scene
    if rec["failed_checks"]:
        return RENDER
    if displaced:
        return DISPLACED
    if rec["unavailable_checks"]:
        return UNVERIFIED
    if rec["legible_ticks"]:            # in view, not occluded, at least MIN_PERSON_PX tall
        return VALID if rec["executed_checks"] else UNVERIFIED
    if rec.get("occlusion_unknown_ticks"):
        return UNVERIFIED               # visible ticks whose occlusion could not be determined
    if rec["visible_ticks"] and not rec["observable_ticks"] and rec["occluded_by"] and not rec["unintended_occluders"]:
        return OCCLUDED                 # in view, hidden only by declared occluders
    if reference_observable is True:
        return MODEL
    if not rec["requested_ahead_at_start"] and not rec["expected_legible_ticks"]:
        return NO_OPP                   # shown only after the ego had passed the person: nobody could observe it
    if reference_observable is False:
        return LOST
    return UNVERIFIED


def episode_status(window_statuses):
    if not window_statuses:
        return NO_OPP
    return min(window_statuses, key=PRIORITY.index)
