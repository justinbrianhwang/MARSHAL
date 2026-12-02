"""Empirical development-stream generator for the round-two replay."""
from __future__ import annotations

import csv
import hashlib
import math
import random
from dataclasses import dataclass
from pathlib import Path

from manager_v2 import Observation
from schedules_v2 import true_signal

INPUT_ROOT = Path(r"F:\coding\Autonomous Vehicle\MARSHAL\MARSHAL_area_all\reports\c2_e1_recognition_20261127")
OBSERVATION_TABLE = INPUT_ROOT / "results" / "H1_observation_table.csv"
LATENCY_TABLE = INPUT_ROOT / "results" / "LATENCY_RESOURCES.csv"
METRICS_TABLE = INPUT_ROOT / "results" / "H1_metrics.csv"
VISIBILITY_TABLE = INPUT_ROOT / "e1" / "E1_VISIBILITY.csv"
PERIOD = 1.5
GRID = 0.25
ARM = "S8"
MODELS = ("qwen25", "qwen3")
PERSISTENCE = (0.0, 0.5, 0.9)
TABLE_VERSION = "E1-H1-v1"


def _read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


_all_rows = _read(OBSERVATION_TABLE)
ROWS = [row for row in _all_rows if row["table_version"] == TABLE_VERSION and row["arm"] == ARM]
if not ROWS:
    raise RuntimeError("the declared empirical observation table is empty")

METRICS = {(row["arm"], row["model"]): row for row in _read(METRICS_TABLE)}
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


def nearest_rank(values, probability):
    values = sorted(values)
    return values[max(0, math.ceil(probability * len(values)) - 1)]


LATENCY_P95 = {model: nearest_rank(LATENCIES[model], 0.95) for model in MODELS}
LATENCY_P99 = {model: nearest_rank(LATENCIES[model], 0.99) for model in MODELS}
ALPHA_MAX = {model: round(LATENCY_P99[model] + PERIOD, 6) for model in MODELS}
ABSTENTION_RATE = {
    model: float(METRICS[(ARM, model)]["abstention_rate"]) for model in MODELS
}


def negative_binomial_n95(required, miss_rate):
    """Smallest number of trials giving at least `required` successes with 95% probability."""
    success = 1.0 - min(1.0, miss_rate)
    for n in range(required, 1000):
        below = sum(math.comb(n, k) * success ** k * (1.0 - success) ** (n - k)
                    for k in range(required))
        if 1.0 - below >= 0.95:
            return n
    raise ValueError("no finite N95 for the supplied miss rate")


R5_N95 = {
    model: negative_binomial_n95(2, FAILURE_RATE[model] + ABSTENTION_RATE[model])
    for model in MODELS
}
R5_BOUND = {
    model: round(R5_N95[model] * PERIOD + LATENCY_P95[model] + GRID, 6)
    for model in MODELS
}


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
if "A16" not in PROFILES or "A20" not in PROFILES:
    raise RuntimeError("required measured approach profiles are absent")


def development_seed(schedule, persistence, model, stream):
    """Disjoint development family D; configuration is excluded for paired replay."""
    label = f"round2-D-v1|{schedule}|{persistence:.1f}|{ARM}|{model}|{stream}"
    return int.from_bytes(hashlib.sha256(label.encode("utf-8")).digest()[:16], "big")


