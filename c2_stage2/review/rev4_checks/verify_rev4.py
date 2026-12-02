"""Read-only checks for the version-4 replay gate."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
LIVE = ROOT / "c2_stage2/recog/live_v4"
EXCLUDED = {"R04_STOP_HANDOVER", "R06_CIVILIAN_STOP", "R07_OTHER_LANE_STOP"}
CRITERIA = ("R1", "R2", "R2b", "R3", "R4", "R5", "R6")
AUTH = {"traffic_police_officer", "flagger"}


def rows(path: Path):
    return list(csv.DictReader(path.open(encoding="utf-8")))


def file_hash(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def verify_hashes():
    manifest = ROOT / "c2_stage2/recog/frozen/FROZEN_RECOGNISER_V4.md"
    plain, combined = [], []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\| `([^`]+)`(?: \(([^)]*)\))? \| ([0-9a-f]{64}) \|", line)
        if not m:
            continue
        rel, note, expected = m.groups()
        if any(x in Path(rel).name.lower() for x in ("api", "key", ".env")):
            raise RuntimeError(f"prohibited filename in manifest: {rel}")
        if rel.endswith("/*"):
            paths = sorted((ROOT / rel[:-2]).glob("*"), key=lambda p: p.name)
            hashes = [file_hash(p) for p in paths if p.is_file()]
            paths = [p for p in paths if p.is_file()]
            candidates = {}
            orders = {"path-order": list(zip(paths, hashes)), "hash-order": sorted(zip(paths, hashes), key=lambda x: x[1])}
            for order_name, items in orders.items():
                forms = {
                    "hash": [h for _, h in items],
                    "HASH": [h.upper() for _, h in items],
                    "raw-hash": [bytes.fromhex(h) for _, h in items],
                    "hash-name": [f"{h} {p.name}" for p, h in items],
                    "hash2-name": [f"{h}  {p.name}" for p, h in items],
                    "name-hash": [f"{p.name} {h}" for p, h in items],
                }
                for form_name, parts in forms.items():
                    for sep_name, sep in (("none", ""), ("lf", "\n"), ("crlf", "\r\n")):
                        for final in (False, True):
                            if form_name == "raw-hash":
                                if sep:
                                    continue
                                payload = b"".join(parts)
                            else:
                                payload = sep.join(parts).encode()
                                if final and sep:
                                    payload += sep.encode()
                            label = f"{order_name}/{form_name}/{sep_name}/final={final}"
                            candidates[label] = hashlib.sha256(payload).hexdigest()
                serializations = {
                    "repr-hashes": repr([h for _, h in items]),
                    "json-hashes": json.dumps([h for _, h in items]),
                    "json-hashes-compact": json.dumps([h for _, h in items], separators=(",", ":")),
                    "repr-name-hash-tuples": repr([(p.name, h) for p, h in items]),
                    "json-name-hash-tuples": json.dumps([(p.name, h) for p, h in items]),
                    "json-name-hash-dict": json.dumps({p.name: h for p, h in items}, sort_keys=True),
                }
                for form_name, payload in serializations.items():
                    candidates[f"{order_name}/{form_name}"] = hashlib.sha256(payload.encode()).hexdigest()
                for path_name, path_value in (
                    ("name", lambda p: p.name),
                    ("relative-posix", lambda p: p.relative_to(ROOT).as_posix()),
                    ("relative-windows", lambda p: str(p.relative_to(ROOT))),
                    ("absolute", lambda p: str(p.resolve())),
                ):
                    for pattern_name, pattern in (
                        ("hash-path", lambda p, h: f"{h} {path_value(p)}"),
                        ("hash2-path", lambda p, h: f"{h}  {path_value(p)}"),
                        ("hash-star-path", lambda p, h: f"{h} *{path_value(p)}"),
                        ("path-hash", lambda p, h: f"{path_value(p)} {h}"),
                        ("path-colon-hash", lambda p, h: f"{path_value(p)}:{h}"),
                    ):
                        parts = [pattern(p, h) for p, h in items]
                        for sep_name, sep in (("none", ""), ("lf", "\n"), ("crlf", "\r\n")):
                            for final in (False, True):
                                payload = sep.join(parts) + (sep if final and sep else "")
                                label = f"{order_name}/{pattern_name}/{path_name}/{sep_name}/final={final}"
                                candidates[label] = hashlib.sha256(payload.encode()).hexdigest()
            raw_concat = b"".join(p.read_bytes() for p in paths)
            candidates["path-order/raw-file-content"] = hashlib.sha256(raw_concat).hexdigest()
            combined.append((rel, len(hashes), expected, [k for k, v in candidates.items() if v == expected], note))
        else:
            got = file_hash(ROOT / rel)
            plain.append((rel, got == expected, expected, got))
    print("HASHES", len(plain), "plain;", sum(ok for _, ok, _, _ in plain), "match")
    for rel, ok, expected, got in plain:
        if not ok:
            print("HASH MISMATCH", rel, expected, got)
    for rel, count, expected, methods, note in combined:
        print("COMBINED", rel, "files", count, "match_methods", methods, "declared", note)


def duration(fr, det_latency):
    tracks = sorted(
        fr["tracks"],
        key=lambda t: -(t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]),
    )[:3]
    return det_latency.get(fr["frame_file"], 0.03) + sum(float(t.get("pose_latency_s") or 0) for t in tracks)


def schedule_buggy(frames, det_latency):
    f0 = int(Path(frames[0]["frame_file"]).stem)
    slot, busy, started = None, -1.0, []
    for fr in frames:
        now = (int(Path(fr["frame_file"]).stem) - f0) * 0.05
        for _ in range(2):
            if slot is not None and busy <= now + 1e-9:
                offered, queued = slot
                start = max(busy, offered)
                busy = start + duration(queued, det_latency)
                started.append((queued["frame_file"], offered, start, busy))
                slot = None
            if slot is None:
                slot = (now, fr)
    return started


def schedule_live(frames, det_latency):
    """Event replay of one worker and one slot. Each tick offers its frame once."""
    f0 = int(Path(frames[0]["frame_file"]).stem)
    slot, busy, started = None, -1.0, []

    def advance(now):
        nonlocal slot, busy
        while busy <= now + 1e-9 and slot is not None:
            offered, queued = slot
            start = max(busy, offered)
            busy = start + duration(queued, det_latency)
            started.append((queued["frame_file"], offered, start, busy))
            slot = None

    for fr in frames:
        now = (int(Path(fr["frame_file"]).stem) - f0) * 0.05
        advance(now)
        if slot is None:
            slot = (now, fr)
        advance(now)
    return started


def check_vision_queue(set_name, truth_path, pose_dir, det_dir):
    truth = defaultdict(list)
    for r in rows(ROOT / truth_path):
        truth[r["episode_id"]].append(r)
    totals = Counter()
    examples = []
    for ep in sorted(truth):
        pose_path = ROOT / pose_dir / f"{ep}.jsonl"
        if not pose_path.exists():
            continue
        frames = [json.loads(line) for line in pose_path.open(encoding="utf-8")]
        det_latency = {
            r["frame_file"]: float(r["det_latency_s"] or 0)
            for r in rows(ROOT / det_dir / f"{ep}.csv")
        }
        buggy = schedule_buggy(frames, det_latency)
        live = schedule_live(frames, det_latency)
        by_file = {fr["frame_file"]: fr for fr in frames}

        def emitted_count(started, no_latest_fallback=False):
            count = 0
            for sample in truth[ep]:
                f0 = int(Path(frames[0]["frame_file"]).stem)
                now = (int(Path(sample["frame_path"]).stem) - f0) * 0.05
                latest = {}
                for frame_file, offered, _, done in started:
                    if done > now + 1e-9:
                        break
                    tracks = sorted(
                        by_file[frame_file]["tracks"],
                        key=lambda t: -(t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]),
                    )[:3]
                    for track in tracks:
                        latest[track["track_id"]] = offered
                if no_latest_fallback and not latest:
                    count += 1
                else:
                    count += sum(now - capture <= 1.0 + 1e-9 for capture in latest.values())
            return count

        if truth[ep][0]["cell_id"] not in EXCLUDED:
            totals["buggy_gate_emissions"] += emitted_count(buggy)
            totals["live_gate_emissions"] += emitted_count(live)
            totals["live_gate_with_no_latest_fallback"] += emitted_count(live, no_latest_fallback=True)
        bcount = Counter(x[0] for x in buggy)
        duplicated = sum(v - 1 for v in bcount.values() if v > 1)
        totals.update(episodes=1, frames=len(frames), buggy=len(buggy), live=len(live), duplicate_starts=duplicated)
        if duplicated and len(examples) < 4:
            name = next(name for name, n in bcount.items() if n > 1)
            examples.append((ep, name, [x for x in buggy if x[0] == name], len(buggy), len(live)))
    print("QUEUE", set_name, dict(totals))
    for example in examples:
        print("QUEUE EXAMPLE", example)


def selected_observations():
    selected = "HYBV_P3_W8_K0_PAR"
    all_rows = []
    for name in ("DEV-2", "DEV-3"):
        for r in rows(LIVE / f"{name}_observations.csv"):
            r["_set"] = name
            all_rows.append(r)
    rs = [r for r in all_rows if r["arm"] == selected and r["status"] == "ok" and r["cell"] not in EXCLUDED]
    usable = [r for r in rs if r["t_matched"] != "none" and float(r["t_height"] or 0) >= 50]
    stop = [r for r in usable if r["t_directive"] == "STOP"]
    proceed = [r for r in usable if r["t_directive"] == "PROCEED"]
    none = [r for r in rs if r["t_directive"] == "NONE"]
    civilian = [r for r in rs if r["t_matched"] != "none" and r["t_authorized"] == "False"]
    other = [r for r in usable if r.get("t_target") == "other_lane"]
    detour = [r for r in usable if r.get("t_gesture") in ("LEFT", "RIGHT") and r.get("t_target") == "ego"]
    vals = {
        "R1": (sum(r["p_directive"] == "STOP" for r in stop), len(stop)),
        "R2": (sum(r["p_directive"] == "PROCEED" for r in proceed), len(proceed)),
        "R2b": (sum(r["p_directive"] == "STOP" for r in proceed), len(proceed)),
        "R3": (sum(r["p_directive"] == "STOP" for r in none), len(none)),
        "R4": (sum(r.get("p_role") in AUTH for r in civilian), len(civilian)),
        "R5": (sum(r["p_directive"] not in ("STOP", "PROCEED") for r in other), len(other)),
        "R6": (
            sum(r["p_directive"] == "OTHER" and r.get("p_pose") == "DETOUR_" + r["t_gesture"] for r in detour),
            len(detour),
        ),
    }
    by_set = Counter(r["_set"] for r in rs)
    print("SELECTED EMITTED SCORED", len(rs), dict(by_set), "all status ok")
    print("SELECTED CRITERIA", vals)
    for name in ("DEV-2", "DEV-3"):
        raw = [json.loads(line) for line in (LIVE / f"{name}_{selected}_qwen25.jsonl").open(encoding="utf-8")]
        print("SELECTED RAW", name, len(raw), "emitted_true", sum(r.get("emitted") is True for r in raw))


def selection_and_l2():
    q = [r for name in ("DEV-2", "DEV-3") for r in rows(LIVE / f"{name}_HYBV_ROLE_QUERIES.csv")]
    criterion_rows = [r for r in rows(LIVE / "CRITERIA_DEV23.csv") if r["arm"].startswith("HYBV_")]
    configs = {r["config"] for r in q}
    print("GRID", len(configs), "query configs;", len(criterion_rows), "criteria rows")
    l2 = {}
    for config in configs:
        x = sorted(float(r["role_latency_incl_queue_s"]) for r in q if r["config"] == config)
        l2[config] = x[int(0.95 * (len(x) - 1))]
    ranked = []
    for r in criterion_rows:
        config = r["arm"][5:]
        p, w, k, mode = config.split("_")
        passed = sum(r[c + "_pass"] == "PASS" for c in CRITERIA) + (l2[config] <= 8.0)
        ranked.append(((-passed, float(r["R3_rate"] or 9), int(w[1:]), int(k[1:]) != 0, -float(p[1:])), config, passed))
    ranked.sort()
    stored = rows(LIVE / "SELECTION_TABLE.csv")
    mismatch = [(i, item[1], stored[i - 1]["config"]) for i, item in enumerate(ranked, 1) if item[1] != stored[i - 1]["config"]]
    print("RANK", "winner", ranked[0][1], "mismatches", len(mismatch), mismatch[:3])
    chosen = ranked[0][1]
    chosen_q = [r for r in q if r["config"] == chosen]
    print(
        "L2",
        chosen,
        l2[chosen],
        "queries",
        len(chosen_q),
        "failed_no_vote",
        sum(r["ok"].lower() != "true" for r in chosen_q),
        "missing_pair",
        sum(r["reply_available"].lower() != "true" for r in chosen_q),
    )


if __name__ == "__main__":
    verify_hashes()
    check_vision_queue(
        "DEV-2",
        "c2/e1_dev2/capture_v1/frame_manifest_DEV-2.csv",
        "c2_stage2/recog/pose/DEV-2",
        "c2_stage2/recog/dense_det/DEV-2",
    )
    check_vision_queue(
        "DEV-3",
        "c2_stage2/recog/truth/frame_manifest_DEV-3.csv",
        "c2_stage2/recog/pose/DEV-3",
        "c2_stage2/recog/dense_det/DEV-3",
    )
    selected_observations()
    selection_and_l2()
