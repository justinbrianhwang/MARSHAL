"""TrackerV4 = the frozen TrackerV3 (c2_stage3/framework/tracker_v3.py) with pair-specific ACTIVE-track priority.

Defect found in the Stage-4 pilot (s4_observed_pid_gs_stop_C_s200): TrackerV3 runs re-acquisition of LOST tracks BEFORE
the frozen matcher sees the ACTIVE tracks. Once a duplicate id exists for the same person (frequent for small far-range
boxes), the LOST duplicate re-acquires the detection, the ACTIVE track goes unmatched -> LOST, and the next frame the
roles swap: the id ping-pongs every frame (ids 3,1,3,1 ...), so the directive manager never sees a consistent source.

Change (one rule, REV1-2 revision): before re-acquisition, every ACTIVE track claims its best detection (greedy by IoU
with its predicted box, IoU >= CLAIM_IOU, one detection per track); LOST tracks may re-acquire only UNCLAIMED
detections. A second person whose own detection is unclaimed still re-acquires under its own id, and loss clocks /
EXIT-OCCLUDED classification are exactly V3's (nothing is hidden). `update_t` below is V3's text with only the two
marked V4 lines added. Inputs: boxes + image only.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "c2_stage3" / "framework"))
import tracker_v3  # noqa: E402

_t1 = tracker_v3._t1
CLAIM_IOU = 0.3


class TrackerV4(tracker_v3.TrackerV3):
    def update_t(self, boxes, image, tau):
        dets = [tuple(float(v) for v in b) for b in boxes]
        hists = [_t1.appearance_histogram(image, b) for b in dets]
        events = []
        used = set()
        reacq = {}
        # V4: ACTIVE tracks claim their best detection first (greedy, IoU >= CLAIM_IOU with the predicted box); a LOST
        # track may re-acquire only an UNCLAIMED detection (pair-specific priority; loss clocks are not touched)
        nxt = self.frame_index + 1
        pairs = sorted(((_t1.iou(t.predicted_box(nxt), b), t.track_id, i)
                        for t in self.tracks.values() if t.state == "ACTIVE"
                        for i, b in enumerate(dets)), reverse=True)
        claimed, claimers = set(), set()
        for ov, tid, i in pairs:
            if ov < CLAIM_IOU:
                break
            if tid in claimers or i in claimed:
                continue
            claimers.add(tid)
            claimed.add(i)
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
                if i in claimed:
                    continue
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


def _img(boxes):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (1280, 720), (90, 90, 90))
    d = ImageDraw.Draw(img)
    for b, col in boxes:
        d.rectangle(b, fill=col)
    return img


def _selfcheck():
    res = {}
    # (a) the pilot defect: one person, a duplicate LOST id exists -> V3 ping-pongs, V4 keeps one id
    img = _img([([600, 330, 640, 400], (200, 40, 40))])
    for cls in (tracker_v3.TrackerV3, TrackerV4):
        tr, tau, ids = cls(), 0.0, []
        tr.update_t([[600, 330, 640, 400]], img, tau)
        tau += 0.05
        tr.update_t([[600, 330, 640, 400], [602, 331, 642, 401]], img, tau)
        for _ in range(12):
            tau += 0.25
            out, _ = tr.update_t([[601, 330, 641, 400]], img, tau)
            ids += [o["track_id"] for o in out]
        res[cls.__name__] = sum(a != b for a, b in zip(ids, ids[1:]))
    assert res["TrackerV4"] == 0 and res["TrackerV3"] > 0, res
    # (b) REV1-2: two different people side by side; B disappears then returns -> B keeps its own id in V4
    A, B = [600, 330, 640, 400], [630, 330, 670, 400]
    img2 = _img([(A, (200, 40, 40)), (B, (40, 40, 200))])
    tr, tau = TrackerV4(keep_s=2.0, confirm_s=0.3), 0.0
    out, _ = tr.update_t([A, B], img2, tau)
    idB = next(o["track_id"] for o in out if o["box"][0] == B[0])
    evs = []
    for _ in range(3):
        tau += 0.25
        evs += tr.update_t([A], img2, tau)[1]
    assert any(e["event"] == "lost" and e["track_id"] == idB for e in evs), evs      # loss still classified
    tau += 0.25
    out, ev = tr.update_t([A, B], img2, tau)
    assert next(o["track_id"] for o in out if o["box"][0] == B[0]) == idB, (out, ev)  # same-id re-acquisition
    return res


if __name__ == "__main__":
    print(_selfcheck(), "ok")
