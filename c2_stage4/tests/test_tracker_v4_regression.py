# Regression: the frozen Stage-3 TrackerV3 tests (c2_stage3/framework/test_tracker_v3.py) run against TrackerV4.
"""Tracker v3 tests (REV15-1, REV15-7): synthetic frames with uniform-colour person boxes.

    PYTHONDONTWRITEBYTECODE=1 <python> c2_stage3/framework/test_tracker_v3.py
"""
import sys
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "c2_stage3" / "framework"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import tracker_v3, tracker_v4  # noqa: E402


def frame(boxes, colour=(200, 30, 30)):
    im = Image.new("RGB", (1280, 720), (90, 90, 90))
    d = ImageDraw.Draw(im)
    for b in boxes:
        d.rectangle(b, fill=colour)
    return im


def run(tr, seq, t0=0.0, dt=0.1):
    ev_all, out_all = [], []
    for k, boxes in enumerate(seq):
        out, ev = tr.update_t(boxes, frame(boxes), t0 + k * dt)
        ev_all += ev
        out_all.append(out)
    return out_all, ev_all


class TrackerV3(unittest.TestCase):
    def test_edge_touch_without_outward_motion_is_occluded(self):
        tr = tracker_v4.TrackerV4()
        still = [[(1200, 300, 1275, 500)]] * 6           # officer clipped at the right edge, ego stopped
        _, ev = run(tr, still + [[]] * 10)
        kinds = [e["kind"] for e in ev if e.get("event") == "lost"]
        self.assertEqual(kinds, ["OCCLUDED"])

    def test_outward_growing_pass_is_exit(self):
        tr = tracker_v4.TrackerV4()
        seq = [[(1000 + 30 * k, 300 - 5 * k, 1080 + 40 * k, 500 + 10 * k)] for k in range(6)]
        _, ev = run(tr, seq + [[]] * 10)
        kinds = [e["kind"] for e in ev if e.get("event") == "lost"]
        self.assertEqual(kinds, ["EXIT"])

    def test_mid_image_loss_is_occluded(self):
        tr = tracker_v4.TrackerV4()
        seq = [[(600, 300, 650, 450)]] * 6
        _, ev = run(tr, seq + [[]] * 10)
        self.assertEqual([e["kind"] for e in ev if e.get("event") == "lost"], ["OCCLUDED"])

    def test_reacquire_keeps_id_and_no_same_frame_alias(self):
        tr = tracker_v4.TrackerV4()
        seq = [[(600, 300, 650, 450)]] * 4 + [[]] * 3 + [[(602, 300, 652, 450), (1000, 300, 1050, 450)]]
        out, ev = run(tr, seq)
        last_ids = {o["track_id"] for o in out[-1]}
        self.assertIn(1, last_ids)                      # same id re-acquired
        aliases = [e for e in ev if e.get("event") == "alias" and e.get("old") == 1]
        self.assertEqual(aliases, [])                   # the distant look-alike is not linked to track 1
        self.assertEqual(tr.tracks[1].state, "ACTIVE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
