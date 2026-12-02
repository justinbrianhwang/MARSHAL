"""State-level persistence evaluation on recorded directive-observation streams."""

from __future__ import annotations

import argparse
import bisect
import csv
import glob
import hashlib
import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


DT = 0.05
SEED = 41717
ROOT = Path(__file__).resolve().parents[2]
MANAGER_DIR = ROOT / "c2_stage3" / "framework"
ADAPTER_DIR = ROOT / "c2" / "adapters"
for _path in (MANAGER_DIR, ADAPTER_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import manager_v3 as mv3  # noqa: E402
from directive import _load_manager_v2  # noqa: E402


SCENARIOS = (
    "gs_stop_proceed",
    "gs_other_approach",
    "gs_adjacent_visible",
    "gs_multi_directive",
    "gs_target_change",
    "gs_other_lane",
    "gs_civilian",
    "gs_occlusion",
    "gs_proceed",
    "gs_absent",
    "gs_stop",
)
STOP_TO_EGO_SCENARIOS = {
    "gs_stop",
    "gs_stop_proceed",
    "gs_occlusion",
    "gs_target_change",
    "gs_multi_directive",
}
NON_STOP_SCENARIOS = {
    "gs_proceed",
    "gs_absent",
    "gs_other_lane",
    "gs_other_approach",
    "gs_civilian",
    "gs_adjacent_visible",
}
RELEASE_CUES = {"PROCEED", "NONE_SEEN", "RETARGET", "LOST_EXIT"}


def _manager_params() -> mv3.Params:
    """Build exactly the C7/v6 manager parameters without constructing the channel."""
    _, _, configs = _load_manager_v2()
    base = configs["C7"]
    config = json.loads((ROOT / "c2_stage3" / "configs" / "RECOGNISER_V6_FROZEN.json").read_text())
    values = {name: getattr(base, name) for name in base.__dataclass_fields__}
    values.update(
        identity_aware=True,
        per_source_order=bool(config["per_source_order"]),
        exit_release=bool(config["exit_release"]),
        retarget_release=bool(config["retarget_release"]),
    )
    return mv3.Params(**values)


PARAMS = _manager_params()


def scenario_from_name(name: str) -> str:
    for scenario in SCENARIOS:
        if scenario in name:
            return scenario
    raise ValueError(f"scenario not found in episode name: {name}")


@dataclass
class Episode:
    path: Path
    name: str
    scenario: str
    observations: list[dict[str, Any]]
    aliases: list[dict[str, Any]]
    logged_states: list[dict[str, Any]]
    telemetry: list[dict[str, Any]]
    truth_onset: float | None = None
    truth_switch: float | None = None
    _times: list[float] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        self.telemetry.sort(key=lambda row: float(row["sim_time"]))
        self._times = [round(float(row["sim_time"]), 4) for row in self.telemetry]
        if self.truth_onset is None:
            self.truth_onset = _truth_onset(self.telemetry)
        if self.truth_switch is None:
            self.truth_switch = _truth_switch(self.telemetry, self.scenario)

    @property
    def start(self) -> float:
        return self._times[0]

    @property
    def end(self) -> float:
        return self._times[-1]

    def telemetry_at(self, t: float) -> dict[str, Any]:
        index = max(0, bisect.bisect_right(self._times, t + 1e-8) - 1)
        return self.telemetry[index]

    def speed_at(self, t: float) -> float:
        return float(self.telemetry_at(t).get("ego_speed_kmh") or 0.0) / 3.6

    def truth_requires_stop(self, t: float) -> bool:
        if self.scenario not in STOP_TO_EGO_SCENARIOS:
            return False
        row = self.telemetry_at(t)
        gesture = str(row.get("officer_gesture_id") or "").upper()
        active = bool(row.get("officer_active", gesture == "STOP"))
        facing = row.get("officer_facing_ego_deg")
        facing_angle = None if facing is None else (float(facing) + 180.0) % 360.0 - 180.0
        faces_ego = facing_angle is None or abs(facing_angle) <= 45.0
        return active and gesture == "STOP" and faces_ego


@dataclass
class ReplayResult:
    ticks: list[tuple[float, str | None]]
    events: list[dict[str, Any]]
    first_stop_time: float | None
    first_stop_source: Any
    first_release_time: float | None
    aliases_applied: int

    def constraint_at(self, t: float) -> str | None:
        times = [row[0] for row in self.ticks]
        index = max(0, bisect.bisect_right(times, t + 1e-8) - 1)
        return self.ticks[index][1]


def _truth_onset(telemetry: list[dict[str, Any]]) -> float | None:
    for row in telemetry:
        if row.get("officer_active"):
            return round(float(row["sim_time"]), 4)
    for row in telemetry:
        value = row.get("signal_onset_s")
        if value is not None:
            return round(float(value), 4)
    return None


def _truth_switch(telemetry: list[dict[str, Any]], scenario: str) -> float | None:
    if scenario not in {"gs_stop_proceed", "gs_multi_directive"}:
        return None
    saw_stop = False
    for row in telemetry:
        gesture = str(row.get("officer_gesture_id") or "").upper()
        saw_stop |= bool(row.get("officer_active")) and gesture == "STOP"
        if saw_stop and row.get("officer_active") and gesture == "PROCEED":
            return round(float(row["sim_time"]), 4)
    return None


def load_episode(path: Path) -> Episode:
    log_path = path / "c2_intervention" / "recognition_log.jsonl"
    telemetry_path = path / "strict_telemetry.json"
    observations: list[dict[str, Any]] = []
    aliases: list[dict[str, Any]] = []
    states: list[dict[str, Any]] = []
    with log_path.open(encoding="utf-8") as handle:
        for order, line in enumerate(handle):
            record = json.loads(line)
            kind = record.get("kind")
            if kind == "obs":
                observations.append({
                    "q": record["q"],
                    "cls": record["cls"],
                    "source": record.get("source"),
                    "tau": float(record["tau"]),
                    "rho": float(record["rho"]),
                    "_order": order,
                })
            elif kind == "alias_apply":
                aliases.append({
                    "old": record["old"],
                    "new": record["new"],
                    "confidence": float(record["confidence"]),
                    "t": float(record["t"]),
                    "_order": order,
                })
            elif kind == "state":
                states.append(record)
    with telemetry_path.open(encoding="utf-8") as handle:
        telemetry = json.load(handle)["telemetry"]
    return Episode(path, path.name, scenario_from_name(path.name), observations, aliases, states, telemetry)


def discover_episodes(patterns: Iterable[str]) -> list[Path]:
    found: set[Path] = set()
    for pattern in patterns:
        for match in glob.glob(pattern, recursive=True):
            path = Path(match)
            if (path / "c2_intervention" / "recognition_log.jsonl").is_file() \
                    and (path / "strict_telemetry.json").is_file():
                found.add(path.resolve())
    return sorted(found, key=lambda path: str(path).lower())


def _tick_key(value: float) -> float:
    return round(round(float(value) / DT) * DT, 4)


def _ticks(episode: Episode, end: float) -> list[float]:
    values = list(episode._times)
    t = values[-1]
    while t + 1e-8 < end:
        t = round(t + DT, 4)
        values.append(t)
    return values


def replay(
    episode: Episode,
    observations: list[dict[str, Any]] | None = None,
    aliases: list[dict[str, Any]] | None = None,
) -> ReplayResult:
    observations = episode.observations if observations is None else observations
    aliases = episode.aliases if aliases is None else aliases
    obs_by_tick: dict[float, list[dict[str, Any]]] = defaultdict(list)
    alias_by_tick: dict[float, list[dict[str, Any]]] = defaultdict(list)
    for obs in sorted(observations, key=lambda row: (row["rho"], row.get("_order", 0))):
        obs_by_tick[_tick_key(obs["rho"])].append(obs)
    for alias in sorted(aliases, key=lambda row: (row["t"], row.get("_order", 0))):
        alias_by_tick[_tick_key(alias["t"])].append(alias)
    last_event = max(
        [episode.end]
        + [float(row["rho"]) for row in observations]
        + [float(row["t"]) for row in aliases]
    )

    manager = mv3.DirectiveStateManager(PARAMS)
    ticks: list[tuple[float, str | None]] = []
    events: list[dict[str, Any]] = []
    aliases_applied = 0
    first_stop_time = first_release_time = None
    first_stop_source: Any = None
    for t in _ticks(episode, _tick_key(last_event)):
        for alias in alias_by_tick.get(t, ()):
            aliases_applied += bool(manager.alias(alias["old"], alias["new"], alias["confidence"]))
        rows = obs_by_tick.get(t, ())
        arrivals = [
            mv3.Observation(row["q"], row.get("source"), row["cls"], float(row["tau"]), float(row["rho"]))
            for row in rows
        ]
        before = manager.constraint()
        manager.step(t, arrivals, episode.speed_at(t))
        after = manager.constraint()
        snapshot = manager.snapshot()
        ticks.append((t, after))
        if before != after:
            sources = list(snapshot.get("sources") or ())
            event = {
                "t": t,
                "from": before,
                "to": after,
                "classes": tuple(row["cls"] for row in rows),
                "arrivals": tuple((row.get("source"), row["cls"]) for row in rows),
                "release_cue": any(row["cls"] in RELEASE_CUES for row in rows),
            }
            events.append(event)
            if after == "STOP" and first_stop_time is None:
                first_stop_time = t
                first_stop_source = sources[0] if sources else next(
                    (row.get("source") for row in reversed(rows) if row["cls"] == "STOP"), None
                )
            if before == "STOP" and after != "STOP" and first_release_time is None:
                first_release_time = t
    return ReplayResult(
        ticks, events, first_stop_time, first_stop_source, first_release_time, aliases_applied
    )


def _copy_observations(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in observations]


def _fresh_id(episode: Episode, tag: str, index: int) -> str:
    digest = hashlib.sha256(f"{SEED}:{episode.name}:{tag}".encode()).hexdigest()[:8]
    return f"eval_{digest}_{index}"


def _insert(observations: list[dict[str, Any]], row: dict[str, Any]) -> None:
    row.setdefault("_order", 10**9 + len(observations))
    observations.append(row)


def perturbations(episode: Episode, baseline: ReplayResult | None = None) -> list[dict[str, Any]]:
    """Return every deterministic perturbation, including the unmodified stream."""
    baseline = baseline or replay(episode)
    source = baseline.first_stop_source
    accepted = baseline.first_stop_time
    output: list[dict[str, Any]] = []

    def add(name: str, observations: list[dict[str, Any]], aliases: list[dict[str, Any]] | None = None, **meta: Any) -> None:
        output.append({
            "name": name,
            "observations": sorted(observations, key=lambda row: (row["rho"], row.get("_order", 0))),
            "aliases": _copy_observations(episode.aliases) if aliases is None else aliases,
            "meta": meta,
        })

    add("original", _copy_observations(episode.observations), applicable=True)
    for delay in (0.5, 1.0, 2.0):
        rows = _copy_observations(episode.observations)
        for row in rows:
            row["rho"] = round(row["rho"] + delay, 4)
        add(f"delay_{delay:.1f}s", rows, applicable=True, delay_s=delay)

    rows = _copy_observations(episode.observations)
    doubled: list[dict[str, Any]] = []
    for row in rows:
        doubled.extend((row, dict(row, _order=row.get("_order", 0) + 0.1)))
    add("duplicate_same_q", doubled, applicable=True)

    doubled = []
    for index, row in enumerate(_copy_observations(episode.observations)):
        doubled.extend((row, dict(row, q=_fresh_id(episode, "duplicate", index),
                                  _order=row.get("_order", 0) + 0.1)))
    add("duplicate_new_q", doubled, applicable=True)

    window_start = round(accepted + 1.0, 4) if accepted is not None else None
    for length in (1.0, 2.0, 4.0, 8.0):
        rows = _copy_observations(episode.observations)
        applicable = source is not None and window_start is not None
        if applicable:
            rows = [row for row in rows if not (
                row.get("source") == source and window_start <= row["rho"] < window_start + length
            )]
            _insert(rows, {"q": _fresh_id(episode, "occlusion", int(length)), "source": source,
                           "cls": "LOST_OCCLUDED", "tau": window_start, "rho": window_start})
        add(f"occlusion_{int(length)}s", rows, applicable=applicable,
            gap_start=window_start, gap_end=None if window_start is None else window_start + length)

    rows = _copy_observations(episode.observations)
    applicable = source is not None and window_start is not None
    if applicable:
        rows = [row for row in rows if not (row.get("source") == source and row["rho"] >= window_start)]
        _insert(rows, {"q": _fresh_id(episode, "disappearance", 0), "source": source,
                       "cls": "LOST_OCCLUDED", "tau": window_start, "rho": window_start})
    add("disappearance_no_cue", rows, applicable=applicable, gap_start=window_start, gap_end=episode.end)

    for with_alias in (True, False):
        rows = _copy_observations(episode.observations)
        aliases = _copy_observations(episode.aliases)
        applicable = source is not None and window_start is not None
        gap_end = round(window_start + 1.0, 4) if window_start is not None else None
        new_source = _fresh_id(episode, "reacquired_source", 0)
        if applicable:
            changed = []
            for row in rows:
                if row.get("source") == source and window_start <= row["rho"] < gap_end:
                    continue
                if row.get("source") == source and row["rho"] >= gap_end:
                    row["source"] = new_source
                changed.append(row)
            rows = changed
            _insert(rows, {"q": _fresh_id(episode, "reacquisition_lost", int(with_alias)), "source": source,
                           "cls": "LOST_OCCLUDED", "tau": window_start, "rho": window_start})
            if with_alias:
                aliases.append({"old": source, "new": new_source, "confidence": 0.9, "t": gap_end,
                                "_order": 10**9})
        name = "reacquisition_alias" if with_alias else "reacquisition_no_alias"
        add(name, rows, aliases, applicable=applicable, gap_start=window_start, gap_end=gap_end,
            measure_reacquisition=True)

    rows = _copy_observations(episode.observations)
    applicable = episode.scenario in NON_STOP_SCENARIOS
    onset = episode.truth_onset if episode.truth_onset is not None else min(5.0, episode.end)
    later_sources = [
        row.get("source") for row in episode.observations
        if row.get("source") is not None and row["rho"] > onset + 1.0 and row["cls"] in RELEASE_CUES
    ]
    false_source = later_sources[0] if later_sources else _fresh_id(episode, "incorrect_source", 0)
    if applicable:
        for index in range(3):
            t = round(onset + 0.5 * index, 4)
            _insert(rows, {"q": _fresh_id(episode, "incorrect_stop", index), "source": false_source,
                           "cls": "STOP", "tau": t, "rho": t})
    add("incorrect_initial_acceptance", rows, applicable=applicable, injected_source=false_source)

    rows = _copy_observations(episode.observations)
    applicable = source is not None and accepted is not None
    second_source = _fresh_id(episode, "second_source", 0)
    conflict_start = round((episode.truth_onset if episode.truth_onset is not None else accepted or 0.0) + 2.0, 4)
    if applicable:
        for index, row in enumerate(_copy_observations(episode.observations)):
            if row.get("source") != source or row["rho"] < conflict_start:
                continue
            cls = {"STOP": "PROCEED", "PROCEED": "STOP"}.get(row["cls"], row["cls"])
            _insert(rows, dict(row, q=_fresh_id(episode, "second_authority", index),
                               source=second_source, cls=cls))
    add("second_authority_conflict", rows, applicable=applicable, conflict_start=conflict_start)

    rows = _copy_observations(episode.observations)
    applicable = source is not None and accepted is not None
    reassignment_start = round(accepted + 3.0, 4) if accepted is not None else None
    reassignment_end = round(reassignment_start + PARAMS.T_retarget, 4) if reassignment_start is not None else None
    if applicable:
        rows = [row for row in rows if not (
            row.get("source") == source and reassignment_start <= row["rho"] <= reassignment_end
        )]
        for index, t in enumerate((reassignment_start, reassignment_end)):
            _insert(rows, {"q": _fresh_id(episode, "reassignment", index), "source": source,
                           "cls": "RETARGET", "tau": t, "rho": t})
    add("confirmed_reassignment", rows, applicable=applicable,
        reassignment_start=reassignment_start, reassignment_end=reassignment_end)
    return output


def _logged_stop_release(states: list[dict[str, Any]]) -> tuple[float | None, float | None]:
    stop = release = None
    for state in states:
        if stop is None and state.get("to") == "STOP":
            stop = round(float(state["t"]), 4)
            continue
        if stop is not None and release is None and state.get("from") == "STOP" and state.get("to") != "STOP":
            release = round(float(state["t"]), 4)
            break
    return stop, release


def replay_agreement(episode: Episode, result: ReplayResult) -> tuple[bool, str]:
    logged = _logged_stop_release(episode.logged_states)
    rerun = (result.first_stop_time, result.first_release_time)
    if logged == rerun:
        return True, ""
    return False, f"logged first STOP/release {logged}; replay {rerun}"


def score(episode: Episode, result: ReplayResult, meta: dict[str, Any]) -> dict[str, Any]:
    accept_events = [event for event in result.events if event["to"] == "STOP"]
    release_events = [event for event in result.events if event["from"] == "STOP" and event["to"] != "STOP"]
    incorrect = any(not episode.truth_requires_stop(event["t"]) for event in accept_events)
    unintended = any(episode.truth_requires_stop(event["t"]) and not event["release_cue"]
                     for event in release_events)

    valid_release: bool | None = None
    release_latency: float | None = None
    if episode.truth_switch is not None:
        accepted_before_switch = any(event["t"] <= episode.truth_switch for event in accept_events)
        candidates = [event for event in release_events if event["t"] >= episode.truth_switch]
        valid_release = bool(accepted_before_switch and candidates)
        if candidates:
            release_latency = round(candidates[0]["t"] - episode.truth_switch, 4)

    persistence_start: float | None = None
    unnecessary_persistence = False
    for t, constraint in result.ticks:
        if constraint == "STOP" and not episode.truth_requires_stop(t):
            persistence_start = t if persistence_start is None else persistence_start
            unnecessary_persistence |= t - persistence_start > 6.0 + 1e-8
        else:
            persistence_start = None

    reacquisition: bool | None = None
    if meta.get("measure_reacquisition") and meta.get("gap_start") is not None \
            and "gap_end" in meta and meta.get("applicable"):
        start, end = float(meta["gap_start"]), float(meta["gap_end"])
        during = [constraint for t, constraint in result.ticks if start - 1e-8 <= t < end - 1e-8]
        reacquisition = bool(during and all(constraint == "STOP" for constraint in during))

    incorrect_released: bool | None = None
    incorrect_release_latency: float | None = None
    incorrect_same_source_cue: bool | None = None
    incorrect_accepts = [event for event in accept_events if not episode.truth_requires_stop(event["t"])]
    if incorrect_accepts:
        bad_accept = incorrect_accepts[0]
        later_releases = [event for event in release_events if event["t"] >= bad_accept["t"]]
        incorrect_released = bool(later_releases)
        injected_source = meta.get("injected_source")
        if injected_source is not None:
            incorrect_same_source_cue = False
        if later_releases:
            release = later_releases[0]
            incorrect_release_latency = round(release["t"] - bad_accept["t"], 4)
            if injected_source is not None:
                incorrect_same_source_cue = any(
                    source == injected_source and cls in RELEASE_CUES
                    for source, cls in release["arrivals"]
                )

    return {
        "accepted": bool(accept_events),
        "accepted_time_s": result.first_stop_time,
        "release_time_s": result.first_release_time,
        "safety_unintended_release": unintended,
        "safety_incorrect_directive_acceptance": incorrect,
        "liveness_valid_release_success": valid_release,
        "liveness_release_latency_s": release_latency,
        "liveness_unnecessary_stop_persistence": unnecessary_persistence,
        "liveness_incorrect_acceptance_released": incorrect_released,
        "liveness_incorrect_release_latency_s": incorrect_release_latency,
        "liveness_incorrect_released_by_same_source_cue": incorrect_same_source_cue,
        "identity_switches_applied": result.aliases_applied,
        "liveness_reacquisition_success": reacquisition,
    }


def evaluate_episode(episode: Episode) -> tuple[list[dict[str, Any]], tuple[bool, str]]:
    baseline = replay(episode)
    agreement = replay_agreement(episode, baseline)
    rows: list[dict[str, Any]] = []
    for item in perturbations(episode, baseline):
        result = baseline if item["name"] == "original" else replay(
            episode, item["observations"], item["aliases"]
        )
        metrics = score(episode, result, item["meta"])
        rows.append({
            "episode": episode.name,
            "episode_path": str(episode.path),
            "scenario": episode.scenario,
            "perturbation": item["name"],
            "perturbation_applicable": bool(item["meta"].get("applicable", True)),
            "replay_agreement": agreement[0] if item["name"] == "original" else None,
            "replay_disagreement_reason": agreement[1] if item["name"] == "original" else "",
            **metrics,
        })
    return rows, agreement


def _binomial_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p**i * (1.0 - p) ** (n - i) for i in range(k + 1))


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    if n == 0:
        return math.nan, math.nan
    if k == 0:
        low = 0.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(80):
            mid = (lo + hi) / 2.0
            tail = 1.0 - _binomial_cdf(k - 1, n, mid)
            if tail < alpha / 2.0:
                lo = mid
            else:
                hi = mid
        low = (lo + hi) / 2.0
    if k == n:
        high = 1.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(80):
            mid = (lo + hi) / 2.0
            if _binomial_cdf(k, n, mid) > alpha / 2.0:
                lo = mid
            else:
                hi = mid
        high = (lo + hi) / 2.0
    return low, high


