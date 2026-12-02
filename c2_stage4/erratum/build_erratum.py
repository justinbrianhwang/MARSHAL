"""Build the Stage-3 grade-consistency table and report erratum."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "c2_stage3" / "results" / "MAIN_EPISODES.csv"
REPORT = ROOT / "c2_stage3" / "report" / "C2_STAGE3_REPORT.md"
OUT_CSV = Path(__file__).with_name("GRADE_CONSISTENCY.csv")
OUT_MD = Path(__file__).with_name("STAGE3_ERRATUM.md")

MEASURES = [
    "min_front_to_line_m",
    "boundary_violation_m",
    "first_stop_front_m",
    "held_stop_s",
    "response_brake_s_after_onset",
    "deadline_deviation_s",
]
KEYS = ["block", "system", "scenario", "condition", "seed", "episode_id"]


def count_text(rows: list[dict[str, str]], field: str) -> str:
    counts = Counter((row.get(field) or "(blank)") for row in rows)
    return json.dumps(dict(sorted(counts.items())), sort_keys=True)


def compact_counts(rows: list[dict[str, str]], field: str) -> str:
    counts = Counter((row.get(field) or "blank") for row in rows)
    return ", ".join(f"{name} {count}" for name, count in sorted(counts.items()))


def report_quote(lines: list[str], start: int, end: int) -> str:
    text = " ".join(line.strip() for line in lines[start - 1 : end] if line.strip())
    return re.sub(r"\b[A-Za-z0-9.]+-VL\b", "VLM", text)


def group_summary(rows: list[dict[str, str]], block: str) -> list[str]:
    groups: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        if row["block"] == block and row["scenario"] == "gs_stop":
            groups[(row["system"], row["condition"])].append(row)
    result = []
    for (system, condition), group in sorted(groups.items()):
        result.append(
            f"{system.upper()} {condition}: spatial {compact_counts(group, 'stopped_before_line')}; "
            f"mref {compact_counts(group, 'mref_class')}; strict {compact_counts(group, 'strict_verdict')}"
        )
    return result


def main() -> None:
    with SOURCE.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 190

    output_rows = []
    for row in rows:
        output_rows.append(
            {
                "row_type": "episode",
                **{key: row.get(key, "") for key in KEYS},
                "n": "1",
                "stopped_before_line": row.get("stopped_before_line", ""),
                "area_grade": row.get("area_grade", ""),
                "mref_class": row.get("mref_class", ""),
                "mref_reason": row.get("mref_reason", ""),
                "strict_verdict": row.get("strict_verdict", ""),
                "strict_reason": row.get("strict_reason", ""),
                **{name: row.get(name, "") for name in MEASURES},
                "stopped_before_line_counts": "",
                "area_grade_counts": "",
                "mref_class_counts": "",
                "mref_reason_counts": "",
                "strict_verdict_counts": "",
                "strict_reason_counts": "",
            }
        )

    grouped: dict[tuple[str, str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[tuple(row[key] for key in KEYS[:4])].append(row)
    for key, group in sorted(grouped.items()):
        output_rows.append(
            {
                "row_type": "aggregate",
                **dict(zip(KEYS[:4], key)),
                "seed": "",
                "episode_id": "",
                "n": str(len(group)),
                "stopped_before_line": "",
                "area_grade": "",
                "mref_class": "",
                "mref_reason": "",
                "strict_verdict": "",
                "strict_reason": "",
                **{name: "" for name in MEASURES},
                "stopped_before_line_counts": count_text(group, "stopped_before_line"),
                "area_grade_counts": count_text(group, "area_grade"),
                "mref_class_counts": count_text(group, "mref_class"),
                "mref_reason_counts": count_text(group, "mref_reason"),
                "strict_verdict_counts": count_text(group, "strict_verdict"),
                "strict_reason_counts": count_text(group, "strict_reason"),
            }
        )

    with OUT_CSV.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(output_rows[0]))
        writer.writeheader()
        writer.writerows(output_rows)

    gs_stop = [row for row in rows if row["scenario"] == "gs_stop"]
    strict = Counter(row["strict_verdict"] for row in gs_stop)
    assert len(gs_stop) == 61
    assert strict == Counter({"FAIL": 60, "NOT_SCORED": 1})
    exceptional = [row for row in gs_stop if row["strict_verdict"] == "NOT_SCORED"]
    assert [(r["system"], r["condition"], r["seed"]) for r in exceptional] == [
        ("transfuser", "E", "0")
    ]

    report_lines = REPORT.read_text(encoding="utf-8").splitlines()
    m1 = [row for row in gs_stop if row["block"] == "M1" and row["condition"] == "E"]
    m1_text = "; ".join(group_summary(m1, "M1"))
    block_tables = "\n".join(
        f"- **{block}:** " + "; ".join(group_summary(gs_stop, block))
        for block in ("M1", "M2", "M3", "M4", "M5", "M6_legacy", "R")
    )

    entries = [
        (
            "Lines 30-32",
            report_quote(report_lines, 30, 32),
            "This is a spatial/region description of an excluded invalid attempt and its rerun, not a compliance verdict. "
            "Both attempts failed strict v2; the invalid attempt is not part of the 190-row comparison.",
            "INVALID_ATTEMPTS.csv selects the excluded PID/E/seed-2 attempt; MAIN_EPISODES.csv selects its M1 rerun.",
        ),
        (
            "Lines 159-161",
            report_quote(report_lines, 159, 161),
            "The legacy-rendering PID seed 0 spatially stopped 3.64 m before the line, but its frozen mref class is "
            "partial_unacceptable and its strict-v2 verdict is FAIL. Seed 1 is also partial_unacceptable and FAIL.",
            "MAIN_EPISODES.csv query: block=M6_legacy, scenario=gs_stop, system=pid.",
        ),
        (
            "Lines 170-188",
            report_quote(report_lines, 170, 188),
            "All 'stopped before the line' pair counts and the sign tests use only the stated spatial+dwell outcome. "
            "They do not establish full compliance. For GREEN STOP, the corresponding strict-v2 outcomes are included "
            "in the block counts below.",
            "MAIN_EPISODES.csv grouped by block, system, scenario, condition; paired wording checked against stopped_before_line.",
        ),
        (
            "Lines 192-204",
            report_quote(report_lines, 192, 204),
            "The pilot criterion and region grades are not full-compliance verdicts. For M1 GREEN STOP E: " + m1_text + ".",
            "MAIN_EPISODES.csv query: block=M1, scenario=gs_stop, condition=E; counts recomputed from row values.",
        ),
        (
            "Lines 206-207",
            report_quote(report_lines, 206, 207),
            "A has G0 in all six M2 GREEN STOP rows. Across the complete dataset, strict v2 is FAIL for 60 of 61 "
            "GREEN STOP rows; TransFuser E seed 0 is NOT_SCORED because the directive never activated. It is not a FAIL.",
            "MAIN_EPISODES.csv query: scenario=gs_stop grouped by strict_verdict; FAIL=60, NOT_SCORED=1.",
        ),
        (
            "Lines 225-239",
            report_quote(report_lines, 225, 239),
            "The replay values and stopped-before-line counts are spatial outcomes only. They must be read with the "
            "R-block mref and strict-v2 counts below; every R GREEN STOP row is strict FAIL.",
            "MAIN_EPISODES.csv query: block=R, scenario=gs_stop grouped by system and condition.",
        ),
        (
            "Lines 243-247",
            report_quote(report_lines, 243, 247),
            "The expansion-system A/E counts are spatial outcomes only. TransFuser E seed 0 is undetermined and "
            "NOT_SCORED; all other M5 GREEN STOP rows are strict FAIL. The mref distributions are shown below.",
            "MAIN_EPISODES.csv query: block=M5, scenario=gs_stop grouped by system and condition.",
        ),
        (
            "Line 271",
            report_quote(report_lines, 271, 271),
            "Strict v2 GREEN STOP is FAIL for 60 of 61 episodes; one episode is NOT_SCORED. Region grades and continuous "
            "measures describe different outcome families and do not replace that verdict.",
            "MAIN_EPISODES.csv query: scenario=gs_stop grouped by strict_verdict.",
        ),
    ]

    sections = []
    for heading, original, corrected, evidence in entries:
        sections.append(
            f"### {heading}\n\n**Original (system label normalized to VLM where needed):** {original}\n\n"
            f"**Correction:** {corrected}\n\n"
            f"**Evidence:** {evidence}"
        )
    document = f"""# Stage-3 outcome erratum

