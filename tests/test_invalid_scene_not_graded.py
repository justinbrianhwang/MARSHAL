"""area-0.7.3: an episode is graded only with a valid scene-setup record and its own scene trace."""
import glob
import importlib.util
import json
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = glob.glob(os.path.join(HERE, "..", "tmp", "_final_val", "phaseA*", "oracle", "s0", "reference_oracle_green_stop"))
pytest.importorskip("carla")
pytest.importorskip("shapely")
pytestmark = pytest.mark.skipif(not SRC, reason="needs a recorded green_stop oracle episode")


def _ae(tmp):
    os.environ.setdefault("MARSHAL_ROOT", os.path.abspath(os.path.join(HERE, "..", "..")))   # OpenDRIVE location
    spec = importlib.util.spec_from_file_location("area_eval", os.path.join(HERE, "..", "scripts", "area_eval_v073.py"))
    ae = sys.modules["area_eval"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ae)
    ae.HERE = str(tmp)
    return ae


def _status(ae, d, tmp):
    _eid, _spec, _p, _sig, res, _sc, _tel = ae.run_episode("green_stop", "protocol_v2", "oracle", "s0", str(d), str(tmp / "areas"))
    return {k: v.get("status") for k, v in res.items()}


@pytest.fixture
def episode(tmp_path):
    d = tmp_path / "ep"
    shutil.copytree(SRC[0], d, ignore=shutil.ignore_patterns("frames*"))
    return d


def _edit_result(d, fn):
    p = d / "result.json"
    j = json.loads(p.read_text(encoding="utf-8"))
    fn(j["result"])
    p.write_text(json.dumps(j), encoding="utf-8")


def test_valid_scene_is_graded(episode, tmp_path):
    assert "scene" not in _status(_ae(tmp_path), episode, tmp_path)


def test_invalid_scene_is_not_graded(episode, tmp_path):
    _edit_result(episode, lambda r: r["scene_setup"].update(valid=False, errors=["incomplete pileup"]))
    assert _status(_ae(tmp_path), episode, tmp_path) == {"scene": "INVALID_SCENE"}


def test_missing_setup_record_is_not_graded(episode, tmp_path):
    _edit_result(episode, lambda r: r.pop("scene_setup", None))
    ev = episode / "events.json"
    evs = json.loads(ev.read_text(encoding="utf-8"))
    ev.write_text(json.dumps([e for e in evs if e.get("name") != "scene_setup"]), encoding="utf-8")
    assert _status(_ae(tmp_path), episode, tmp_path) == {"scene": "INVALID_SCENE"}


def test_missing_scene_trace_is_not_graded(episode, tmp_path):
    os.remove(episode / "scene_trace.jsonl")
    assert _status(_ae(tmp_path), episode, tmp_path) == {"scene": "INVALID_SCENE"}


@pytest.mark.parametrize("value", [None, "true", 1, "missing"])
def test_non_literal_valid_flag_is_not_graded(episode, tmp_path, value):
    _edit_result(episode, lambda r: r["scene_setup"].pop("valid") if value == "missing" else r["scene_setup"].update(valid=value))
    assert _status(_ae(tmp_path), episode, tmp_path) == {"scene": "INVALID_SCENE"}


def test_late_setup_failure_overrides_early_valid_event(episode, tmp_path):
    (episode / "result.json").unlink()                       # only the event log is left
    ev = episode / "events.json"
    evs = json.loads(ev.read_text(encoding="utf-8"))
    evs.append({"name": "scene_setup_final", "payload": {"valid": False, "errors": ["render failed"]}})
    ev.write_text(json.dumps(evs), encoding="utf-8")
    assert _status(_ae(tmp_path), episode, tmp_path) == {"scene": "INVALID_SCENE"}


def test_setup_errors_in_result_make_scene_invalid(episode, tmp_path):
    _edit_result(episode, lambda r: r.update(setup_errors=["setup_after_autopilot failed"]))
    assert _status(_ae(tmp_path), episode, tmp_path) == {"scene": "INVALID_SCENE"}


def test_event_log_record_alone_is_graded(episode, tmp_path):
    (episode / "result.json").unlink()                       # runners that write no result.json (VLM episodes)
    assert "scene" not in _status(_ae(tmp_path), episode, tmp_path)
