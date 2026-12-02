"""Image-only person tracker v3 = the frozen stage-1 greedy tracker (c2/e1_dev2/tracker.py) with
time-based track keeping, re-acquisition under the SAME track id, and a classification of how a track was lost.

Changes relative to the frozen tracker (which forgets a track after 8 processed frames and re-links only by appearance
when a new track is created):
  * a LOST track is kept for `keep_s` seconds of capture time (not a frame count);
  * a detection that matches a LOST track's motion-predicted box (same spatial gates, widened by the time lost) and
    whose appearance histogram is similar (cosine >= `reacq_sim`) re-acquires that track: the id is unchanged, so the
    directive manager sees the same source (event "reacquire");
  * the frozen appearance alias (new id linked to an old one) is kept for the remaining cases;
  * when a track has been lost for `confirm_s`, its loss is classified once from image geometry only:
      EXIT      the last box touched the left/right image border (within `edge_px`) or its outer edge was moving
                outward at the border-side 20 % of the image with the box growing (the vehicle is drawing level);
      OCCLUDED  any other loss (the authority is presumed still present).
    Event "lost" with {track_id, kind, last_box, lost_for_s}. EXIT requires the last >= 3 boxes to move monotonically
    outward (>= 15 px) toward a lateral image side while growing (the vehicle drawing level); an edge touch alone, or
    any ambiguous loss, is OCCLUDED. The channel additionally requires observed ego progress (REV15-1).
Inputs: boxes and the image only. No simulator state.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

_E1 = Path(__file__).resolve().parents[2] / "c2" / "e1_dev2"
if str(_E1) not in sys.path:
    sys.path.insert(0, str(_E1))
import tracker as _t1  # noqa: E402


class TrackerV3(_t1.MultiPersonTracker):
    def __init__(self, keep_s=6.0, confirm_s=0.6, reacq_sim=0.60, edge_px=10.0, width=1280, **kw):
        super().__init__(**kw)
        self.keep_s, self.confirm_s, self.reacq_sim = float(keep_s), float(confirm_s), float(reacq_sim)
        self.edge_px, self.W = float(edge_px), float(width)
        self.lost_at = {}          # track id -> capture time when it was first missed
        self.history = {}          # track id -> list of (tau, box) of the last observations
        self.classified = set()

    def _classify(self, tid):
        h = self.history.get(tid) or []
        if not h:
            return "OCCLUDED"
        if len(h) < 3:
            return "OCCLUDED"
        boxes = [b for _, b in h[-4:]]
        b0, b1 = boxes[0], boxes[-1]
        cx = [(b[0] + b[2]) / 2 for b in boxes]
        grow = (b1[3] - b1[1]) > (b0[3] - b0[1])
        right = b1[2] >= self.W - self.edge_px or (cx[-1] > 0.8 * self.W)
        left = b1[0] <= self.edge_px or (cx[-1] < 0.2 * self.W)
        out_r = all(cx[k + 1] >= cx[k] for k in range(len(cx) - 1)) and cx[-1] - cx[0] >= 15.0
        out_l = all(cx[k + 1] <= cx[k] for k in range(len(cx) - 1)) and cx[0] - cx[-1] >= 15.0
        if grow and ((right and out_r) or (left and out_l)):
            return "EXIT"
        return "OCCLUDED"

    def update_t(self, boxes, image, tau):
        dets = [tuple(float(v) for v in b) for b in boxes]
        hists = [_t1.appearance_histogram(image, b) for b in dets]
        events = []
        used = set()
        reacq = {}
        # 1. re-acquire LOST tracks kept by time (same id), before the frozen matching runs
        lost = [t for t in self.tracks.values() if t.state == "LOST" and t.track_id in self.lost_at
                and tau - self.lost_at[t.track_id] <= self.keep_s]
        cands = []
        for t in lost:
            gap = max(1, self.frame_index + 1 - t.frame_index)
            pred = t.box                       # velocity is unreliable after a loss: last box, widened gate
            pcx, pcy = _t1._centre(pred)
            diag = max(1.0, math.hypot(pred[2] - pred[0], pred[3] - pred[1]))
            for i, b in enumerate(dets):
                dcx, dcy = _t1._centre(b)
                dist = math.hypot(dcx - pcx, dcy - pcy) / diag
                hb, ht = b[3] - b[1], pred[3] - pred[1]
                lost_s = tau - self.lost_at[t.track_id]
                if dist <= self.centroid_threshold * (1.0 + 0.5 * min(lost_s, 4.0)) and 0.5 <= hb / max(ht, 1) <= 2.0:
                    sim = _t1.cosine_similarity(t.histogram, hists[i])
                    if sim >= self.reacq_sim:
                        cands.append((sim - 0.1 * dist, t.track_id, i))
        for _, tid, i in sorted(cands, reverse=True):
            if tid in reacq.values() or i in reacq:
                continue
            reacq[i] = tid
        # 2. frozen matching on the remaining detections
        rest = [i for i in range(len(dets)) if i not in reacq]
        for tid in reacq.values():           # hidden from the frozen matcher / alias pool this frame
            self.tracks[tid].state = "REACQ"
        out, ev = super().update([dets[i] for i in rest], image)
        for o in out:
            o["box_index"] = rest[o["box_index"]]
        for i, tid in reacq.items():
            t = self.tracks[tid]
            self._apply_match(t, dets[i], hists[i])
            t.frame_index = self.frame_index
            out.append({"box_index": i, "track_id": tid, "box": list(dets[i]), "state": "ACTIVE"})
            events.append({"event": "reacquire", "track_id": tid, "lost_for_s": round(tau - self.lost_at.pop(tid), 3)})
            self.classified.discard(tid)
        events += ev
        for e in ev:                          # an aliased old track lives on under the new id
            if e.get("event") == "alias":
                self.lost_at.pop(e["old"], None)
                self.classified.add(e["old"])
                self.tracks[e["old"]].state = "REMOVED"
        # 3. bookkeeping: loss time, classification after confirm_s, retire after keep_s
        active = {o["track_id"] for o in out}
        for tid, t in self.tracks.items():
            if tid in active:
                self.lost_at.pop(tid, None)
                h = self.history.setdefault(tid, [])
                h.append((tau, tuple(t.box)))
                del h[:-6]
                continue
            if t.state == "REMOVED" and (tid not in self.lost_at or tid in self.classified and
                                         any(e.get("old") == tid for e in self.aliases)):
                continue
            if t.state in ("LOST", "REMOVED"):
                if t.state == "REMOVED" and tid in self.lost_at and tau - self.lost_at[tid] <= self.keep_s:
                    t.state = "LOST"           # the frozen frame-count retirement is replaced by keep_s
                self.lost_at.setdefault(tid, tau)
                lf = tau - self.lost_at[tid]
                if lf >= self.confirm_s and tid not in self.classified:
                    self.classified.add(tid)
                    events.append({"event": "lost", "track_id": tid, "kind": self._classify(tid),
                                   "last_box": [round(v, 1) for v in t.box], "lost_for_s": round(lf, 3)})
                if lf > self.keep_s:
                    t.state = "REMOVED"
                    self.lost_at.pop(tid, None)
        return out, events
