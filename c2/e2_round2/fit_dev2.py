"""Build the joined DEV-2 observation model and its H1 comparison."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUT = HERE.parent / "e1_dev2" / "recognition"
OBSERVATIONS = INPUT / "DEV-2_observations.csv"
RAW = {model: INPUT / f"DEV-2_S8M_{model}.jsonl" for model in ("qwen25", "qwen3")}
H1_TABLE = Path(
    r"F:\coding\Autonomous Vehicle\MARSHAL\MARSHAL_area_all\reports"
    r"\c2_e1_recognition_20261127\results\H1_observation_table.csv"
)
RESULTS = HERE / "results_dev2"
TABLE = RESULTS / "DEV2_observation_table.csv"
COMPARISON = RESULTS / "observation_shift.csv"
TABLE_VERSION = "E1-DEV2-v1"
AUTHORITY_ROLES = {"traffic_police_officer", "flagger"}


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def raw_index():
    indexed = {}
    for model, path in RAW.items():
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                indexed[(model, row["frame_path"], str(row["box_index"]))] = row
    return indexed


def to_e2_class(row):
    if row.get("status") != "ok":
        return "UNOBSERVED"
    directive = row["p_directive"]
    if directive in ("STOP", "PROCEED", "SLOW"):
        return directive
    if directive == "NONE":
        if row.get("p_role") in AUTHORITY_ROLES:
            return "OTHER_TARGET" if row.get("p_target") == "no" else "NONE_SEEN"
        return "NO_AUTHORITY"
    return "UNOBSERVED"


def height_band(height):
    if height in (None, ""):
        return "none"
    height = float(height)
    if height < 50:
        return "<50"
    if height < 100:
        return "50-100"
    if height < 200:
        return "100-200"
    return ">=200"


def build_table():
    joined = raw_index()
    grouped = defaultdict(list)
    for observation in read_csv(OBSERVATIONS):
        if observation["arm"] != "S8M":
            continue
        key = (observation["model"], observation["frame_path"], observation["box_index"])
        raw = joined.get(key)
        if raw is None:
            raise RuntimeError(f"missing raw recognition row for {key}")
        row = dict(observation)
        row.update(p_role=raw.get("p_role", ""), p_target=raw.get("p_target", ""),
                   p_directive=raw.get("p_directive", "FAIL"),
                   status=raw.get("status", "error"))
        matched = row["t_matched"] in {"primary", "secondary"}
        row["truth"] = row["t_directive"] if matched else "FALSE_AUTHORITY"
        height = row["t_height"] if matched else (
            float(raw["det_box"][3]) - float(raw["det_box"][1]) if raw.get("det_box") else None)
        row["height_band"] = height_band(height)
        row["e2_class"] = to_e2_class(row)
        row["online_query_failed"] = row["status"] != "ok"
        latency = float(raw.get("latency_s") or 0.0) + float(raw.get("det_latency_s") or 0.0)
        row["decision_latency_online_s"] = round(latency, 6)
        grouped[(row["model"], row["episode"])].append(row)

    output = []
    for rows in grouped.values():
        rows.sort(key=lambda row: (float(row["sim_time"]), int(row["box_index"])))
        previous = "start"
        for row in rows:
            expected = row["truth"] if row["truth"] in {"STOP", "PROCEED", "NONE"} else "NONE"
            error = row["p_directive"] != expected
            output.append({
                "table_version": TABLE_VERSION,
                "arm": "S8M",
                "model": row["model"],
                "episode_id": row["episode"],
                "frame_key": f'{row["frame_path"]}#{row["box_index"]}',
                "truth": row["truth"],
                "height_band": row["height_band"],
                "predicted": row["p_directive"],
                "e2_class": row["e2_class"],
                "previous_state": previous,
                "error": error,
                "online_query_failed": row["online_query_failed"],
                "decision_latency_online_s": row["decision_latency_online_s"],
            })
            previous = "error" if error else "correct"
    output.sort(key=lambda row: (row["model"], row["episode_id"], row["frame_key"]))
    RESULTS.mkdir(exist_ok=True)
    write_csv(TABLE, output)
    comparison = compare_h1(output)
    write_csv(COMPARISON, comparison)
    return output, comparison


def rates(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["model"], row["truth"], row["height_band"])].append(row)
    result = {}
    for key, values in grouped.items():
        total = len(values)
        result[key] = {
            "n": total,
            "stop_recall": sum(row["e2_class"] == "STOP" for row in values) / total,
            "proceed_recall": sum(row["e2_class"] == "PROCEED" for row in values) / total,
            "none_seen_availability": sum(row["e2_class"] == "NONE_SEEN" for row in values) / total,
        }
    return result


def compare_h1(dev_rows):
    h1_rows = [row for row in read_csv(H1_TABLE)
               if row["table_version"] == "E1-H1-v1" and row["arm"] == "S8"]
    dev_rates, h1_rates = rates(dev_rows), rates(h1_rows)
    rows = []
    keys = sorted(set(dev_rates) | set(h1_rates))
    for model, truth, band in keys:
        dev = dev_rates.get((model, truth, band))
        h1 = h1_rates.get((model, truth, band))
        rows.append({
            "model": model, "truth": truth, "height_band": band,
            "dev2_n": dev["n"] if dev else 0, "h1_n": h1["n"] if h1 else 0,
            "dev2_stop_recall": round(dev["stop_recall"], 6) if dev else "NOT_AVAILABLE",
            "h1_stop_recall": round(h1["stop_recall"], 6) if h1 else "NOT_AVAILABLE",
            "stop_recall_change": (round(dev["stop_recall"] - h1["stop_recall"], 6)
                                   if dev and h1 else "NOT_COMPARABLE"),
            "dev2_proceed_recall": round(dev["proceed_recall"], 6) if dev else "NOT_AVAILABLE",
            "h1_proceed_recall": round(h1["proceed_recall"], 6) if h1 else "NOT_AVAILABLE",
            "proceed_recall_change": (round(dev["proceed_recall"] - h1["proceed_recall"], 6)
                                      if dev and h1 else "NOT_COMPARABLE"),
            "dev2_none_seen_availability": (round(dev["none_seen_availability"], 6)
                                             if dev else "NOT_AVAILABLE"),
            "h1_none_seen_availability": (round(h1["none_seen_availability"], 6)
                                           if h1 else "NOT_AVAILABLE"),
            "none_seen_change": (round(dev["none_seen_availability"]
                                       - h1["none_seen_availability"], 6)
                                 if dev and h1 else "NOT_COMPARABLE"),
        })
    return rows


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    table, comparison = build_table()
    print(f"wrote {len(table)} observations and {len(comparison)} comparison cells")
