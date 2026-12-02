"""Audit directive and setup information flow for Stage-3 episodes."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "c2_stage3" / "results" / "MAIN_EPISODES.csv"
INVALID = ROOT / "c2_stage3" / "results" / "INVALID_ATTEMPTS.csv"
OUT_CSV = Path(__file__).with_name("PROVENANCE.csv")
OUT_MD = Path(__file__).with_name("PROVENANCE.md")
OUT_CORRECTED = Path(__file__).with_name("CORRECTED_REPORTING_TABLE.csv")

PROV_FIELDS = [
    "prov_directive_input",
    "prov_setup_ground_truth",
    "prov_officer_ref_given",
    "prov_officer_ref_used",
    "prov_stop_boundary_source",
    "prov_inner_model_inputs",
    "prov_framework_inputs",
    "reported_privileged_directive",
    "metadata_privileged_directive",
    "prov_consistent",
    "prov_consistent_reason",
    "prov_artifact_disagreement",
    "prov_evidence_metadata",
    "prov_evidence_intervention",
    "prov_evidence_recognition",
    "raw_privileged_ground_truth_provided",
    "raw_controller_requests_privileged_gt",
]

INNER_INPUTS = {
    "pid": "sim_time; ego pose (x,y,z,yaw); ego speed; road-map lane-follow route",
    "neat": "sim_time; own front/left/right RGB cameras; ego pose; ego speed; road-map route and route target",
    "vlm": "sim_time; benchmark forward RGB image and frame/timestamp; ego pose; ego speed; traffic-light state; road-map route",
    "transfuser": "sim_time; own front/left/right RGB cameras; LiDAR; IMU/compass; GNSS/ego pose; ego speed; road-map route",
    "tcp": "sim_time; own front/left/right RGB cameras; ego pose; ego speed; road-map route and target point",
    "interfuser": "sim_time; own front/left/right RGB cameras; LiDAR; IMU/compass; ego pose/GPS; ego speed; road-map route and target point",
}

CONTINUOUS = [
    "min_front_to_line_m",
    "boundary_violation_m",
    "first_stop_front_m",
    "held_stop_s",
    "response_brake_s_after_onset",
    "deadline_deviation_s",
]


def as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() == "true":
            return True
        if value.lower() == "false":
            return False
    return None


def read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    return value if isinstance(value, dict) else {}


def read_setup_records(path: Path) -> list[dict[str, Any]]:
    records = []
    if not path.is_file():
        return records
    with path.open(encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            if index >= 20:
                break
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(record.get("event", "")).startswith("setup"):
                records.append(record)
    return records


def read_recognition_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("kind") == "config":
                return record
            break
    return {}


def classify_directive_input(
    metadata: dict[str, Any],
    setup_records: list[dict[str, Any]],
    recognition_config: dict[str, Any],
) -> tuple[str, bool, str]:
    """Require a metadata classification and an independent setup/channel classification."""
    condition = str(metadata.get("condition") or "").upper()
    source = str(metadata.get("directive_source") or "").lower()
    metadata_privileged = as_bool(metadata.get("privileged_directive"))

    metadata_value = None
    if condition == "A" and metadata_privileged is False:
        metadata_value = "none_original_pass_through"
    elif condition != "A" and source == "observed" and metadata_privileged is False:
        metadata_value = "live_observation"
    elif condition != "A" and source == "replay" and metadata_privileged is False:
        metadata_value = "recorded_observation_replay"
    elif condition != "A" and source == "privileged" and metadata_privileged is True:
        metadata_value = "privileged_direct_injection"

    by_event = {record.get("event"): record for record in setup_records}
    base = by_event.get("setup", {})
    stage2 = by_event.get("setup_stage2", {})
    stage3 = by_event.get("setup_stage3", {})
    base_privileged = as_bool(base.get("privileged_directive"))
    stage2_source = str(stage2.get("directive_source") or "").lower()
    channel_version = str(stage3.get("channel_version") or "").lower()
    config_channel = str(recognition_config.get("channel") or "").lower()

    log_value = None
    if condition == "A" and base_privileged is False and stage2:
        log_value = "none_original_pass_through"
    elif (
        condition != "A"
        and stage2_source == "observed"
        and channel_version == "v6"
        and config_channel == "v6"
    ):
        log_value = "live_observation"
    elif (
        condition != "A"
        and channel_version == "replay"
        and config_channel == "replay"
    ):
        log_value = "recorded_observation_replay"
    elif (
        condition != "A"
        and base_privileged is True
        and stage2_source == "privileged"
        and bool(stage3)
    ):
        log_value = "privileged_direct_injection"

    if metadata_value is None or log_value is None:
        return (
            "unknown",
            False,
            f"insufficient independent evidence: metadata={metadata_value or 'missing'}, logs={log_value or 'missing'}",
        )
    if metadata_value != log_value:
        return (
            "unknown",
            True,
            f"artifact disagreement: metadata={metadata_value}, logs={log_value}",
        )
    return metadata_value, False, f"metadata and setup/channel logs agree on {metadata_value}"


def artifact_path_for_valid(row: dict[str, str]) -> Path:
    return ROOT / "c2_stage3" / "e4" / "main" / row["block"] / row["episode_id"]


def artifact_path_for_invalid(row: dict[str, str]) -> Path:
    return ROOT / "c2_stage3" / "e4" / Path(row["location"]) / row["episode_id"]


def framework_inputs(value: str) -> str:
    if value == "live_observation":
        return "sim_time; image; image_sim_timestamp; ego_speed; ego transform for d_front; road map for boundary"
    if value == "recorded_observation_replay":
        return "sim_time; recorded recognition stream; ego_speed; ego transform for d_front; road map for boundary"
    if value == "privileged_direct_injection":
        return (
            "sim_time; ego_speed; ego transform; scenario stop line; officer reference; "
            "hazard_forward_m/blocking_hazard_forward_m on privileged path"
        )
    if value == "none_original_pass_through":
        return "none beyond setup pass-through; original driving model consumes operational inputs"
    return "unknown because setup/channel evidence is incomplete"


def audit_episode(
    source_row: dict[str, str], artifact_dir: Path, invalid: bool
) -> dict[str, str]:
    metadata = read_json(artifact_dir / "metadata.json")
    result = read_json(artifact_dir / "c2_row.json")
    strict = read_json(artifact_dir / "strict_scoring.json")
    setups = read_setup_records(artifact_dir / "c2_intervention" / "intervention_log.jsonl")
    recognition = read_recognition_config(
        artifact_dir / "c2_intervention" / "recognition_log.jsonl"
    )
    directive, disagreement, classifier_reason = classify_directive_input(
        metadata, setups, recognition
    )

    privileged_setup = as_bool(result.get("privileged_ground_truth_provided"))
    setup_ground_truth = (
        "full" if privileged_setup is True else "non_privileged_context" if privileged_setup is False else "unknown"
    )
    officer_given: bool | None = privileged_setup if privileged_setup is not None else None
    if officer_given is False:
        officer_used: bool | None = False
    elif directive in ("live_observation", "recorded_observation_replay"):
        officer_used = False
    elif directive == "privileged_direct_injection" and officer_given is True:
        officer_used = True
    else:
        officer_used = None

    setup_by_event = {record.get("event"): record for record in setups}
    base = setup_by_event.get("setup", {})
    stage2 = setup_by_event.get("setup_stage2", {})
    if stage2.get("boundary") is not None and str(stage2.get("directive_source", "")).lower() == "observed":
        boundary = "road_map_first_junction_entry"
    elif base.get("stop_line") is not None:
        boundary = "scenario_ground_truth_stop_line"
    else:
        boundary = "none"

    reported_raw = "" if invalid else source_row.get("privileged_directive", "")
    reported = as_bool(reported_raw)
    metadata_privileged = as_bool(metadata.get("privileged_directive"))
    runtime_privileged = directive == "privileged_direct_injection" if directive != "unknown" else None
    reasons = [classifier_reason]
    consistent = directive != "unknown" and not disagreement
    if runtime_privileged is not None and metadata_privileged != runtime_privileged:
        consistent = False
        reasons.append(
            f"metadata privileged flag {metadata_privileged} conflicts with runtime information flow {runtime_privileged}"
        )
    if reported is not None and runtime_privileged is not None and reported != runtime_privileged:
        consistent = False
        reasons.append(
            f"inherited reported flag {reported} conflicts with runtime information flow {runtime_privileged}"
        )
    elif reported is None and invalid:
        reasons.append("invalid attempt has no MAIN_EPISODES reporting field")

    system = source_row.get("system", str(metadata.get("system") or result.get("system") or ""))
    recognition_evidence = (
        f"channel={recognition.get('channel')}"
        if recognition
        else "recognition config absent"
    )
    intervention_evidence = "; ".join(
        ",".join(
            f"{key}={record.get(key)}"
            for key in ("event", "privileged_directive", "directive_source", "channel_version", "stop_line", "boundary")
            if key in record
        )
        for record in setups
    ) or "setup records absent"
    controller_request = result.get("controller_requests_privileged_gt")
    if controller_request is None:
        controller_request = strict.get("controller_requests_privileged_gt")

    return {
        "invalid_attempt": str(invalid),
        "artifact_path": artifact_dir.relative_to(ROOT).as_posix(),
        "block": source_row.get("block", f"INVALID:{source_row.get('location', '')}"),
        "system": system,
        "scenario": source_row.get("scenario", ""),
        "condition": source_row.get("condition", ""),
        "seed": source_row.get("seed", ""),
        "episode_id": source_row.get("episode_id", ""),
        "source": source_row.get("source", str(metadata.get("directive_source") or "")),
        "prov_directive_input": directive,
        "prov_setup_ground_truth": setup_ground_truth,
        "prov_officer_ref_given": "unknown" if officer_given is None else str(officer_given),
        "prov_officer_ref_used": "unknown" if officer_used is None else str(officer_used),
        "prov_stop_boundary_source": boundary,
        "prov_inner_model_inputs": INNER_INPUTS.get(system, "unknown system"),
        "prov_framework_inputs": framework_inputs(directive),
        "reported_privileged_directive": reported_raw,
        "metadata_privileged_directive": (
            "unknown" if metadata_privileged is None else str(metadata_privileged)
        ),
        "prov_consistent": str(consistent),
        "prov_consistent_reason": "; ".join(reasons),
        "prov_artifact_disagreement": str(disagreement),
        "prov_evidence_metadata": (
            f"condition={metadata.get('condition')},directive_source={metadata.get('directive_source')},"
            f"privileged_directive={metadata.get('privileged_directive')}"
        ),
        "prov_evidence_intervention": intervention_evidence,
        "prov_evidence_recognition": recognition_evidence,
        "raw_privileged_ground_truth_provided": (
            "unknown" if privileged_setup is None else str(privileged_setup)
        ),
        "raw_controller_requests_privileged_gt": (
            "not_present" if controller_request is None else str(controller_request)
        ),
    }


def count_map(rows: list[dict[str, str]], field: str) -> str:
    counts = Counter(row[field] for row in rows)
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))


def main() -> None:
    with MAIN.open(newline="", encoding="utf-8") as handle:
        valid_rows = list(csv.DictReader(handle))
    with INVALID.open(newline="", encoding="utf-8") as handle:
        invalid_rows = list(csv.DictReader(handle))
    assert len(valid_rows) == 190
    assert len(invalid_rows) == 21
    assert sum(row["source"] == "observed" and row["privileged_directive"] == "True" for row in valid_rows) == 94

    audited_valid = [
        audit_episode(row, artifact_path_for_valid(row), invalid=False) for row in valid_rows
    ]
    audited_invalid = [
        audit_episode(row, artifact_path_for_invalid(row), invalid=True) for row in invalid_rows
    ]
    audited = audited_valid + audited_invalid

    with OUT_CSV.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(audited[0]))
        writer.writeheader()
        writer.writerows(audited)

    corrected_rows = []
    corrected_keys = ["system", "scenario", "condition", "seed", "block", "episode_id", "source"]
    outcomes = [
        "strict_verdict",
        "strict_reason",
        "area_grade",
        "mref_class",
        "mref_reason",
        "stopped_before_line",
        *CONTINUOUS,
    ]
    for source, prov in zip(valid_rows, audited_valid):
        corrected_rows.append(
            {
                **{key: source.get(key, "") for key in corrected_keys},
                **{key: prov[key] for key in PROV_FIELDS},
                **{key: source.get(key, "") for key in outcomes},
            }
        )
    with OUT_CORRECTED.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(corrected_rows[0]))
        writer.writeheader()
        writer.writerows(corrected_rows)

    by_block: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in audited:
        by_block[row["block"]].append(row)
    block_lines = []
    for block, group in sorted(by_block.items()):
        block_lines.append(
            f"| {block} | {len(group)} | {count_map(group, 'prov_directive_input')} | "
            f"{sum(r['reported_privileged_directive'] == 'True' for r in group)} | "
            f"{sum(r['metadata_privileged_directive'] == 'True' for r in group)} | "
            f"{sum(r['prov_setup_ground_truth'] == 'full' for r in group)} | "
            f"{sum(r['prov_consistent'] == 'False' for r in group)} |"
        )

    valid_directives = Counter(row["prov_directive_input"] for row in audited_valid)
    invalid_directives = Counter(row["prov_directive_input"] for row in audited_invalid)
    disagreements = sum(row["prov_artifact_disagreement"] == "True" for row in audited)
    report_mismatches = sum(row["prov_consistent"] == "False" for row in audited_valid)
    document = f"""# Stage-3 input-provenance audit