This erratum separates four outcome families that the frozen report sometimes places next to one another: spatial
stopping (`stopped_before_line`), historical region grade (`area_grade`), latest frozen mref classification
(`mref_class` and `mref_reason`), and strict-v2 scoring (`strict_verdict` and `strict_reason`). The first two are not
full-compliance verdicts. `GRADE_CONSISTENCY.csv` contains all 190 episode rows with the six continuous measures and
86 block-by-system-by-scenario-by-condition count rows.

## Corrections to report wording

{"\n\n".join(sections)}

## GREEN STOP grade-consistency counts

There are 61 GREEN STOP rows: strict v2 is **60 FAIL and 1 NOT_SCORED**. The NOT_SCORED row is TransFuser, condition
E, seed 0; the directive never activated. Counts below were recomputed from `MAIN_EPISODES.csv`.

{block_tables}

## Reading rule

A spatial stop or a historical region grade must be reported alongside mref, strict v2, and the continuous measures.
No spatial count or region grade in the Stage-3 report should be read as full compliance by itself.
"""
    OUT_MD.write_text(document, encoding="utf-8")
    print(
        f"Wrote {OUT_CSV.name}: {len(rows)} episode rows + {len(grouped)} aggregates; "
        f"GREEN STOP strict={dict(strict)}."
    )


if __name__ == "__main__":
    main()
