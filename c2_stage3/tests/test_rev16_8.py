"""Targeted offline regressions for REV16 finding 8."""
from __future__ import annotations

import collections
import contextlib
import json
import queue
import shutil
import sys
import threading
import time
import types
import unittest
import uuid
import warnings
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "c2_stage3" / "framework"))
sys.path.insert(0, str(ROOT / "c2_stage3" / "analysis"))

import manager_v3
import metrics_s3
import recognition_channel_v6
import replay_channel


REPLY = json.dumps({
    "role": "police",
    "signal": "slow",
    "to_this_car": "yes",
    "facing": "toward_car",
})


@contextlib.contextmanager
def temporary_directory():
    path = Path(__file__).parent / ("tmp" + uuid.uuid4().hex)
    path.mkdir(mode=0o777)
    try:
        yield path
    finally:
        shutil.rmtree(path)


class FakeRuntime:
    def strip(self, crops):
        return crops

    def url_of(self, image, quality=85):
        return "data:,offline"


class FakePoseRunner:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def manager_params():
    theta = (("STOP", 1.0), ("SLOW", 1.0), ("DETOUR_LEFT", 1.0),
             ("DETOUR_RIGHT", 1.0), ("PROCEED", 1.0))
    return manager_v3.Params(theta=theta, identity_aware=True, per_source_order=True)


def live_channel():
    channel = recognition_channel_v6.ObservedDirectiveChannelV6.__new__(
        recognition_channel_v6.ObservedDirectiveChannelV6)
    channel.m = manager_v3.DirectiveStateManager(manager_params())
    channel._Obs = manager_v3.Observation
    channel.pace = False
    channel._t_wall0 = channel._t_sim0 = None
    channel._frame_q = queue.Queue(maxsize=1)
    channel._speed_log = collections.deque(maxlen=10)
    channel._lock = threading.Lock()
    channel._results = []
    channel._votes = {}
    channel._latest = {}
    channel._lost_events = []
    channel._aliases = []
    channel._pending = []
    channel._next_emit = 1000.0
    channel.period_s = 0.5
    channel._q = 0
    channel.last_class = None
    channel._precaution_src = set()
    channel._gesture_slow = set()
    channel._log_fh = None
    channel.n_offered = channel.n_replaced = 0
    return channel


def call_channel(client, ready):
    channel = recognition_channel_v6.ObservedDirectiveChannelV6.__new__(
        recognition_channel_v6.ObservedDirectiveChannelV6)
    channel._lock = threading.Lock()
    channel._call_cv = threading.Condition(channel._lock)
    channel._stop = threading.Event()
    channel._pending_calls = collections.OrderedDict()
    channel._results = []
    channel._rt = FakeRuntime()
    channel._s8 = types.SimpleNamespace(client=client)
    channel.variant = "SC2"
    channel.model = "offline"
    channel.retry_max = 0
    channel.retry_pause = 0.0
    channel.deadline = 6.0
    channel.max_tokens = 64
    channel.n_calls = channel.n_calls_ok = channel.n_calls_failed = 0
    channel.n_calls_expired = channel.n_429 = 0
    channel._log_fh = None
    channel._pending_calls[1] = {
        "id": 1, "tau": 0.0, "ready": ready, "crops": [object()],
        "img": object(), "box": (0, 0, 1, 1), "h": 1.0, "w_enq": 0.0,
    }
    return channel