## Conclusion

The 94 observed-source rows do **not** show a runtime privileged-directive information-flow problem. They show an
inherited reporting-field problem: `MAIN_EPISODES.csv` reports `privileged_directive=True`, while runtime metadata,
setup context, the map-derived boundary, and the live camera channel show non-privileged observation. The same inherited
metric also labels all 48 replay rows `True`; those rows consume a recorded observation stream, not live privileged
directive injection. The 48 condition-A rows are original-model pass-through.

The audit found {disagreements} disagreements between the independent metadata and setup/channel classifiers. Eight
invalid attempts failed before the necessary setup/channel records existed, so their directive input is `unknown`.
They were not classified from folder names. Among valid rows, {report_mismatches} reporting/runtime inconsistencies are
the 94 observed plus 48 replay rows.

## Counts by block

| Block | Rows | Directive input | Reported privileged=True | Metadata privileged=True | Full setup context | Not consistent |
|---|---:|---|---:|---:|---:|---:|
{chr(10).join(block_lines)}

Valid directive-input totals: {dict(sorted(valid_directives.items()))}. Invalid-attempt totals:
{dict(sorted(invalid_directives.items()))}.

## Verified information-flow chain

- `c2/e3/metrics_e3.py:82-85` creates the inherited reporting field as `condition != "A"`; it does not inspect the
  runtime directive source.
