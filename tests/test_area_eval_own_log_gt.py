"""Hosted-model episodes (no result.json) take ground truth only from their own logs; missing data is not silent."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
AE = pytest.importorskip("area_eval_v073")


def _ep(tmp_path, director=True, resolved=True):
    d = tmp_path / "ep"
    d.mkdir()
    dirs = [dict(role="officer", x=1.0, y=2.0, yaw=90.0)] if director else [dict(role="officer", null_officer=True)]
    (d / "scene_trace.jsonl").write_text(json.dumps(dict(sim_time=0.05, actors=[], directors=dirs)) + "\n", encoding="utf-8")
    E = dict(stop_line_resolved=dict(x=5.0, y=6.0, resolved=resolved), officer_spawned=dict(authority_type="police", onset_time=1.0, duration=12.0))
    return str(d), E


def test_fields_come_from_the_episode(tmp_path):
    d, E = _ep(tmp_path)
    g, src = AE._reference_gt("green_stop", [], E, d)
    assert g["officer_transform"] == dict(x=1.0, y=2.0, yaw=90.0) and g["stop_line"] == dict(x=5.0, y=6.0)
    assert (g["G_gesture_onset_sec"], g["G_gesture_duration_sec"]) == (1.0, 12.0) and "this episode" in src


@pytest.mark.parametrize("kw", [dict(director=False), dict(resolved=False)])
def test_missing_data_is_an_invalid_scene(tmp_path, kw):
    d, E = _ep(tmp_path, **kw)
    with pytest.raises(AE.SceneUnknown):
        AE._reference_gt("green_stop", [], E, d)
