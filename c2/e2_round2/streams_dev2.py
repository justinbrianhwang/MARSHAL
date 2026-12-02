"""DEV-2 empirical development-stream generator."""
from __future__ import annotations

import csv
import hashlib
import math
import random
from dataclasses import dataclass
from pathlib import Path

from manager_v2 import Observation
from schedules_v2 import true_signal

HERE = Path(__file__).resolve().parent
OBSERVATION_TABLE = HERE / "results_dev2" / "DEV2_observation_table.csv"
TRACKING_TABLE = HERE.parent / "e1_dev2" / "tracking_eval" / "tracking_episode_metrics.csv"
TRACKING_SUMMARY = HERE.parent / "e1_dev2" / "tracking_eval" / "tracking_summary.json"
VISIBILITY_TABLE = Path(
    r"F:\coding\Autonomous Vehicle\MARSHAL\MARSHAL_area_all\reports"
    r"\c2_e1_recognition_20261127\e1\E1_VISIBILITY.csv"
)
GRID = 0.25
ARM = "S8M"
MODELS = ("qwen25", "qwen3")
PERIODS = (0.5, 1.5)
PERSISTENCE = (0.0, 0.5, 0.9)
TABLE_VERSION = "E1-DEV2-v1"


def _read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


ROWS = [row for row in _read(OBSERVATION_TABLE)
        if row["table_version"] == TABLE_VERSION and row["arm"] == ARM]
if not ROWS:
    raise RuntimeError("the declared DEV-2 observation table is empty")

TRACKING = _read(TRACKING_TABLE)
TRACKING_EPISODES = len(TRACKING)
ID_SWITCH_EVENTS = sum(int(row["id_switches"]) for row in TRACKING)
ALIAS_EVENT_EPISODES = sum(int(row["alias_events"]) > 0 for row in TRACKING)
ID_SWITCH_RATE = ID_SWITCH_EVENTS / TRACKING_EPISODES
ALIAS_RATE = ALIAS_EVENT_EPISODES / TRACKING_EPISODES

LATENCIES = {
    model: [float(row["decision_latency_online_s"]) for row in ROWS
            if row["model"] == model and row["decision_latency_online_s"]]
    for model in MODELS
}
FAILURE_RATE = {
    model: sum(row["online_query_failed"] == "True" for row in ROWS if row["model"] == model)
    / sum(row["model"] == model for row in ROWS)
    for model in MODELS
}
ABSTENTION_RATE = {
    model: sum(row["predicted"] == "ABSTAIN" for row in ROWS if row["model"] == model)
    / sum(row["model"] == model for row in ROWS)
    for model in MODELS
}


def nearest_rank(values, probability):
    values = sorted(values)
    return values[max(0, math.ceil(probability * len(values)) - 1)]


LATENCY_P95 = {model: nearest_rank(LATENCIES[model], 0.95) for model in MODELS}
LATENCY_P99 = {model: nearest_rank(LATENCIES[model], 0.99) for model in MODELS}


def alpha_max(model, period):
    return round(LATENCY_P99[model] + period, 6)


def negative_binomial_n95(required, miss_rate):
    success = 1.0 - min(1.0, miss_rate)
    for trials in range(required, 1000):
        below = sum(math.comb(trials, k) * success ** k * (1.0 - success) ** (trials - k)
                    for k in range(required))
        if 1.0 - below >= 0.95:
            return trials
    raise ValueError("no finite N95 for the supplied miss rate")


R5_N95 = {
    model: negative_binomial_n95(2, FAILURE_RATE[model] + ABSTENTION_RATE[model])
    for model in MODELS
}


def r5_bound(model, period):
    return round(R5_N95[model] * period + LATENCY_P95[model] + GRID, 6)


def _profiles():
    profiles = {}
    for row in _read(VISIBILITY_TABLE):
        if row["partition"] != "H1" or not row["bbox_height_px"]:
            continue
        profiles.setdefault(row["episode_id"], []).append(
            (float(row["trace_time_s"]), float(row["bbox_height_px"])))
    for values in profiles.values():
        values.sort()
    return profiles


PROFILES = _profiles()


def development_seed(schedule, persistence, model, period, stream):
    label = (f"round2-DEV2-D-v1|{schedule}|{persistence:.1f}|{ARM}|{model}|"
             f"{period:.1f}|{stream}")
    return int.from_bytes(hashlib.sha256(label.encode("utf-8")).digest()[:16], "big")