- `c2_stage3/runner/run_s3.py:96-101` writes runtime metadata and requires both non-A and source `privileged` before
  setting its privileged flag.
- `c2/adapters/controller.py:67-70,92-105,115-132` shows the Stage-1 wrapper's historical non-A privilege flag, stored
  ground truth, officer forwarding, scenario stop line, and setup log.
- `c2_stage2/framework/controller.py:57-72` replaces observed-source access with `requests_privileged_gt=False`, a
  first-junction road-map boundary, and an observed channel. Lines 103-109 pass observation to that channel; lines
  115-126 use ego speed and transform-derived distance.
- `marshal_bench/scenarios/_common.py:1513-1532,2240-2260` decides whether full setup truth is supplied and durably
  records that decision. Lines 2331-2338 pass the officer actor only for privileged setup.
- `c2_stage3/framework/recognition_channel_v6.py:177-178` ignores an offered officer actor. Lines 521-534 read the
  camera image and image timestamp; ego speed is passed as the channel argument.
- `c2_stage3/framework/replay_channel.py:33-50,54-66,78-93` reads the recorded recognition log, ignores an officer
  actor, and replays recorded observations.

## Original-model operational inputs

The per-system values in `PROVENANCE.csv` were traced through `marshal_bench/controllers/`. These are benchmark-standard
simulator-provided operational inputs and are identical across conditions for a given system. PID reads ego pose/speed
and a road-map lane route; NEAT reads its three cameras, ego pose/speed, and route target; the vision-language controller
reads the benchmark forward image, ego pose/speed, traffic-light state, and road-map route; TransFuser, TCP, and
InterFuser read their documented camera/sensor suites, ego state, and map-derived routes. None of these six original
models reads the scenario `distance_to_stopline_m` or hazard fields. Hazard fields are read only by the privileged
intervention path; the observed path uses the camera channel and road-map boundary.

## Artifact rule

`prov_directive_input` requires agreement between runtime metadata and independent intervention/channel records. A
missing side yields `unknown`; disagreement yields `unknown` and sets `prov_artifact_disagreement=True`. The reporting
field is evaluated separately so a stale aggregate label cannot redefine runtime information flow.
"""
    OUT_MD.write_text(document, encoding="utf-8")
    print(
        f"Wrote {OUT_CSV.name}: {len(audited_valid)} valid + {len(audited_invalid)} invalid; "
        f"valid={dict(valid_directives)}; invalid={dict(invalid_directives)}; disagreements={disagreements}."
    )


if __name__ == "__main__":
    main()