def height_at(profile, t):
    samples = PROFILES[profile]
    relative = max(0.0, t)
    index = min(len(samples) - 1, int(relative // PERIOD))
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


# Exact cells are used at n >= 10.  Otherwise these fixed adjacent pools are
# tried in order until ten frames are available.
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
    "none": (("none",),),
}

TRUTH_PROXY = {
    "STOP": "STOP",
    "SLOW": "STOP",
    "PROCEED": "PROCEED",
    "NONE_SEEN": "UNOBSERVABLE",
}
NORMALISE = {"NONE(unsupported role)": "NO_AUTHORITY"}


def _cell(model, truth, band, previous):
    truth = TRUTH_PROXY[truth]
    base = [row for row in ROWS if row["model"] == model and row["truth"] == truth
            and row["online_query_failed"] != "True"]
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


def generate_stream(schedule, persistence, model, stream):
    rng = random.Random(development_seed(schedule["name"], persistence, model, stream))
    observations, previous = [], {}
    query = 0
    t = 0.0
    while t < schedule["duration"] - 1e-9:
        occluded = any(start <= t < end for start, end in schedule["occlusions"])
        visible = [track for track in schedule["authorities"]
                   if true_signal(schedule, track, t) is not None and not occluded]
        if not visible:
            latency = rng.choice(LATENCIES[model])
            cls = "UNOBSERVED" if occluded else schedule["no_authority"]
            observations.append(Observation(f"q{query}", None, cls, t,
                                            round(t + latency, 6)))
        else:
            for track in visible:
                truth = true_signal(schedule, track, t)
                latency = rng.choice(LATENCIES[model])
                burst = any(start <= t < end for start, end in schedule["throttle_bursts"])
                failed = rng.random() < (0.9 if burst else FAILURE_RATE[model])
                source = track
                for old, switch_time, new in schedule["switches"]:
                    if old == track and t >= switch_time:
                        source = new
                state = previous.get(track, ("start", None, False))
                if failed:
                    cls, is_error = "UNOBSERVED", True
                elif state[2] and state[1] is not None and rng.random() < persistence:
                    cls, is_error = state[1], True
                else:
                    band = height_band(height_at(schedule["profile"], t))
                    cell = _cell(model, truth, band, state[0])
                    chosen = rng.choice(cell)
                    cls = NORMALISE.get(chosen["e2_class"], chosen["e2_class"])
                    is_error = chosen["error"] == "True"
                previous[track] = ("error" if is_error else "correct",
                                   cls if is_error and cls != "UNOBSERVED" else None,
                                   is_error and cls != "UNOBSERVED")
                if cls in {"NO_AUTHORITY", "OTHER_TARGET", "UNOBSERVED"}:
                    obs_source = None
                else:
                    obs_source = source
                base_track = track
                confidence = schedule["zone_confidence"].get(base_track, 1.0)
                zone = schedule["zones"].get(base_track, "ego")
                observations.append(Observation(f"q{query}_{track}", obs_source, cls, t,
                                                round(t + latency, 6), zone_id=zone,
                                                association_confidence=confidence))
        query += 1
        t = round(query * PERIOD, 6)
    return GeneratedStream(tuple(observations), tuple(schedule["aliases"]),
                           development_seed(schedule["name"], persistence, model, stream))


def deterministic_stream(schedule, model="qwen25", stream=0, random_latency=False):
    """Perfect-class stream used only for the pre-registered S13 regression."""
    rng = random.Random(development_seed(schedule["name"] + "-e0", 0.0, model, stream))
    observations, query, t = [], 0, 0.0
    while t < schedule["duration"] - 1e-9:
        visible = [track for track in schedule["authorities"]
                   if true_signal(schedule, track, t) is not None]
        latency = rng.choice(LATENCIES[model]) if random_latency else 0.0
        if not visible:
            observations.append(Observation(f"d{query}", None, schedule["no_authority"],
                                            t, round(t + latency, 6)))
        for track in visible:
            cls = true_signal(schedule, track, t)
            source = track
            for old, switch_time, new in schedule["switches"]:
                if old == track and t >= switch_time:
                    source = new
            confidence = schedule["zone_confidence"].get(track, 1.0)
            observations.append(Observation(f"d{query}_{track}", source, cls, t,
                                            round(t + latency, 6),
                                            zone_id=schedule["zones"].get(track, "ego"),
                                            association_confidence=confidence))
        query += 1
        t = round(query * PERIOD, 6)
    return GeneratedStream(tuple(observations), tuple(schedule["aliases"]),
                           development_seed(schedule["name"] + "-e0", 0.0, model, stream))

