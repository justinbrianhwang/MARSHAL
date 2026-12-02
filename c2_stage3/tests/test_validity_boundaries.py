"""REV18-5: missing / null / NaN time-base and call fields make a live observed episode invalid (not "zero")."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
import build_results as br  # noqa: E402

OK = dict(kind="summary", camera_offset_increase_after_5s_s=0.0, max_frame_age_s=0.2,
          role_failure_fraction=0.0, last_fresh_frame_tau_s=29.9)


def ep(summary, calls=1):
    d = Path(tempfile.mkdtemp())
    (d / "c2_intervention").mkdir()
    json.dump(dict(condition="E"), open(d / "c2_row.json", "w"))
    json.dump(dict(directive_source="observed", runtime_manifest_sha256=br.MANIFEST_SHA), open(d / "metadata.json", "w"))
    json.dump(dict(telemetry=[dict(sim_time=0.0), dict(sim_time=30.0)]), open(d / "strict_telemetry.json", "w"))
    rows = [dict(kind="config", channel="v6"), summary] + [dict(kind="call")] * calls
    (d / "c2_intervention" / "recognition_log.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    return d


br.validity(ep(OK))                                   # initialises MANIFEST_SHA
assert br.validity(ep(OK)) == (True, ""), br.validity(ep(OK))
for k, reason in (("camera_offset_increase_after_5s_s", "missing_camera_offset"),
                  ("max_frame_age_s", "missing_frame_age"),
                  ("role_failure_fraction", "missing_call_failure_fraction"),
                  ("last_fresh_frame_tau_s", "stale_camera_at_end")):
    for bad in (None, float("nan"), "absent"):
        s = dict(OK)
        if bad == "absent":
            s.pop(k)
        else:
            s[k] = bad
        v, r = br.validity(ep(s))
        assert not v and reason in r, (k, bad, r)
s = dict(OK, role_failure_fraction=None)
assert br.validity(ep(s, calls=0))[0]                 # no hosted calls: failure fraction not required
print("validity boundaries: PASS")