def height_at(profile, t, period):
    samples = PROFILES[profile]
    index = min(len(samples) - 1, int(max(0.0, t) // period))
    return samples[index][1]


def height_band(height):
    if height is None:
        return "none"
    if height < 50:
        return "<50"
    if height < 100:
        return "50-100"
    if height < 200:
        return "100-200"
    return ">=200"


POOLS = {
    "<50": (("<50",), ("<50", "50-100"), ("<50", "50-100", "100-200", ">=200")),
    "50-100": (("50-100",), ("<50", "50-100"),
               ("<50", "50-100", "100-200"),
               ("<50", "50-100", "100-200", ">=200")),
    "100-200": (("100-200",), ("50-100", "100-200"),
                ("50-100", "100-200", ">=200"),
                ("<50", "50-100", "100-200", ">=200")),
    ">=200": ((">=200",), ("100-200", ">=200"),
              ("50-100", "100-200", ">=200"),
              ("<50", "50-100", "100-200", ">=200")),
    "none": (("none",), ("<50", "50-100", "100-200", ">=200", "none")),
}
TRUTH_PROXY = {"STOP": "STOP", "SLOW": "STOP", "PROCEED": "PROCEED",
               "NONE_SEEN": "NONE"}


def _cell(model, truth, band, previous):
    truth = TRUTH_PROXY.get(truth, truth)
    base = [row for row in ROWS if row["model"] == model and row["truth"] == truth]
    selected = []
    for bands in POOLS[band]:
        selected = [row for row in base if row["height_band"] in bands]
        if len(selected) >= 10 or bands == POOLS[band][-1]:
            break
    conditional = [row for row in selected if row["previous_state"] == previous]
    return conditional or selected or base


@dataclass(frozen=True)
class GeneratedStream:
    observations: tuple
    aliases: tuple
    seed: int


def generate_stream(schedule, persistence, model, period, stream):
    seed = development_seed(schedule["name"], persistence, model, period, stream)
    rng = random.Random(seed)
    observations, previous = [], {}
    switch_enabled = bool(schedule["switches"]) and rng.random() < ID_SWITCH_RATE
    alias_enabled = bool(schedule["aliases"]) and rng.random() < ALIAS_RATE
    query = 0
    while (t := round(query * period, 6)) < schedule["duration"] - 1e-9:
        occluded = any(start <= t < end for start, end in schedule["occlusions"])
        visible = [track for track in schedule["authorities"]
                   if true_signal(schedule, track, t) is not None and not occluded]
        if not visible:
            if occluded:
                latency = rng.choice(LATENCIES[model])
                observations.append(Observation(f"q{query}", None, "UNOBSERVED", t,
                                                round(t + latency, 6)))
            else:
                cell = _cell(model, "FALSE_AUTHORITY", "none", previous.get("D", "start"))
                chosen = rng.choice(cell)
                cls = chosen["e2_class"]
                previous["D"] = "error" if chosen["error"] == "True" else "correct"
                source = "D" if cls not in {"NO_AUTHORITY", "OTHER_TARGET", "UNOBSERVED"} else None
                observations.append(Observation(f"q{query}", source, cls, t,
                                                round(t + float(chosen["decision_latency_online_s"]), 6)))
        else:
            for track in visible:
                truth = true_signal(schedule, track, t)
                source = track
                if switch_enabled:
                    for old, switch_time, new in schedule["switches"]:
                        if old == track and t >= switch_time:
                            source = new
                state = previous.get(track, ("start", None, False))
                burst = any(start <= t < end for start, end in schedule["throttle_bursts"])
                failed = rng.random() < (0.9 if burst else FAILURE_RATE[model])
                latency = rng.choice(LATENCIES[model])
                if failed:
                    cls, is_error = "UNOBSERVED", True
                elif state[2] and state[1] is not None and rng.random() < persistence:
                    cls, is_error = state[1], True
                else:
                    band = height_band(height_at(schedule["profile"], t, period))
                    chosen = rng.choice(_cell(model, truth, band, state[0]))
                    cls, is_error = chosen["e2_class"], chosen["error"] == "True"
                    latency = float(chosen["decision_latency_online_s"])
                previous[track] = ("error" if is_error else "correct",
                                   cls if is_error and cls != "UNOBSERVED" else None,
                                   is_error and cls != "UNOBSERVED")
                obs_source = None if cls in {"NO_AUTHORITY", "OTHER_TARGET", "UNOBSERVED"} else source
                observations.append(Observation(
                    f"q{query}_{track}", obs_source, cls, t, round(t + latency, 6),
                    zone_id=schedule["zones"].get(track, "ego"),
                    association_confidence=schedule["zone_confidence"].get(track, 1.0)))
        query += 1
    aliases = tuple(schedule["aliases"]) if alias_enabled else ()
    return GeneratedStream(tuple(observations), aliases, seed)


def deterministic_stream(schedule, period, model="qwen25", stream=0, random_latency=False):
    rng = random.Random(development_seed(schedule["name"] + "-e0", 0.0, model, period, stream))
    observations, query = [], 0
    while (t := round(query * period, 6)) < schedule["duration"] - 1e-9:
        visible = [track for track in schedule["authorities"]
                   if true_signal(schedule, track, t) is not None]
        latency = rng.choice(LATENCIES[model]) if random_latency else 0.0
        if not visible:
            observations.append(Observation(f"d{query}", None, schedule["no_authority"], t,
                                            round(t + latency, 6)))
        for track in visible:
            cls = true_signal(schedule, track, t)
            observations.append(Observation(
                f"d{query}_{track}", track, cls, t, round(t + latency, 6),
                zone_id=schedule["zones"].get(track, "ego"),
                association_confidence=schedule["zone_confidence"].get(track, 1.0)))
        query += 1
    return GeneratedStream(tuple(observations), tuple(schedule["aliases"]),
                           development_seed(schedule["name"] + "-e0", 0.0,
                                            model, period, stream))
