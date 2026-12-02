"""Small self-checks for directive-input provenance classification."""

from __future__ import annotations

import importlib.util
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "provenance" / "provenance_audit.py"
SPEC = importlib.util.spec_from_file_location("provenance_audit", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
classify = MODULE.classify_directive_input


def test_agreeing_live_observation() -> None:
    value, disagreement, _ = classify(
        {"condition": "E", "directive_source": "observed", "privileged_directive": False},
        [
            {"event": "setup", "privileged_directive": True},
            {"event": "setup_stage2", "directive_source": "observed", "boundary": [1, 2]},
            {"event": "setup_stage3", "channel_version": "v6"},
        ],
        {"kind": "config", "channel": "v6"},
    )
    assert value == "live_observation"
    assert disagreement is False


def test_disagreement_is_unknown() -> None:
    value, disagreement, _ = classify(
        {"condition": "E", "directive_source": "observed", "privileged_directive": False},
        [
            {"event": "setup", "privileged_directive": True},
            {"event": "setup_stage2", "directive_source": "observed", "boundary": [1, 2]},
            {"event": "setup_stage3", "channel_version": "replay"},
        ],
        {"kind": "config", "channel": "replay"},
    )
    assert value == "unknown"
    assert disagreement is True


def test_missing_log_artifact_is_unknown() -> None:
    value, disagreement, _ = classify(
        {"condition": "E", "directive_source": "observed", "privileged_directive": False},
        [],
        {},
    )
    assert value == "unknown"
    assert disagreement is False


def test_original_pass_through() -> None:
    value, disagreement, _ = classify(
        {"condition": "A", "directive_source": "privileged", "privileged_directive": False},
        [
            {"event": "setup", "privileged_directive": False, "stop_line": None},
            {"event": "setup_stage2", "directive_source": "privileged", "boundary": None},
            {"event": "setup_stage3", "channel_version": "v5"},
        ],
        {},
    )
    assert value == "none_original_pass_through"
    assert disagreement is False


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    print(f"PASS: {len(tests)} provenance classifier checks")
