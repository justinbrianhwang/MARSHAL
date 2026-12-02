"""Tune a source-agnostic majority-window rule on dev streams and score it on test streams."""
from __future__ import annotations

import csv
import sys
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS = HERE.parents[3]
P2 = WS / "c2_stage4" / "postaudit" / "p2"
sys.path.insert(0, str(P2))

import decision_eval as de  # noqa: E402
import decision_replay as dr  # noqa: E402


class MajorityWindow:
    """Use the strict majority of the last W directive/PROCEED readings; hold STOP through gaps."""

    def __init__(self, window: int, slow_timeout: float | None):
        self.window = deque(maxlen=window)
        self.quorum = window // 2 + 1
        self.slow_timeout = slow_timeout
        self.constraint = None
        self.last_support = None

    def step(self, t, arrivals):
        for reading in arrivals:
            cls = reading["cls"]
            if cls not in (*dr.DIRECTIVES, "PROCEED"):
                continue
            self.window.append(cls)
            counts = {value: self.window.count(value) for value in (*dr.DIRECTIVES, "PROCEED")}
            winner = max(counts, key=counts.get)
            if counts[winner] >= self.quorum:
                self.constraint = None if winner == "PROCEED" else winner
            if cls == self.constraint:
                self.last_support = t
        if (self.slow_timeout is not None and self.constraint not in (None, "STOP")
                and self.last_support is not None and t - self.last_support > self.slow_timeout):
            self.constraint = None
        return self.constraint


def replay(stream, window, timeout):
    rule = MajorityWindow(window, timeout)
    out, i = [], 0
    observations = stream["obs"]
    for t in stream["ticks"]:
        arrivals = []
        while i < len(observations) and observations[i]["rho"] <= t + 1e-9:
            arrivals.append(observations[i])
            i += 1
        out.append(rule.step(round(t, 4), arrivals))
    return out


def evaluate(episodes, streams, window, timeout):
    rows = []
    for episode in episodes:
        states = replay(streams[episode], window, timeout)
        rows.append(dict(episode=episode.name, arm=episode.parent.name, run=episode.parent.parent.name,
                         rule=f"MW:{window},{timeout}", **de.score(episode, states)))
    return rows


def write(path, rows):
    keys = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def main():
    dev_episodes = de.episodes(de.SETS["dev"])
    test_episodes = de.episodes(de.SETS["test"])
    streams = {episode: dr.load_stream(episode) for episode in dev_episodes + test_episodes}
    candidates = []
    for window in (3, 5, 7, 9, 11):
        for timeout in (0.5, 1.0, 2.0, 3.0, 4.0, 6.0, None):
            rows = evaluate(dev_episodes, streams, window, timeout)
            result = de.summary(rows, rows[0]["rule"])
            candidates.append((result, window, timeout))
    candidates.sort(key=lambda item: (item[0]["errors"], item[0]["constrained_ticks"],
                                      item[0]["median_accept_latency_s"] or 99, item[1],
                                      float("inf") if item[2] is None else item[2]))
    grid = [dict(result, window=window, slow_timeout=timeout) for result, window, timeout in candidates]
    write(HERE / "majority_dev_grid.csv", grid)
    selected, window, timeout = candidates[0]
    test_rows = evaluate(test_episodes, streams, window, timeout)
    test_summary = de.summary(test_rows, test_rows[0]["rule"])
    write(HERE / "majority_test_episodes.csv", test_rows)
    write(HERE / "majority_test_summary.csv", [test_summary])
    print("selected on dev:", selected, "window=", window, "slow_timeout=", timeout)
    print("test:", test_summary)


if __name__ == "__main__":
    main()
