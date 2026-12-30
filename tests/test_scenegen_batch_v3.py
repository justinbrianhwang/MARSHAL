"""Lock / resume logic of the locked batch runner (no CARLA)."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import scenegen_batch_v3 as B  # noqa: E402


def _manifest(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_lock_verify_detects_manifest_and_scene_changes_and_resume_state(tmp_path, monkeypatch):
    man_dir = ROOT / "tmp" / "_pytest_batch_v3"
    man_dir.mkdir(parents=True, exist_ok=True)
    man = man_dir / "manifest.jsonl"
    rows = [dict(scenario_id="a", config_hash="h1", status="VALID"), dict(scenario_id="b", config_hash="h2", status="VALID"),
            dict(scenario_id="c", config_hash="h3", status="INVALID_GEOMETRY")]
    _manifest(man, rows)
    out = tmp_path / "run"
    B.cmd_lock(SimpleNamespace(manifest=str(man.relative_to(ROOT)), ids="a,b", out_root=str(out),
                               controller=["oracle", "oracle_exp"]))
    lock = json.loads((out / "run_lock.json").read_text(encoding="utf-8"))
    assert [s["config_hash"] for s in lock["scenes"]] == ["h1", "h2"]
    assert B.verify(lock, B.load_manifest(str(man))) == []

    # a regenerated manifest (another config for the same id) is refused
    rows[1]["config_hash"] = "h2-new"
    _manifest(man, rows)
    errs = B.verify(lock, B.load_manifest(str(man)))
    assert "manifest sha256 differs from the lock" in errs
    assert "scene differs from the lock: b" in errs

    # resume state: only an episode of this lock and this configuration counts as done
    ep = out / "oracle" / "gen_a"
    ep.mkdir(parents=True)
    assert not B.episode_done(ep, "h1", lock["lock_id"])
    rj = ep / "result.json"
    rj.write_text(json.dumps(dict(scene=dict(config_hash="h1"), row={}, run_provenance=dict(lock_id="other"))))
    assert not B.episode_done(ep, "h1", lock["lock_id"])
    rj.write_text(json.dumps(dict(scene=dict(config_hash="h1"), row={}, run_provenance=dict(lock_id=lock["lock_id"]))))
    assert B.episode_done(ep, "h1", lock["lock_id"])
    # a simulator exception is retried once, then accepted
    rj.write_text(json.dumps(dict(scene=dict(config_hash="h1"), row=dict(exception="RuntimeError()"),
                                  run_provenance=dict(lock_id=lock["lock_id"]))))
    assert not B.episode_done(ep, "h1", lock["lock_id"])
    rj.write_text(json.dumps(dict(scene=dict(config_hash="h1"), row=dict(exception="RuntimeError()"),
                                  run_provenance=dict(lock_id=lock["lock_id"], retry_of="_incomplete/x"))))
    assert B.episode_done(ep, "h1", lock["lock_id"])
    man.unlink()
    man_dir.rmdir()


def test_lock_refuses_non_valid_or_unknown_ids(tmp_path):
    man_dir = ROOT / "tmp" / "_pytest_batch_v3b"
    man_dir.mkdir(parents=True, exist_ok=True)
    man = man_dir / "manifest.jsonl"
    _manifest(man, [dict(scenario_id="c", config_hash="h3", status="INVALID_GEOMETRY")])
    try:
        for ids in ("c", "zz"):
            try:
                B.cmd_lock(SimpleNamespace(manifest=str(man.relative_to(ROOT)), ids=ids, out_root=str(tmp_path / ids),
                                           controller=["oracle"]))
            except SystemExit as e:
                assert "not usable" in str(e)
            else:
                raise AssertionError("lock accepted an unusable id")
    finally:
        man.unlink()
        man_dir.rmdir()
