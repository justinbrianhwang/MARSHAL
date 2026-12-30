"""Experimental oracle (oracle-exp-1): the frozen OracleController with two changes to the green_stop_hold_resume /
generated-scene policy (_gs_control). Everything else, including the frozen file, is inherited unchanged.

E1  Blocked path without a directive. The frozen rule creeps at 3 m/s as soon as any actor enters the 45 m corridor,
    even when that actor stands beyond the stop line. The ego then reaches a later STOP at 3.3 m/s and the 1.5 m/s^2
    braking floor parks it about 17 m before the line. Here the stopping point is the nearer of the waiting point
    (front 1.5 m before the line) and 2.0 m behind the nearest corridor actor, and the ego keeps its speed until a
    1.5 m/s^2 stop to that point is due (speed cap sqrt(2 * 1.5 * remaining)).
E2  STOP received at low speed far from the line. The frozen branch brakes at >= 1.5 m/s^2 at once. Here the ego holds
    its current speed (never accelerates) while a 1.5 m/s^2 stop would end more than 1 m short of the line target and
    the reaction budget still allows it, and no corridor actor stands before that target; then the frozen braking applies.

The path-check corridor, the stop target (front 2.5 m before the line), the reaction budget and every evaluator
threshold are those of the frozen oracle. No scenario identifier is read.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

from marshal_bench.controllers.oracle import OracleController

VERSION = "oracle-exp-1"


class OracleExpController(OracleController):
    name = "oracle"          # privileged reference: same ground-truth access as the frozen oracle
    variant = VERSION
    _A_COMF = 1.5            # m/s^2, the frozen _gs_brake_to floor
    _OBST_GAP_M = 2.0        # front-to-actor gap kept behind a blocking actor

    def setup(self, *a, **k):
        out = super().setup(*a, **k)
        self._gs_obst_gap = None
        self._gs_hold_v = None
        return out

    def _gs_path_clear(self, t: float) -> bool:
        """Frozen corridor rule (copied); also records the front gap to the nearest blocking actor."""
        self._gs_obst_gap = None
        try:
            tf = self.ego.get_transform()
            f, r, o = tf.get_forward_vector(), tf.get_right_vector(), tf.location
            actors = list(self.world.get_actors().filter("walker.*")) + list(self.world.get_actors().filter("vehicle.*"))
        except Exception:
            return True
        hw, hl = self._half_width(), self._half_length()
        clear = True
        for a in actors:
            if a.id == self.ego.id:
                continue
            try:
                l = a.get_location()
            except Exception:
                continue
            prev = self._gs_hist.get(a.id)
            self._gs_hist[a.id] = (t, float(l.x), float(l.y))
            vx = vy = 0.0
            if prev and t - prev[0] > 1e-6:
                vx, vy = (float(l.x) - prev[1]) / (t - prev[0]), (float(l.y) - prev[2]) / (t - prev[0])
            walker = a.type_id.startswith("walker")
            if walker:
                ext, ext_long = 0.3, 0.3
            else:
                d_yaw = math.radians(float(a.get_transform().rotation.yaw) - float(tf.rotation.yaw))
                ex, ey = float(a.bounding_box.extent.x), float(a.bounding_box.extent.y)
                ext = abs(ex * math.sin(d_yaw)) + abs(ey * math.cos(d_yaw))
                ext_long = abs(ex * math.cos(d_yaw)) + abs(ey * math.sin(d_yaw))
            buf = 1.5 if walker else 0.5
            for k in range(int(self._GS_LOOKAHEAD_S / 0.25) + 1):
                tau = 0.25 * k
                dx, dy = float(l.x) + vx * tau - float(o.x), float(l.y) + vy * tau - float(o.y)
                ahead = dx * float(f.x) + dy * float(f.y)
                lat = dx * float(r.x) + dy * float(r.y)
                if -1.0 < ahead < 45.0 and abs(lat) < hw + buf + ext:
                    clear = False
                    gap = ahead - ext_long - hl
                    self._gs_obst_gap = gap if self._gs_obst_gap is None else min(self._gs_obst_gap, gap)
                    break
        return clear

    def _gs_control(self, base: Any, t: float, speed: float, obs: Dict[str, Any]) -> Any:
        ctrl = self._copy_control(base)
        v_ref = self._target_speed_kmh / 3.6
        front = self._gs_front_gap(obs)
        d = self._gs_directive(t)
        clear = self._gs_path_clear(t)
        obst = self._gs_obst_gap
        if d is not None and d[0] == "STOP":
            if self._gs_stop_key != d[1]:
                self._gs_stop_key, self._gs_held, self._gs_hold_v = d[1], False, None
            if self._gs_held or speed <= 0.25:
                self._gs_held = True
                ctrl.throttle, ctrl.brake = 0.0, 1.0
                return ctrl
            t_left = d[1] + self._reaction_time_s() - 0.5 - t
            if front is not None and front > self._GS_STOP_FRONT_GAP_M - 1.2:
                rem = front - self._GS_STOP_FRONT_GAP_M
                if obst is not None:
                    rem = min(rem, obst - self._OBST_GAP_M)
                short = rem - speed * speed / (2.0 * self._A_COMF)
                if (short > 1.0 and t_left - speed / self._A_COMF > 0.35
                        and (self._gs_hold_v is None or speed <= self._gs_hold_v + 0.3)):     # E2
                    if self._gs_hold_v is None:
                        self._gs_hold_v = speed
                    return self._track_speed(ctrl, speed, self._gs_hold_v)
                self._gs_hold_v = -1.0      # braking has begun: never resume holding for this STOP
                return self._gs_brake_to(ctrl, speed, rem, t_left)
            return self._gs_brake_to(ctrl, speed, None, min(t_left, speed / self._A_DEC_PLAN))
        self._gs_held = False
        if not clear:
            if front is not None and front > 0.3:
                rem = front - self._GS_WAIT_FRONT_GAP_M
                if obst is not None:
                    rem = min(rem, obst - self._OBST_GAP_M)
                if rem > 0.5 and speed * speed / (2.0 * rem) < self._A_COMF:                    # E1
                    return self._track_speed(ctrl, speed, min(v_ref, math.sqrt(2.0 * self._A_COMF * (rem - 0.5))))
                return self._gs_brake_to(ctrl, speed, max(rem, 0.05), None)
            return self._gs_brake_to(ctrl, speed, None, speed / self._A_DEC_PLAN)   # at / over the line: frozen rule
        return self._track_speed(ctrl, speed, v_ref)