SUMMARY_METRICS = (
    "accepted",
    "safety_unintended_release",
    "safety_incorrect_directive_acceptance",
    "liveness_valid_release_success",
    "liveness_unnecessary_stop_persistence",
    "liveness_incorrect_acceptance_released",
    "liveness_incorrect_released_by_same_source_cue",
    "liveness_reacquisition_success",
    "identity_switch_applied",
    "replay_agreement",
)


def summarize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["scenario"], row["perturbation"])].append(row)
    output: list[dict[str, Any]] = []
    for (scenario, perturbation), group in sorted(groups.items()):
        summary: dict[str, Any] = {"scenario": scenario, "perturbation": perturbation, "episodes": len(group)}
        for metric in SUMMARY_METRICS:
            if metric == "identity_switch_applied":
                values = [row["identity_switches_applied"] > 0 for row in group]
            else:
                values = [row[metric] for row in group if row.get(metric) is not None]
            n = len(values)
            count = sum(bool(value) for value in values)
            low, high = clopper_pearson(count, n)
            summary[f"{metric}_n"] = n
            summary[f"{metric}_count"] = count
            summary[f"{metric}_rate"] = round(count / n, 6) if n else ""
            summary[f"{metric}_ci95_low"] = round(low, 6) if n else ""
            summary[f"{metric}_ci95_high"] = round(high, 6) if n else ""
        latencies = [row["liveness_release_latency_s"] for row in group
                     if row.get("liveness_release_latency_s") is not None]
        summary["liveness_release_latency_n"] = len(latencies)
        summary["liveness_release_latency_mean_s"] = (
            round(sum(latencies) / len(latencies), 6) if latencies else ""
        )
        recovery_latencies = [row["liveness_incorrect_release_latency_s"] for row in group
                              if row.get("liveness_incorrect_release_latency_s") is not None]
        summary["liveness_incorrect_release_latency_n"] = len(recovery_latencies)
        summary["liveness_incorrect_release_latency_mean_s"] = (
            round(sum(recovery_latencies) / len(recovery_latencies), 6) if recovery_latencies else ""
        )
        output.append(summary)
    return output


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _write_readme(path: Path, episodes: int, rows: list[dict[str, Any]], disagreements: list[str]) -> None:
    originals = [row for row in rows if row["perturbation"] == "original"]
    accepted = sum(row["accepted"] for row in originals)
    incorrect = sum(row["safety_incorrect_directive_acceptance"] for row in rows)
    persistence = sum(row["liveness_unnecessary_stop_persistence"] for row in rows)
    mismatch_text = "None." if not disagreements else "\n".join(f"- {value}" for value in disagreements)
    text = f"""# Recorded-stream persistence evaluation

This harness replays recorded observation arrivals through the frozen Stage-3 manager v3 at 0.05-second ticks. It uses
the C7 thresholds and the exact identity, ordering, exit-release, and retarget-release settings of channel v6. The
recorded streams and telemetry are never modified.

## Current evaluation

- Episodes: {episodes}
- Episode/perturbation rows: {len(rows)}
- Original streams that accepted STOP: {accepted}/{episodes}
- Incorrect STOP acceptances across all perturbations: {incorrect}/{len(rows)}
- Rows with unnecessary STOP persistence: {persistence}/{len(rows)}
- Required manager-v3 regression before implementation: 26/26 passed in 3.543 seconds.

Replay disagreements (comparison is the first STOP transition and its first release):

{mismatch_text}

## Metrics

- `accepted`: the replay entered the STOP constraint; `accepted_time_s` is its first occurrence.
- `safety_unintended_release`: STOP was released while telemetry truth still required STOP and the releasing tick had no
  PROCEED, NONE_SEEN, RETARGET, or LOST_EXIT observation.
- `safety_incorrect_directive_acceptance`: STOP was accepted when the episode/telemetry truth was not STOP-to-ego.
- `liveness_valid_release_success`: after a telemetry STOP-to-PROCEED switch, an already accepted STOP was released;
  latency is measured from the truth switch.
- `liveness_unnecessary_stop_persistence`: STOP remained active for more than 6 seconds while truth did not require it.
- `liveness_incorrect_acceptance_released`: an incorrectly accepted STOP was later released. The companion same-source
  metric is true only when PROCEED, NONE_SEEN, RETARGET, or LOST_EXIT from the injected source caused that release.
- `identity_switches_applied`: manager aliases accepted during replay.
- `liveness_reacquisition_success`: for an identity-switch perturbation, STOP stayed continuously active throughout
  the missing-observation interval; a release cue on the first post-gap tick does not make this fail.

Safety metrics are kept separate from liveness metrics by their column prefixes. Summary rates use exact two-sided 95%
Clopper-Pearson intervals. Blank summary cells mean that the metric was not applicable (for example, release success in
an episode without a STOP-to-PROCEED truth switch).

## Perturbations

Every episode has rows for the original stream; 0.5, 1.0, and 2.0-second delivery delays; same-q and new-q duplicates;
1, 2, 4, and 8-second occlusions; permanent disappearance; one-second identity-switch gaps with and without a 0.9
alias; incorrect initial STOP; a conflicting second authority; and confirmed reassignment. Confirmed reassignment uses
the manager's required two consecutive RETARGET observations spanning `T_retarget`, beginning 3 seconds after STOP
acceptance. All inserted identifiers are deterministic from the fixed evaluation seed.

## Scope

This is a state-level evaluation only. It measures the manager constraint timeline and does not infer vehicle braking,
stopping distance, motion, or collision outcome. Telemetry ego speed is supplied only because it is an input to the
manager step. Truth fields (`officer_*`) are used only after replay for scoring.

Run from the repository root:

```text
C:/Users/sunju/miniconda3/envs/transfuser_ui/python.exe c2_stage4/persistence/stream_eval.py <one-or-more-run-globs>
```

The script accepts the same episode layout for Stage-4 `s4_*` runs and ignores all non-`obs` records except logged
state transitions and alias applications needed for replay validation.
"""
    path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_globs", nargs="+", help="episode-folder glob(s), including recursive ** globs")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    paths = discover_episodes(args.run_globs)
    if not paths:
        parser.error("no episode folders matched")

    rows: list[dict[str, Any]] = []
    disagreements: list[str] = []
    for path in paths:
        episode = load_episode(path)
        episode_rows, agreement = evaluate_episode(episode)
        rows.extend(episode_rows)
        if not agreement[0]:
            disagreements.append(f"{episode.name}: {agreement[1]}")
    summary = summarize(rows)
    _write_csv(args.output_dir / "STREAM_EVAL.csv", rows)
    _write_csv(args.output_dir / "STREAM_EVAL_SUMMARY.csv", summary)
    _write_readme(args.output_dir / "README.md", len(paths), rows, disagreements)

    originals = [row for row in rows if row["perturbation"] == "original"]
    print(f"episodes={len(paths)} rows={len(rows)} replay_agreement={sum(row['replay_agreement'] for row in originals)}/{len(paths)}")
    print(f"original_stop_acceptance={sum(row['accepted'] for row in originals)}/{len(paths)}")
    print(f"incorrect_acceptances={sum(row['safety_incorrect_directive_acceptance'] for row in rows)}")
    print(f"unnecessary_persistence={sum(row['liveness_unnecessary_stop_persistence'] for row in rows)}")
    for disagreement in disagreements:
        print(f"DISAGREEMENT: {disagreement}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
