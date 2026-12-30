"""Diagnostic wrapper of the frozen oracle: identical behaviour, plus a per-tick log of what its GS path check sees.

Writes <episode_dir>/oracle_pathcheck.jsonl: sim time, speed, the frozen _gs_path_clear verdict and, for every walker /
vehicle inside the 45 m look-ahead window, its id, type, position relative to the ego, the velocity the frozen rule
estimated and whether it blocked the corridor. The decision code is the frozen OracleController's (not copied).
"""
from __future__ import annotations

import json
import math
import os

from marshal_bench.controllers.oracle import OracleController


class OracleDiagController(OracleController):
    name = "oracle"
    variant = "oracle-diag (frozen behaviour, logged path check)"

    def set_episode_dir(self, episode_dir: str) -> None:
        super().set_episode_dir(episode_dir)
        self._diag_path = os.path.join(episode_dir, "oracle_pathcheck.jsonl")

    def _gs_path_clear(self, t: float) -> bool:
        hist_before = dict(self._gs_hist)
        clear = super()._gs_path_clear(t)
        try:
            tf = self.ego.get_transform()
            f, r, o = tf.get_forward_vector(), tf.get_right_vector(), tf.location
            rows = []
            for a in list(self.world.get_actors().filter("walker.*")) + list(self.world.get_actors().filter("vehicle.*")):
                if a.id == self.ego.id:
                    continue
                l = a.get_location()
                dx, dy = float(l.x) - float(o.x), float(l.y) - float(o.y)
                ahead, lat = dx * float(f.x) + dy * float(f.y), dx * float(r.x) + dy * float(r.y)
                prev = hist_before.get(a.id)
                v = (0.0, 0.0) if not prev or t - prev[0] <= 1e-6 else ((float(l.x) - prev[1]) / (t - prev[0]), (float(l.y) - prev[2]) / (t - prev[0]))
                if -5.0 < ahead < 60.0 and abs(lat) < 8.0 or math.hypot(*v) > 20.0:
                    rows.append(dict(id=a.id, type=a.type_id, role=a.attributes.get("role_name", ""), ahead=round(ahead, 2),
                                     lat=round(lat, 2), x=round(float(l.x), 2), y=round(float(l.y), 2),
                                     vx=round(v[0], 2), vy=round(v[1], 2)))
            spd = self.ego.get_velocity()
            rec = dict(t=round(t, 3), v=round(math.hypot(spd.x, spd.y), 3), clear=clear, actors=rows)
            with open(getattr(self, "_diag_path", "oracle_pathcheck.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except Exception:  # noqa: BLE001  (diagnostics never change the run)
            pass
        return clear