class Rev16Finding8Tests(unittest.TestCase):
    def test_replay_precaution_matches_live_state(self):
        params = manager_params()
        records = [
            {"kind": "config", "manager_params": params.__dict__},
            {"kind": "obs", "q": 1, "source": "presence", "cls": "SLOW",
             "tau": 1.0, "rho": 1.0, "gesture_src": "vlm_precaution"},
            {"kind": "obs", "q": 2, "source": "pose", "cls": "SLOW",
             "tau": 2.0, "rho": 2.0, "gesture_src": "pose"},
        ]
        with temporary_directory() as tmp:
            stream = tmp / "recognition_log.jsonl"
            stream.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", ResourceWarning)
                replay = replay_channel.ReplayDirectiveChannel(
                    rcfg={"replay_from": str(stream), "pace_realtime": False})
            live = live_channel()

            live._precaution_src.add("presence")
            live._pending.append((1.0, "SLOW", "presence", 1.0, {}))
            live_presence = live.step(1.0, 5.0, {})
            replay_presence = replay.step(1.0, 5.0, {})
            self.assertTrue(live_presence["precaution"])
            self.assertEqual(replay_presence["precaution"], live_presence["precaution"])

            live._gesture_slow.add("pose")
            live._pending.append((2.0, "SLOW", "pose", 2.0, {}))
            live_pose = live.step(2.0, 5.0, {})
            replay_pose = replay.step(2.0, 5.0, {})
            self.assertFalse(live_pose["precaution"])
            self.assertEqual(replay_pose["precaution"], live_pose["precaution"])

    def test_metric_excludes_only_precaution_slow(self):
        ticks = [
            {"t": 1.0, "directive": {"constraint": "SLOW", "precaution": True}},
            {"t": 2.0, "directive": {"constraint": "SLOW", "precaution": False}},
        ]
        with temporary_directory() as episode:
            (episode / "c2_row.json").write_text(
                json.dumps({"scenario": "gs_proceed"}), encoding="utf-8")
            log_dir = episode / "c2_intervention"
            log_dir.mkdir()
            (log_dir / "intervention_log.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in ticks), encoding="utf-8")
            result = metrics_s3.add_stage3_metrics(episode, {})

        self.assertTrue(result["incorrect_directive_acceptance"])
        self.assertEqual(result["incorrect_directive_t"], 2.0)
        self.assertEqual(result["incorrect_directive_s"], 1.0)

    def test_close_bounds_an_in_flight_call(self):
        started = threading.Event()
        release = threading.Event()

        class BlockingClient:
            def call(self, *args, **kwargs):
                started.set()
                release.wait()
                return {"status": "ok", "content": REPLY}

        channel = call_channel(BlockingClient(), ready=0.0)
        channel.deadline = 0.05
        channel.n_offered = channel.n_replaced = channel.n_processed = channel.n_cancelled = 0
        channel._ts_off = channel._ts_off0 = channel._ts_off_5s = None
        channel._ts_off_changes = channel._ts_lag_frames = 0
        channel._ts_lag_max = 0.0
        channel._last_fresh = None
        channel._pose_rt = FakePoseRunner()
        channel.records = []
        channel._log = types.MethodType(lambda self, row: self.records.append(row), channel)
        worker = threading.Thread(target=channel._call_loop, daemon=True)
        channel._threads = [worker]
        worker.start()
        self.assertTrue(started.wait(1.0))

        then = time.perf_counter()
        try:
            channel.close()
            elapsed = time.perf_counter() - then
            self.assertLess(elapsed, 2.5)
            teardown = next(row for row in channel.records if row["kind"] == "teardown")
            self.assertEqual(teardown["threads_alive"], 1)
            self.assertTrue(channel._pose_rt.closed)
        finally:
            release.set()
            worker.join(timeout=1.0)
        self.assertFalse(worker.is_alive())

    def test_capture_to_result_deadline(self):
        def run(ready):
            clock = Clock()
            clock.now = 0.2

            class TimedClient:
                def call(self, *args, **kwargs):
                    clock.now += 0.4
                    channel._stop.set()
                    return {"status": "ok", "content": REPLY}

            channel = call_channel(TimedClient(), ready)
            with mock.patch.object(recognition_channel_v6.time, "perf_counter", clock):
                channel._call_loop()
            return channel

        expired = run(5.5)
        self.assertEqual(expired.n_calls_expired, 1)
        self.assertEqual(expired._results, [])

        delivered = run(5.3)
        self.assertEqual(delivered.n_calls_ok, 1)
        self.assertEqual(len(delivered._results), 1)


if __name__ == "__main__":
    unittest.main()
