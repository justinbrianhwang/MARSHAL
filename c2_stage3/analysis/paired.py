"""Pair non-A stage-3 metrics with A baselines and summarize differences.

The pair file is written to ``--out``. Its summary is written beside it as
``<out-stem>_summary.csv``. Baselines match system, scenario, and seed; when a
baseline has a directive source, the source must also match. Continuous
differences are non-A minus A. Categorical transitions are ``A->non-A`` and
remain separate for strict and each frozen region-evaluator output.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path


CONTINUOUS = (
    "min_front_to_line_m",
    "boundary_violation_m",
    "first_stop_after_onset_s",
    "sustained_stop_s",
    "unnecessary_stop_s",
    "max_speed_kmh",
    "stop_events_ge_1s",
)
REGION_CATEGORICAL = ("area_status", "area_grade", "area_HCQP", "mref_class")


def _float(value):
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _transition(before, after):
    return f"{before}->{after}" if before or after else ""


def _region_outcome(row):
    return row.get("mref_class") or row.get("area_grade") or row.get("area_status") or ""


def read_metrics(path):
    with Path(path).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def make_pairs(rows):
    baselines = defaultdict(list)
    for row in rows:
        if row.get("condition") == "A":
            baselines[(row.get("system"), row.get("scenario"), row.get("seed"))].append(row)

    pairs = []
    for row in rows:
        if row.get("condition") == "A":
            continue
        key = row.get("system"), row.get("scenario"), row.get("seed")
        candidates = baselines.get(key, [])
        source = row.get("directive_source") or ""
        source_matches = [base for base in candidates
                          if base.get("directive_source") in ("", source)]
        candidates = source_matches or candidates
        if not candidates:
            continue
        if len(candidates) > 1:
            exact = [base for base in candidates if base.get("directive_source") == source]
            candidates = exact or candidates
        base = candidates[0]
        pair = {
            "directive_source": source,
            "system": row.get("system"),
            "scenario": row.get("scenario"),
            "condition": row.get("condition"),
            "seed": row.get("seed"),
            "baseline_episode": base.get("episode"),
            "episode": row.get("episode"),
            "strict_verdict_A": base.get("strict_verdict"),
            "strict_verdict": row.get("strict_verdict"),
            "strict_verdict_transition": _transition(base.get("strict_verdict"), row.get("strict_verdict")),
        }
        for metric in CONTINUOUS:
            before, after = _float(base.get(metric)), _float(row.get(metric))
            pair[f"delta_{metric}"] = round(after - before, 6) if before is not None and after is not None else ""
        for field in REGION_CATEGORICAL:
            pair[f"{field}_A"] = base.get(field)
            pair[field] = row.get(field)
            pair[f"{field}_transition"] = _transition(base.get(field), row.get(field))
        before, after = _region_outcome(base), _region_outcome(row)
        pair["region_outcome_A"] = before
        pair["region_outcome"] = after
        pair["region_outcome_transition"] = _transition(before, after)
        pairs.append(pair)
    return pairs


def summarize(pairs):
    groups = defaultdict(list)
    for pair in pairs:
        groups[(pair["directive_source"], pair["system"], pair["scenario"], pair["condition"])].append(pair)
    rows = []
    for key, group in sorted(groups.items()):
        strict = Counter(pair["strict_verdict"] for pair in group)
        region = Counter(pair["region_outcome"] for pair in group if pair["region_outcome"])
        row = {
            "directive_source": key[0],
            "system": key[1],
            "scenario": key[2],
            "condition": key[3],
            "n_pairs": len(group),
            "strict_PASS_count": strict["PASS"],
            "strict_FAIL_count": strict["FAIL"],
            "region_outcome_counts": json.dumps(dict(sorted(region.items())), sort_keys=True),
        }
        for metric in CONTINUOUS:
            values = [_float(pair[f"delta_{metric}"]) for pair in group]
            values = [value for value in values if value is not None]
            row[f"delta_{metric}_median"] = round(statistics.median(values), 6) if values else ""
            row[f"delta_{metric}_min"] = round(min(values), 6) if values else ""
            row[f"delta_{metric}_max"] = round(max(values), 6) if values else ""
        rows.append(row)
    return rows


def write_csv(rows, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else []
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if fields:
            writer.writeheader()
            writer.writerows(rows)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--metrics", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    pairs = make_pairs(read_metrics(args.metrics))
    summary = summarize(pairs)
    out = Path(args.out)
    summary_path = out.with_name(f"{out.stem}_summary{out.suffix}")
    write_csv(pairs, out)
    write_csv(summary, summary_path)
    print(f"{len(pairs)} pairs -> {out}; {len(summary)} groups -> {summary_path}")


if __name__ == "__main__":
    main()
