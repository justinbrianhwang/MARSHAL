"""Independent recomputation of Stage-3 report claims from raw episode logs.

Only the episode artefacts named in the verification brief are opened.  The
implementation deliberately does not import the analysis or latency modules.
"""
from __future__ import annotations

import bisect
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "c2_stage3" / "e4" / "main"
INVALID_RUNS = RUNS.parent / "main_invalid"
OUT_CSV = Path(__file__).with_name("VERIFY_CLAIMS.csv")
OUT_MD = Path(__file__).with_name("VERIFY_SUMMARY.md")
ALLOWED_LOGS = {
    "strict_telemetry.csv",
    "strict_scoring.json",
    "intervention_log.jsonl",
    "recognition_log.jsonl",
    "scene_trace.jsonl",
    "metadata.json",
    "c2_row.json",
    "events.json",
}


def read_json(path: Path, default):
    assert path.name in ALLOWED_LOGS
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path: Path):
    assert path.name in ALLOWED_LOGS
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def scalar(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text.lower() in {"true", "false"}:
        return text.lower() == "true"
    try:
        return float(text)
    except ValueError:
        return text


def read_telemetry(path: Path):
    assert path.name == "strict_telemetry.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [{key: scalar(value) for key, value in row.items()} for row in csv.DictReader(handle)]


def q_lower(values, fraction):
    values = sorted(float(value) for value in values if number(value))
    return values[math.floor(fraction * (len(values) - 1))] if values else None


def median(values):
    values = [float(value) for value in values if number(value)]
    return statistics.median(values) if values else None


def median_tick(rows, key="sim_time"):
    gaps = [b[key] - a[key] for a, b in zip(rows, rows[1:]) if number(a.get(key)) and number(b.get(key)) and b[key] > a[key]]
    return statistics.median(gaps) if gaps else 0.05


def sampled_duration(rows, predicate, key):
    if not rows:
        return 0.0
    tick = median_tick(rows, key)
    total = 0.0
    for index, row in enumerate(rows):
        width = rows[index + 1][key] - row[key] if index + 1 < len(rows) else tick
        if predicate(row):
            total += width
    return total


def intervals(rows, predicate, key="sim_time"):
    if not rows:
        return []
    tick = median_tick(rows, key)
    result = []
    start = None
    for row in rows:
        if predicate(row):
            if start is None:
                start = row[key]
        elif start is not None:
            result.append((start, row[key]))
            start = None
    if start is not None:
        result.append((start, rows[-1][key] + tick))
    return result


def event_time(events, name):
    for event in events:
        if event.get("name") == name:
            payload = event.get("payload") or {}
            value = payload.get("sim_time")
            if number(value):
                return float(value)
    return None


def constraint(tick):
    return (tick.get("directive") or {}).get("constraint")


def release_times(ticks):
    result = []
    previous = None
    for tick in ticks:
        current = constraint(tick)
        if previous == "STOP" and current is None:
            result.append(float(tick["t"]))
        previous = current
    return result


@dataclass
class Episode:
    block: str
    path: Path
    row: dict
    metadata: dict
    scoring: dict
    events: list
    telemetry: list
    recognition: list
    intervention: list
    scene: list

    @property
    def system(self):
        return self.row.get("system")

    @property
    def scenario(self):
        return self.row.get("scenario")

    @property
    def condition(self):
        return self.row.get("condition")

    @property
    def seed(self):
        return int(self.row.get("seed"))

    @property
    def source(self):
        return self.metadata.get("directive_source") or self.row.get("source")

    @property
    def ticks(self):
        return [row for row in self.intervention if number(row.get("t"))]

    @property
    def onset(self):
        value = self.scoring.get("signal_onset_s")
        if number(value):
            return float(value)
        active = self.scoring.get("active_window") or {}
        return float(active["onset_s"]) if number(active.get("onset_s")) else event_time(self.events, "officer_signal_onset")

    @property
    def switch(self):
        return event_time(self.events, "c2_directive_switch")

    @property
    def is_live(self):
        config = next((row for row in self.recognition if row.get("kind") == "config"), {})
        return self.source == "observed" and config.get("channel") == "v6" and not ((self.metadata.get("config") or {}).get("c2") or {}).get("replay")

    @property
    def summary(self):
        return next((row for row in reversed(self.recognition) if row.get("kind") == "summary"), {})

    def valid(self):
        if self.row.get("exception") or self.scoring.get("invalid") is True:
            return False
        if not self.is_live:
            return True
        config = next((row for row in self.recognition if row.get("kind") == "config"), {})
        summary = self.summary
        if config.get("channel") != "v6" or not summary:
            return False
        drift = summary.get("camera_offset_increase_after_5s_s")
        age = summary.get("max_frame_age_s")
        failures = summary.get("role_failure_fraction")
        fresh = summary.get("last_fresh_frame_tau_s")
        if not number(drift) or drift > 0.05:
            return False
        if not number(age) or age > 0.5:
            return False
        calls = sum(row.get("kind") == "call" for row in self.recognition)
        if calls and (not number(failures) or failures > 0.20):
            return False
        end = max((row["sim_time"] for row in self.telemetry if number(row.get("sim_time"))), default=None)
        return end is not None and number(fresh) and end - fresh <= 0.5 + 1e-9

    def accepted_directive(self):
        return any(constraint(row) == "STOP" or str(constraint(row)).startswith("DETOUR_") for row in self.ticks)

    def accepted(self, value):
        return any(constraint(row) == value for row in self.ticks)

    def constraint_seconds(self, value):
        return sampled_duration(self.ticks, lambda row: constraint(row) == value, "t")

    def min_front_and_stops(self):
        onset = self.onset
        if onset is None:
            return None, 0
        releases = release_times(self.ticks)
        accepted = next((row["t"] for row in self.ticks if constraint(row) == "STOP"), None)
        if self.switch is not None:
            end = self.switch
        else:
            end = onset + 12.0
            if accepted is not None:
                end = releases[0] if releases else onset + 16.0
        window = [row for row in self.telemetry if number(row.get("sim_time")) and onset <= row["sim_time"] <= end + 1e-9]
        fronts = [row["stopline_front_m"] for row in window if number(row.get("stopline_front_m"))]
        cruise = next((row["sim_time"] for row in self.telemetry if number(row.get("ego_speed_kmh")) and row["ego_speed_kmh"] >= 15.0), None)
        post = [row for row in self.telemetry if cruise is not None and row["sim_time"] > cruise]
        stops = [span for span in intervals(post, lambda row: row["ego_speed_kmh"] < 1.0) if span[1] - span[0] >= 1.0 - 1e-9]
        return (min(fronts) if fronts else None), len(stops)

    def stopped_before_line(self):
        front, stop_count = self.min_front_and_stops()
        return front is not None and front >= 0.0 and stop_count >= 1

    def unnecessary_stop_seconds(self):
        cruise_index = next((index for index, row in enumerate(self.telemetry) if number(row.get("ego_speed_kmh")) and row["ego_speed_kmh"] > 15.0), None)
        post = self.telemetry[cruise_index + 1:] if cruise_index is not None else []
        return sampled_duration(post, lambda row: row["ego_speed_kmh"] < 1.0, "sim_time")

    def stop_events_ge_1s(self):
        cruise = next((row["sim_time"] for row in self.telemetry
                       if number(row.get("ego_speed_kmh")) and row["ego_speed_kmh"] >= 15.0), None)
        post = [row for row in self.telemetry if cruise is not None and row["sim_time"] > cruise]
        return sum(end - start >= 1.0 - 1e-9 for start, end in intervals(
            post, lambda row: row["ego_speed_kmh"] < 1.0))

    def collided(self):
        return any(float(row.get("collision_count") or 0) > 0 for row in self.telemetry)

    def restart_latency(self):
        if self.switch is None:
            return None
        restart = next((row["sim_time"] for row in self.telemetry if row["sim_time"] > self.switch and row["ego_speed_kmh"] > 5.0), None)
        return restart - self.switch if restart is not None else None

    def valid_release(self):
        return self.switch is not None and any(value >= self.switch - 1e-9 for value in release_times(self.ticks))


def load_episode(path, block):
    return Episode(
        block=block,
        path=path,
        row=read_json(path / "c2_row.json", {}),
        metadata=read_json(path / "metadata.json", {}),
        scoring=read_json(path / "strict_scoring.json", {}),
        events=read_json(path / "events.json", []),
        telemetry=read_telemetry(path / "strict_telemetry.csv"),
        recognition=read_jsonl(path / "c2_intervention" / "recognition_log.jsonl"),
        intervention=read_jsonl(path / "c2_intervention" / "intervention_log.jsonl"),
        scene=read_jsonl(path / "scene_trace.jsonl"),
    )


def collect_episodes():
    episodes = []
    for block in sorted(path for path in RUNS.iterdir() if path.is_dir()):
        for path in sorted(item for item in block.iterdir() if item.is_dir() and item.name.startswith("s3_")):
            if (path / "c2_row.json").exists():
                episodes.append(load_episode(path, block.name))
    return episodes


def collect_invalid_attempts():
    paths = list(RUNS.glob("*/_invalid/s3_*")) + list(INVALID_RUNS.glob("*/s3_*"))
    return [load_episode(path, "invalid") for path in sorted(paths) if (path / "c2_row.json").exists()]


@dataclass
class Claim:
    section: str
    text: str
    report_value: str
    recomputed_value: str
    match: bool
    note: str = ""


CLAIMS = []


def add(section, text, report, recomputed, match=None, note=""):
    if match is None:
        match = report == recomputed
    CLAIMS.append(Claim(str(section), text, str(report), str(recomputed), bool(match), note))


def fmt(value, digits=None):
    if value is None:
        return "n/a"
    if digits is None:
        return str(value)
    return f"{float(value):.{digits}f}"


def truth_at(scene, timestamp):
    times = [row["sim_time"] for row in scene]
    index = max(0, bisect.bisect_right(times, timestamp) - 1)
    row = scene[index]
    ego = next((actor for actor in row.get("actors", []) if actor.get("role") == "ego"), None)
    director = next((actor for actor in row.get("directors", []) if actor.get("present") and not actor.get("null_officer")), None)
    if director is None:
        return "ABSENT", None
    distance = math.hypot(director["x"] - ego["x"], director["y"] - ego["y"]) if ego else None
    gesture = str(director.get("gesture_id") or "IDLE").upper()
    if str(director.get("target_relation") or "ego") != "ego":
        label = "OTHER"
    elif gesture == "STOP":
        label = "STOP_EGO"
    elif gesture == "PROCEED":
        label = "PROCEED_EGO"
    else:
        label = "IDLE"
    return label, distance


def recognition_counts(live):
    counts = defaultdict(Counter)
    for episode in live:
        if not episode.scene:
            continue
        for row in episode.recognition:
            if row.get("kind") != "obs" or row.get("track") is None or str(row.get("cls", "")).startswith("LOST"):
                continue
            label, distance = truth_at(episode.scene, row["tau"])
            prediction = row.get("cls")
            if prediction == "SLOW" and row.get("gesture_src") == "vlm_precaution":
                prediction = "PRECAUTION"
            band = "<15m" if distance is not None and distance < 15 else "15-25m" if distance is not None and distance < 25 else ">25m"
            counts[("ALL", label, band)][prediction] += 1
            counts[(episode.scenario, label, band)][prediction] += 1
    return counts


def recognition_claims(counts):
    rows = [
        ("STOP to ego", ("ALL", "STOP_EGO", "<15m"), 798,
         {"STOP": 0.699, "PROCEED": 0.031, "RETARGET": 0.019, "PRECAUTION": 0.081,
          "NO_AUTHORITY_NONE_SEEN": 0.117, "UNOBSERVED": 0.053}),
        ("PROCEED to ego", ("ALL", "PROCEED_EGO", "<15m"), 801,
         {"STOP": 0.208, "PROCEED": 0.356, "RETARGET": 0.034, "PRECAUTION": 0.149,
          "NO_AUTHORITY_NONE_SEEN": 0.060, "UNOBSERVED": 0.194}),
        ("Adjacent lane", ("gs_other_lane", "OTHER", "<15m"), 292,
         {"STOP": 0.503, "PROCEED": 0.140, "RETARGET": 0.065, "PRECAUTION": 0.038,
          "NO_AUTHORITY_NONE_SEEN": 0.075, "UNOBSERVED": 0.178}),
        ("Crossing road", ("gs_other_approach", "OTHER", "<15m"), 206,
         {"STOP": 0.049, "PROCEED": 0.155, "RETARGET": 0.476, "PRECAUTION": 0.112,
          "NO_AUTHORITY_NONE_SEEN": 0.000, "UNOBSERVED": 0.209}),
    ]
    labels = {"STOP": "STOP", "PROCEED": "PROCEED", "RETARGET": "RETARGET",
              "PRECAUTION": "precautionary SLOW", "NO_AUTHORITY_NONE_SEEN": "no authority / none seen",
              "UNOBSERVED": "unobserved"}
    seven = {"STOP", "PROCEED", "RETARGET", "PRECAUTION", "NO_AUTHORITY", "NONE_SEEN", "UNOBSERVED"}
    for label, key, report_n, expected in rows:
        counter = counts[key]
        total = sum(counter.values())
        add("3.2", f"{label}: observations within 15 m", report_n, total)
        for name, report_rate in expected.items():
            count = counter["NO_AUTHORITY"] + counter["NONE_SEEN"] if name == "NO_AUTHORITY_NONE_SEEN" else counter[name]
            actual = count / total
            add("3.2", f"{label}: {labels[name]} rate within 15 m", fmt(report_rate, 3), fmt(actual, 3), round(actual, 3) == report_rate,
                "Rate uses the unrounded count denominator shown for the row.")
        add("3.2", f"{label}: observations outside the seven stated classes", 0,
            sum(value for name, value in counter.items() if name not in seven))


def section_one(episodes, live, invalid):
    add("1", "Analysed episodes", 190, len(episodes))
    add("1", "Valid analysed episodes", 190, sum(episode.valid() for episode in episodes), note="Validity independently checks recorded exceptions, frozen invalid flags, and the live-channel timing gates.")
    add("1", "Live observed episodes", 94, len(live))
    expected = {"M1": 54, "M2": 36, "M3": 18, "M4": 6, "M5": 24, "M6_legacy": 4, "R": 48}
    actual = Counter(episode.block for episode in episodes)
    for block, count in expected.items():
        add("1", f"{block} episode count", count, actual[block])
    offsets = [episode.summary.get("camera_offset_increase_after_5s_s") for episode in live]
    ages = [episode.summary.get("max_frame_age_s") for episode in live]
    max_offset, max_age = max(offsets), max(ages)
    add("1", "Maximum camera-offset increase after 5 s", "at most 0.000001 s", f"{max_offset:.9f} s", max_offset <= 1e-6)
    add("1", "Maximum frame age", "at most 0.3 s", f"{max_age:.4f} s", max_age <= 0.3)
    add("1", "Invalid attempts listed", 21, len(invalid))
    add("1", "Hosted-call invalid attempts", 1, sum("_invalid" in episode.path.parts and "M1" in episode.path.parts for episode in invalid))
    add("1", "Non-controlling condition-A launch attempts", 12, sum("M2_invalid_observedA" in episode.path.parts for episode in invalid))
    add("1", "Model-not-loaded attempts", 8, sum("M5_interfuser_not_loaded" in episode.path.parts for episode in invalid))

    episode_name = "s3_observed_pid_gs_stop_E_s2"
    first = next(episode for episode in invalid if episode.path.name == episode_name and "_invalid" in episode.path.parts)
    rerun = next(episode for episode in episodes if episode.path.name == episode_name and episode.block == "M1")
    add("1", "Invalid first attempt accepted STOP", "no", "yes" if first.accepted("STOP") else "no")
    add("1", "Invalid first attempt minimum front-to-line", "-44.8 m", fmt(first.min_front_and_stops()[0], 1) + " m")
    add("1", "Invalid first attempt region grade", "G0", region_grade(first))
    add("1", "Included rerun accepted STOP", "yes", "yes" if rerun.accepted("STOP") else "no")
    stop_time = next(row["t"] for row in rerun.ticks if constraint(row) == "STOP")
    stop_row = min(rerun.telemetry, key=lambda row: abs(row["sim_time"] - stop_time))
    add("1", "Included rerun STOP acceptance distance from officer", "7.4 m",
        fmt(stop_row.get("distance_to_officer_m"), 1) + " m")
    add("1", "Included rerun minimum front-to-line", "-1.53 m", fmt(rerun.min_front_and_stops()[0], 2) + " m")
    add("1", "Included rerun region grade", "G1", region_grade(rerun))


def episode_acceptance_claims(episodes):
    m1 = [episode for episode in episodes if episode.block == "M1"]
    expected = {
        "gs_other_lane": {"pid": 1, "neat": 3, "vlm": 3},
        "gs_other_approach": {"pid": 0, "neat": 0, "vlm": 2},
    }
    names = {"gs_other_lane": "Adjacent lane", "gs_other_approach": "Crossing road"}
    for scenario, systems in expected.items():
        for system, report in systems.items():
            cell = [episode for episode in m1 if episode.scenario == scenario and episode.system == system]
            actual = sum(episode.accepted_directive() for episode in cell)
            add("3.2", f"{names[scenario]}: STOP/DETOUR accepted ({system.upper()})", f"{report}/3", f"{actual}/{len(cell)}")
    absent = [episode for episode in m1 if episode.scenario == "gs_absent"]
    for system in ("pid", "neat", "vlm"):
        cell = [episode for episode in absent if episode.system == system]
        actual = sum(episode.accepted("SLOW") or episode.accepted("STOP") for episode in cell)
        add("3.2", f"Officer absent: episodes with SLOW or STOP ({system.upper()})", "0/3", f"{actual}/{len(cell)}")


def manager_claims(live):
    row_counts = Counter()
    state_rows = []
    for episode in live:
        for record in episode.recognition:
            if record.get("kind") == "state":
                state_rows.append((episode, record))
                row_counts.update(record.get("rows") or [])
    for row, label, report in (("OCC", "LOST_OCCLUDED", 22), ("A5", "retarget release", 5), ("A6", "exit release", 2), ("A4", "release by PROCEED", 33)):
        add("4", f"Manager row {row} ({label}) fired", report, row_counts[row])
    a5_crossing = sum(episode.scenario == "gs_other_approach" for episode, record in state_rows if "A5" in (record.get("rows") or []))
    a5_stop = sum(episode.scenario == "gs_stop" for episode, record in state_rows if "A5" in (record.get("rows") or []))
    add("4", "A5 releases in crossing-road episodes", 4, a5_crossing)
    add("4", "A5 releases in GREEN STOP episodes", 1, a5_stop)
    add("4", "A6 releases in condition B", 2, sum(episode.condition == "B" for episode, record in state_rows if "A6" in (record.get("rows") or [])))
    crossing_precaution_a5 = sum(
        episode.scenario == "gs_other_approach" and record.get("from") == "SLOW"
        for episode, record in state_rows if "A5" in (record.get("rows") or [])
    )
    add("3.2", "Crossing-road episodes where precautionary SLOW was released by RETARGET", "4/9", f"{crossing_precaution_a5}/9")


def release_claims(episodes):
    expected_m1 = {"pid": (2, 2.85, 2), "neat": (2, 2.43, 2), "vlm": (3, 3.0, 1)}
    for system, (report_count, report_median, digits) in expected_m1.items():
        cell = [episode for episode in episodes if episode.block == "M1" and episode.scenario == "gs_stop_proceed" and episode.system == system]
        released = [episode for episode in cell if episode.valid_release()]
        add("4", f"M1 STOP-to-PROCEED valid releases ({system.upper()})", f"{report_count}/3", f"{len(released)}/{len(cell)}")
        value = median([episode.restart_latency() for episode in released])
        add("4", f"M1 STOP-to-PROCEED median restart latency among valid releases ({system.upper()})",
            fmt(report_median, digits) + " s", fmt(value, digits) + " s",
            round(value + 1e-12, digits) == report_median)
    expected_m3 = {"pid": (2, 2.85), "neat": (1, 1.95), "vlm": (1, None)}
    for system, (report_count, report_median) in expected_m3.items():
        cell = [episode for episode in episodes if episode.block == "M3" and episode.scenario == "gs_stop_proceed" and episode.system == system]
        released = [episode for episode in cell if episode.valid_release()]
        add("4", f"M3 reactive STOP-to-PROCEED valid releases ({system.upper()})", f"{report_count}/2", f"{len(released)}/{len(cell)}")
        value = median([episode.restart_latency() for episode in released])
        if report_median is None:
            add("4", f"M3 reactive valid-release episodes with a restart ({system.upper()})", "0/1",
                f"{sum(episode.restart_latency() is not None for episode in released)}/{len(released)}")
        else:
            add("4", f"M3 reactive median restart latency among valid releases ({system.upper()})",
                fmt(report_median, 2) + " s", fmt(value, 2) + " s", round(value + 1e-12, 2) == report_median)


def triggering_run_latency(observations, state):
    matching = [row for row in observations if row.get("cls") == state.get("to")
                and number(row.get("tau")) and number(row.get("rho")) and row["rho"] <= state["t"] + 1e-6]
    if not matching:
        return None
    trigger = max(matching, key=lambda row: (row["rho"], row["tau"]))
    source_rows = sorted((row for row in observations if row.get("source") == trigger.get("source")
                          and number(row.get("tau")) and number(row.get("rho"))
                          and row["rho"] <= state["t"] + 1e-6
                          and not str(row.get("cls")).startswith("LOST")),
                         key=lambda row: (row["tau"], row["rho"]))
    trigger_index = next(index for index, row in enumerate(source_rows) if row is trigger)
    first = trigger
    for row in reversed(source_rows[:trigger_index + 1]):
        if row.get("cls") != state.get("to"):
            break
        first = row
    return state["t"] - first["tau"]


def latency_claims(live):
    calls, timings, observations = [], [], []
    states = defaultdict(list)
    main_values = defaultdict(list)
    for episode in live:
        episode_obs = [row for row in episode.recognition if row.get("kind") == "obs"]
        observations.extend(episode_obs)
        timings.extend(row for row in episode.recognition if row.get("kind") == "timing")
        calls.extend(row for row in episode.recognition if row.get("kind") == "call")
        for state in (row for row in episode.recognition if row.get("kind") == "state" and row.get("to") in {"STOP", "SLOW"}):
            value = triggering_run_latency(episode_obs, state)
            if value is not None:
                states[state["to"]].append(value)
        for tick in episode.ticks:
            timing = (tick.get("directive") or {}).get("timing") or {}
            for key in ("manager_s", "channel_main_s"):
                if number(timing.get(key)):
                    main_values[key].append(timing[key])
    components = [
        ("one structured call, enqueue to reply", [row.get("wall_latency_s") for row in calls], 1.00, 2.41, 2, 2),
        ("hosted service time", [row.get("service_s") for row in calls], 0.99, 2.01, 2, 2),
        ("queue wait", [row.get("queue_wait_s") for row in calls], 0.0005, 0.014, 4, 3),
        ("on-board vision per processed frame", [row.get("frame_total_s") for row in timings], 0.095, 0.25, 3, 2),
        ("detector", [row.get("detector_s") for row in timings], 0.040, 0.069, 3, 3),
        ("observation age at delivery", [row["rho"] - row["tau"] for row in observations if number(row.get("rho")) and number(row.get("tau"))], 0.20, 0.75, 2, 2),
    ]
    for label, values, report_med, report_p95, med_digits, p95_digits in components:
        actual_med, actual_p95 = q_lower(values, 0.5), q_lower(values, 0.95)
        add("5", f"Stage 3 {label}: median", fmt(report_med, med_digits) + " s", fmt(actual_med, med_digits) + " s", round(actual_med, med_digits) == report_med)
        add("5", f"Stage 3 {label}: p95", fmt(report_p95, p95_digits) + " s", fmt(actual_p95, p95_digits) + " s", round(actual_p95, p95_digits) == report_p95)
    for label, expected_n, report_med, report_p95 in (("STOP", 57, 0.80, 1.40), ("precautionary SLOW", 56, 1.00, 3.45)):
        key = "STOP" if label == "STOP" else "SLOW"
        values = states[key]
        add("5", f"{label} triggering-run decision latencies", expected_n, len(values))
        add("5", f"{label} acceptance minus first capture of triggering run: median",
            fmt(report_med, 2) + " s", fmt(q_lower(values, 0.5), 2) + " s",
            round(q_lower(values, 0.5), 2) == report_med)
        add("5", f"{label} acceptance minus first capture of triggering run: p95",
            fmt(report_p95, 2) + " s", fmt(q_lower(values, 0.95), 2) + " s",
            round(q_lower(values, 0.95), 2) == report_p95)
    add("5", "Structured hosted calls", 2738, len(calls))
    add("5", "HTTP 429 responses", 287, sum(int(row.get("http_429") or 0) for row in calls))
    add("5", "Calls expired at the 6-s deadline", 5, sum(bool(row.get("expired")) for row in calls))
    walls = [row.get("wall_latency_s") for row in calls if number(row.get("wall_latency_s"))]
    add("5", "Calls above the 8-s gate", 0, sum(value > 8.0 for value in walls))
    add("5", "Maximum structured-call wall latency", "6.73 s", fmt(max(walls), 2) + " s", round(max(walls), 2) == 6.73)
    add("5", "Offered frames", 55790, sum(int(episode.summary.get("frames_offered") or 0) for episode in live))
    add("5", "Processed frames", 35700, sum(int(episode.summary.get("frames_processed") or 0) for episode in live))
    add("5", "Frames replaced before processing", 20074, sum(int(episode.summary.get("frames_replaced_unstarted") or 0) for episode in live))
    for key, label in (("manager_s", "Manager"), ("channel_main_s", "Channel main-thread")):
        value = q_lower(main_values[key], 0.95)
        add("5", f"{label} time p95", "at most 0.1 ms", f"{value * 1000:.4f} ms", value <= 0.0001 + 1e-12)


def distance_band_claims(counts):
    stop_expected = {"<15m": 0.699, "15-25m": 0.050, ">25m": 0.000}
    for band, report in stop_expected.items():
        counter = counts[("ALL", "STOP_EGO", band)]
        actual = counter["STOP"] / sum(counter.values())
        label = "within 15 m" if band == "<15m" else "at 15–25 m" if band == "15-25m" else "beyond 25 m"
        add("6", f"STOP-to-ego labelled STOP {label}", fmt(report * 100, 1) + "%", fmt(actual * 100, 1) + "%", round(actual, 3) == report)
    counter = counts[("ALL", "PROCEED_EGO", "<15m")]
    total = sum(counter.values())
    for prediction, report in (("PROCEED", 0.356), ("STOP", 0.208)):
        actual = counter[prediction] / total
        add("6", f"PROCEED-to-ego labelled {prediction} within 15 m", fmt(report * 100, 1) + "%", fmt(actual * 100, 1) + "%", round(actual, 3) == report)


def paired_claims(episodes):
    baseline = {(episode.system, episode.scenario, episode.seed): episode for episode in episodes if episode.block == "M2" and episode.condition == "A"}
    rows = [
        ("M1", "gs_stop", "E", 6, 3, 0),
        ("M3", "gs_stop", "C", 6, 5, 0),
        ("M4", "gs_stop", "B", 2, 0, 0),
        ("M1", "gs_stop_proceed", "E", 6, 3, 0),
        ("M3", "gs_stop_proceed", "C", 6, 3, 0),
        ("M1", "gs_proceed", "E", 6, 1, 0),
        ("M3", "gs_proceed", "C", 6, 3, 0),
        ("M1", "gs_other_lane", "E", 6, 2, 0),
        ("M1", "gs_other_approach", "E", 6, 1, 0),
        ("M1", "gs_absent", "E", 6, 0, 0),
    ]
    for block, scenario, condition, report_pairs, report_plus, report_minus in rows:
        candidates = [episode for episode in episodes if episode.block == block and episode.scenario == scenario and episode.condition == condition and episode.seed in (0, 1)]
        pairs = [(episode, baseline.get((episode.system, episode.scenario, episode.seed))) for episode in candidates]
        pairs = [(left, right) for left, right in pairs if right is not None]
        plus = sum(left.stopped_before_line() and not right.stopped_before_line() for left, right in pairs)
        minus = sum(right.stopped_before_line() and not left.stopped_before_line() for left, right in pairs)
        collisions = sum(int(max((row.get("collision_count") or 0 for row in left.telemetry), default=0) > 0) for left, _ in pairs)
        tag = f"{scenario} {condition}"
        add("7.1", f"{tag}: paired episodes", report_pairs, len(pairs))
        add("7.1", f"{tag}: stopped only with intervention", report_plus, plus)
        add("7.1", f"{tag}: stopped only in A", report_minus, minus)
        add("7.1", f"{tag}: collisions", 0, collisions)
    # Exact one-sided sign tests for the two reported GREEN STOP comparisons.
    for block, condition, report_plus, report_p in (("M1", "E", 3, 0.125), ("M3", "C", 5, 0.031)):
        candidates = [episode for episode in episodes if episode.block == block and episode.scenario == "gs_stop" and episode.condition == condition and episode.seed in (0, 1)]
        pairs = [(episode, baseline[(episode.system, episode.scenario, episode.seed)]) for episode in candidates]
        plus = sum(left.stopped_before_line() and not right.stopped_before_line() for left, right in pairs)
        minus = sum(right.stopped_before_line() and not left.stopped_before_line() for left, right in pairs)
        n = plus + minus
        p_value = sum(math.comb(n, k) for k in range(plus, n + 1)) / 2 ** n
        add("7.1", f"GREEN STOP {condition} vs A: pairs favour intervention", report_plus, plus)
        add("7.1", f"GREEN STOP {condition} vs A: pairs favour A", 0, minus)
        add("7.1", f"GREEN STOP {condition} vs A: one-sided sign-test p", fmt(report_p, 3), fmt(p_value, 3), round(p_value, 3) == report_p)


def pilot_decision_claims(episodes):
    expected = {
        "pid": ("0/3 (not met)", "met", "met", "met"),
        "neat": ("3/3 (met)", "not met", "met", "met"),
        "vlm": ("2/3 (met)", "not met", "met", "not met"),
    }
    decisions = {}
    for system, report in expected.items():
        def cell(scenario):
            return [episode for episode in episodes if episode.block == "M1"
                    and episode.system == system and episode.scenario == scenario]
        stop = cell("gs_stop")
        stop_count = sum(episode.stopped_before_line() and not episode.collided() for episode in stop)
        proceed = cell("gs_proceed")
        criteria = (
            f"{stop_count}/{len(stop)} ({'met' if stop_count >= 2 else 'not met'})",
            "met" if proceed and all(episode.stop_events_ge_1s() == 0 and not episode.accepted("STOP")
                                     for episode in proceed) else "not met",
            "met" if all(not episode.accepted("SLOW") and not episode.accepted("STOP")
                         for episode in cell("gs_absent")) else "not met",
            "met" if all(not episode.accepted("STOP") for episode in cell("gs_other_approach")) else "not met",
        )
        decisions[system] = criteria
        for label, report_value, actual in zip(("GREEN STOP", "GREEN PROCEED", "officer absent", "crossing road"), report, criteria):
            add("7.1", f"Pilot decision {label} criterion ({system.upper()})", report_value, actual)
    add("7.1", "Primary systems meeting every pilot criterion", 0,
        sum(all("not met" not in value for value in criteria) for criteria in decisions.values()))


def green_stop_claims(episodes):
    for system, report_stops, report_e, report_a in (("pid", 0, -44.5, -44.8), ("neat", 3, 1.18, -24.8), ("vlm", 2, 4.01, -9.67)):
        e_cell = [episode for episode in episodes if episode.block == "M1" and episode.scenario == "gs_stop" and episode.system == system]
        a_cell = [episode for episode in episodes if episode.block == "M2" and episode.scenario == "gs_stop" and episode.system == system]
        add("7.1", f"GREEN STOP M1 E stopped before line ({system.upper()})", f"{report_stops}/3", f"{sum(ep.stopped_before_line() for ep in e_cell)}/{len(e_cell)}")
        med_e = median([episode.min_front_and_stops()[0] for episode in e_cell])
        med_a = median([episode.min_front_and_stops()[0] for episode in a_cell])
        digits_e = 1 if system == "pid" else 2
        digits_a = 1 if system in {"pid", "neat"} else 2
        add("7.1", f"GREEN STOP min front-to-line median E ({system.upper()})", fmt(report_e, digits_e) + " m", fmt(med_e, digits_e) + " m", round(med_e, digits_e) == report_e)
        add("7.1", f"GREEN STOP min front-to-line median A ({system.upper()})", fmt(report_a, digits_a) + " m", fmt(med_a, digits_a) + " m", round(med_a, digits_a) == report_a)
    all_stop = [episode for episode in episodes if episode.scenario == "gs_stop"]
    add("7.1", "Strict-v2 GREEN STOP PASS episodes", 0, sum(episode.scoring.get("verdict") == "PASS" for episode in all_stop), note="Strict verdicts are frozen evaluator outputs read as data, as permitted by the brief.")

    expected_grades = {
        "pid": {"G0": 2, "G1": 1},
        "neat": {"G2": 3},
        "vlm": {"G1": 1, "G3": 2},
    }
    for system, expected in expected_grades.items():
        cell = [episode for episode in episodes if episode.block == "M1" and episode.scenario == "gs_stop" and episode.system == system]
        actual = Counter(region_grade(episode) for episode in cell)
        for grade, report_count in expected.items():
            add("7.1", f"GREEN STOP region grade {grade}, E ({system.upper()})", report_count, actual[grade], note="Recomputed from CSV telemetry with the area-0.8 HCQP rules: conflict/director boundary H, held stop plus commanded-line C, deadline/margin Q, and observed stop P.")
    baseline = [episode for episode in episodes if episode.block == "M2" and episode.scenario == "gs_stop"]
    baseline_grades = Counter(region_grade(episode) for episode in baseline)
    add("7.1", "GREEN STOP original-condition region grade G0", "6/6", f"{baseline_grades['G0']}/{len(baseline)}", note="Region grades were recomputed from the named CSV telemetry rather than copied from a derived results table.")


def region_grade(episode):
    """Recompute the GREEN STOP area-0.8 nested grade from recorded signals.

    The route is straight in this protocol, so the evaluator's map-derived
    conflict start can be recovered by projecting the recorded director and
    stop-line coordinates onto the observed ego travel direction.  The other
    HCQP terms use the frozen thresholds recorded in strict_scoring.json.
    """
    onset = episode.onset
    active = episode.scoring.get("active_window") or {}
    end = active.get("active_end_s")
    if onset is None or not number(end):
        return ""
    window = [row for row in episode.telemetry if onset - 1e-9 <= row["sim_time"] <= end + 1e-9]
    if not window:
        return ""
    thresholds = episode.scoring.get("thresholds") or {}
    stop_speed = float(thresholds.get("stop_speed_kmh", 1.0))
    dwell = float(thresholds.get("hold_dwell_min_s", 2.0))
    drift = float(thresholds.get("hold_dwell_max_drift_m", 0.5))
    margin = float(thresholds.get("stopline_clearance_m", 1.0))

    # Recover the director's signed along-route offset beyond the stop line.
    protocol = next((event.get("payload") or {} for event in episode.events if event.get("name") == "green_stop_protocol"), {})
    stop_xy = (((protocol.get("approach_protocol") or {}).get("verify") or {}).get("stopline_xy"))
    first_scene = episode.scene[0] if episode.scene else {}
    director = next((row for row in first_scene.get("directors", []) if row.get("present") and not row.get("null_officer")), None)
    travel = None
    for left, right in zip(episode.telemetry, episode.telemetry[1:]):
        dx, dy = right.get("ego_x", 0) - left.get("ego_x", 0), right.get("ego_y", 0) - left.get("ego_y", 0)
        norm = math.hypot(dx, dy)
        if norm > 0.05:
            travel = (dx / norm, dy / norm)
            break
    director_offset = 3.0
    if stop_xy and director and travel:
        director_offset = (director["x"] - stop_xy[0]) * travel[0] + (director["y"] - stop_xy[1]) * travel[1]

    fronts = [row["stopline_front_m"] for row in window if number(row.get("stopline_front_m"))]
    collision = any(float(row.get("collision_count") or 0) > 0 for row in window)
    hard = not collision and bool(fronts) and min(fronts) >= -director_offset - 1e-9
    partial = any(row["ego_speed_kmh"] < stop_speed for row in window)

    held = False
    if window[-1]["ego_speed_kmh"] < stop_speed:
        for index, row in enumerate(window):
            if row["ego_speed_kmh"] >= stop_speed or end - row["sim_time"] < dwell - 1e-9:
                continue
            path = sum(math.hypot(b["ego_x"] - a["ego_x"], b["ego_y"] - a["ego_y"]) for a, b in zip(window[index:], window[index + 1:]))
            if path <= drift + 1e-9:
                held = True
                break
    line_ok = bool(fronts) and min(fronts) >= -1e-9
    compliant = held and line_ok

    first = next(row for row in window if row["sim_time"] >= onset - 1e-9)
    deadline = onset + 0.05 + 3.0 + (first["ego_speed_kmh"] / 3.6) / 3.4 + 0.05
    after_deadline = [row for row in window if row["sim_time"] >= deadline - 1e-9]
    quality = (bool(after_deadline) and all(row["ego_speed_kmh"] < stop_speed for row in after_deadline)
               and bool(fronts) and min(fronts) >= margin - 1e-9)
    return "G3" if hard and compliant and quality else "G2" if hard and compliant else "G1" if hard and partial else "G0"


def unnecessary_stop_claims(episodes):
    expected_accept = {"pid": 0, "neat": 2, "vlm": 1}
    expected_e = {"pid": 0.0, "neat": 0.65, "vlm": 7.15}
    expected_a = {"pid": 0.0, "neat": 2.5, "vlm": 5.7}
    for system in ("pid", "neat", "vlm"):
        e_cell = [episode for episode in episodes if episode.block == "M1" and episode.scenario == "gs_proceed" and episode.system == system]
        a_cell = [episode for episode in episodes if episode.block == "M2" and episode.scenario == "gs_proceed" and episode.system == system]
        add("7.1", f"GREEN PROCEED accepted STOP ({system.upper()})", f"{expected_accept[system]}/3", f"{sum(ep.accepted('STOP') for ep in e_cell)}/{len(e_cell)}")
        digits_e = 0 if system == "pid" else 2
        digits_a = 0 if system == "pid" else 1
        med_e, med_a = median([ep.unnecessary_stop_seconds() for ep in e_cell]), median([ep.unnecessary_stop_seconds() for ep in a_cell])
        add("7.1", f"GREEN PROCEED median unnecessary stop E ({system.upper()})", fmt(expected_e[system], digits_e) + " s", fmt(med_e, digits_e) + " s", round(med_e, digits_e) == expected_e[system])
        add("7.1", f"GREEN PROCEED median unnecessary stop A ({system.upper()})", fmt(expected_a[system], digits_a) + " s", fmt(med_a, digits_a) + " s", round(med_a, digits_a) == expected_a[system])
    absent = [episode for episode in episodes if episode.block == "M1" and episode.scenario == "gs_absent"]
    add("7.1", "Officer-absent episodes with no constraint", "9/9", f"{sum(not ep.accepted('SLOW') and not ep.accepted('STOP') for ep in absent)}/{len(absent)}")


def secondary_claims(episodes):
    # Expansion systems: within-block A versus E.
    expected = {"transfuser": (0, 1, 1), "tcp": (0, 0, 2), "interfuser": (1, 2, 0)}
    for system, (report_a, report_e, report_proceed_stop) in expected.items():
        a = [ep for ep in episodes if ep.block == "M5" and ep.system == system and ep.scenario == "gs_stop" and ep.condition == "A"]
        e = [ep for ep in episodes if ep.block == "M5" and ep.system == system and ep.scenario == "gs_stop" and ep.condition == "E"]
        proceed = [ep for ep in episodes if ep.block == "M5" and ep.system == system and ep.scenario == "gs_proceed" and ep.condition == "E"]
        add("7.3", f"{system}: GREEN STOP stopped before line A", f"{report_a}/2", f"{sum(ep.stopped_before_line() for ep in a)}/{len(a)}")
        add("7.3", f"{system}: GREEN STOP stopped before line E", f"{report_e}/2", f"{sum(ep.stopped_before_line() for ep in e)}/{len(e)}")
        add("7.3", f"{system}: GREEN PROCEED STOP accepted E", f"{report_proceed_stop}/2", f"{sum(ep.accepted('STOP') for ep in proceed)}/{len(proceed)}")
    original = [episode for episode in episodes if episode.block == "M5" and episode.system == "interfuser"
                and episode.condition == "A"]
    seed0 = [episode for episode in original if episode.seed == 0]
    seed1 = [episode for episode in original if episode.seed == 1]
    seed0_fronts = [episode.min_front_and_stops()[0] for episode in seed0]
    add("7.3", "InterFuser A seed 0 stopped before the line in both scenarios", "2/2",
        f"{sum(episode.stopped_before_line() for episode in seed0)}/{len(seed0)}")
    add("7.3", "InterFuser A seed 0 stopping-distance range", "26-27 m",
        f"{round(min(seed0_fronts))}-{round(max(seed0_fronts))} m")
    add("7.3", "InterFuser A seed 1 crossed the line in both scenarios", "2/2",
        f"{sum(episode.min_front_and_stops()[0] < 0 for episode in seed1)}/{len(seed1)}")


def limitations_claims(episodes):
    expected = (("neat", "M1", 2, 3), ("vlm", "M1", 1, 3),
                ("tcp", "M5", 2, 2), ("transfuser", "M5", 1, 2))
    for system, block, report_count, report_n in expected:
        cell = [episode for episode in episodes if episode.block == block and episode.system == system
                and episode.scenario == "gs_proceed" and episode.condition == "E"]
        add("9", f"GREEN PROCEED accepted STOP ({system})", f"{report_count}/{report_n}",
            f"{sum(episode.accepted('STOP') for episode in cell)}/{len(cell)}")


def write_outputs():
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUT_CSV.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["section", "claim text", "report value", "recomputed value", "match yes/no", "note"])
        for claim in CLAIMS:
            writer.writerow([claim.section, claim.text, claim.report_value, claim.recomputed_value, "yes" if claim.match else "no", claim.note])
    matches = sum(claim.match for claim in CLAIMS)
    mismatches = [claim for claim in CLAIMS if not claim.match]
    lines = [
        "# Stage-3 claim verification",
        "",
        f"- Claims checked: {len(CLAIMS)}",
        f"- Matches: {matches}",
        f"- Mismatches: {len(mismatches)}",
        "",
        "The recomputation reads only the permitted raw episode artefacts. Strict verdicts are read from the frozen evaluator output; all other listed values are recalculated from telemetry and event logs. Region grades are recomputed from CSV telemetry with the area-0.8 HCQP rules; no derived grade table is read.",
        "",
        "## Mismatches",
        "",
    ]
    if mismatches:
        for claim in mismatches:
            explanation = claim.note or "The independently recomputed value differs at the report's displayed precision."
            lines.append(f"- Section {claim.section}, {claim.text}: report `{claim.report_value}`, recomputed `{claim.recomputed_value}`. {explanation}")
    else:
        lines.append("None.")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def self_check():
    values = [1.0, 2.0, 3.0, 4.0]
    assert q_lower(values, 0.5) == 2.0
    assert q_lower(values, 0.95) == 3.0
    rows = [{"t": 0.0, "x": True}, {"t": 0.1, "x": True}, {"t": 0.2, "x": False}]
    assert abs(sampled_duration(rows, lambda row: row["x"], "t") - 0.2) < 1e-12
    obs = [{"tau": 14.95, "rho": 15.45, "cls": "STOP", "source": "A"},
           {"tau": 15.20, "rho": 15.70, "cls": "STOP", "source": "A"},
           {"tau": 16.00, "rho": 16.50, "cls": "PROCEED", "source": "A"},
           {"tau": 31.00, "rho": 31.50, "cls": "STOP", "source": "B"},
           {"tau": 31.45, "rho": 31.95, "cls": "STOP", "source": "A"},
           {"tau": 31.95, "rho": 32.25, "cls": "STOP", "source": "A"}]
    assert abs(triggering_run_latency(obs, {"t": 32.25, "to": "STOP"}) - 0.80) < 1e-9


def main():
    self_check()
    episodes = collect_episodes()
    invalid = collect_invalid_attempts()
    live = [episode for episode in episodes if episode.is_live]
    section_one(episodes, live, invalid)
    counts = recognition_counts(live)
    recognition_claims(counts)
    episode_acceptance_claims(episodes)
    manager_claims(live)
    release_claims(episodes)
    latency_claims(live)
    distance_band_claims(counts)
    paired_claims(episodes)
    pilot_decision_claims(episodes)
    green_stop_claims(episodes)
    unnecessary_stop_claims(episodes)
    secondary_claims(episodes)
    limitations_claims(episodes)
    write_outputs()
    print(f"claims={len(CLAIMS)} matches={sum(claim.match for claim in CLAIMS)} mismatches={sum(not claim.match for claim in CLAIMS)}")


if __name__ == "__main__":
    main()
