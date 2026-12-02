"""Self-checks for runtime-equivalent recognition evaluation."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from c2_stage4.recog.gesture_net import TRANSITION_EXCLUSION_S, is_transition
from c2_stage4.recog.runtime_view import merge_runtime_boxes, select_projected_box


def test_merge_uses_runtime_threshold_and_order():
    full = [(0.9, [0.0, 0.0, 10.0, 10.0])]
    ms = [
        (0.8, [3.0, 0.0, 13.0, 10.0]),   # IoU > 0.5: duplicate
        (0.7, [20.0, 0.0, 30.0, 10.0]),  # distinct: appended
        (0.6, [21.0, 0.0, 31.0, 10.0]),  # duplicate of the appended MS box
    ]
    assert merge_runtime_boxes(full, ms) == [
        (0.9, [0.0, 0.0, 10.0, 10.0], "full"),
        (0.7, [20.0, 0.0, 30.0, 10.0], "ms"),
    ]


def test_selection_uses_best_iou_then_runtime_order():
    merged = merge_runtime_boxes(
        [(0.9, [0.0, 0.0, 10.0, 10.0])],
        [(0.8, [10.0, 0.0, 20.0, 10.0])],
    )
    assert select_projected_box([8.0, 0.0, 20.0, 10.0], merged)[2] == "ms"
    assert select_projected_box([0.0, 0.0, 20.0, 10.0], merged)[2] == "full"
    assert select_projected_box([40.0, 0.0, 50.0, 10.0], merged) is None


def test_transition_exclusion_boundary():
    assert TRANSITION_EXCLUSION_S == 0.83
    assert is_transition(0.83)
    assert not is_transition(0.830001)


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    print(f"PASS: {len(tests)} runtime-view checks")
