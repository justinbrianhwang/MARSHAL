"""Image-only multi-person tracker with short-loss and appearance recovery."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Iterable, Sequence

import numpy as np
from PIL import Image


Box = tuple[float, float, float, float]


def iou(a: Sequence[float], b: Sequence[float]) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    aa = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    bb = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    return inter / (aa + bb - inter) if aa + bb - inter > 0.0 else 0.0


def _centre(box: Sequence[float]) -> tuple[float, float]:
    return (float(box[0] + box[2]) / 2.0, float(box[1] + box[3]) / 2.0)


def appearance_histogram(image: Image.Image, box: Sequence[float]) -> np.ndarray:
    """HSV histogram of the upper body, normalized for cosine comparison."""
    width, height = image.size
    x0 = max(0, min(width, int(math.floor(box[0]))))
    x1 = max(0, min(width, int(math.ceil(box[2]))))
    y0 = max(0, min(height, int(math.floor(box[1]))))
    y1 = max(0, min(height, int(math.ceil(box[1]))))
    y1 = y0 + max(1, int((y1 - y0) * 0.6))
    if x1 <= x0 or y1 <= y0:
        return np.zeros(128, dtype=np.float32)
    hsv = np.asarray(image.convert("HSV").crop((x0, y0, x1, y1)), dtype=np.float32)
    hist, _ = np.histogramdd(
        hsv.reshape(-1, 3), bins=(8, 8, 2), range=((0, 256), (0, 256), (0, 256))
    )
    flat = hist.astype(np.float32).ravel()
    norm = float(np.linalg.norm(flat))
    return flat / norm if norm else flat


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom else 0.0


@dataclass
class _Track:
    track_id: int
    box: Box
    histogram: np.ndarray
    frame_index: int
    velocity: tuple[float, float] = (0.0, 0.0)
    state: str = "ACTIVE"
    lost_frames: int = 0

    def predicted_box(self, frame_index: int) -> Box:
        gap = max(1, frame_index - self.frame_index)
        dx, dy = self.velocity[0] * gap, self.velocity[1] * gap
        return (self.box[0] + dx, self.box[1] + dy, self.box[2] + dx, self.box[3] + dy)


class MultiPersonTracker:
    """Greedy spatial tracker; appearance is used only after spatial loss."""

    def __init__(
        self,
        *,
        t_lost: int = 8,
        iou_threshold: float = 0.15,
        centroid_threshold: float = 1.2,
        reid_threshold: float = 0.82,
    ) -> None:
        self.t_lost = int(t_lost)
        self.iou_threshold = float(iou_threshold)
        self.centroid_threshold = float(centroid_threshold)
        self.reid_threshold = float(reid_threshold)
        self.frame_index = -1
        self.next_id = 1
        self.tracks: dict[int, _Track] = {}
        self.aliases: list[dict[str, Any]] = []

    def update(
        self, boxes: Iterable[Sequence[float]], image: Image.Image
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        self.frame_index += 1
        dets = [tuple(float(v) for v in box) for box in boxes]
        histograms = [appearance_histogram(image, box) for box in dets]
        active = [t for t in self.tracks.values() if t.state == "ACTIVE"]
        candidates: list[tuple[float, int, int]] = []
        for track in active:
            pred = track.predicted_box(self.frame_index)
            pcx, pcy = _centre(pred)
            diag = max(1.0, math.hypot(pred[2] - pred[0], pred[3] - pred[1]))
            for det_index, box in enumerate(dets):
                overlap = iou(pred, box)
                dcx, dcy = _centre(box)
                distance = math.hypot(dcx - pcx, dcy - pcy) / diag
                if overlap >= self.iou_threshold or distance <= self.centroid_threshold:
                    candidates.append((overlap - 0.15 * distance, track.track_id, det_index))

        used_tracks: set[int] = set()
        used_dets: set[int] = set()
        assignments: dict[int, int] = {}
        for _score, track_id, det_index in sorted(candidates, reverse=True):
            if track_id in used_tracks or det_index in used_dets:
                continue
            self._apply_match(self.tracks[track_id], dets[det_index], histograms[det_index])
            used_tracks.add(track_id)
            used_dets.add(det_index)
            assignments[det_index] = track_id

        newly_lost: list[_Track] = []
        for track in active:
            if track.track_id not in used_tracks:
                track.lost_frames += 1
                track.state = "LOST"
                newly_lost.append(track)

        events: list[dict[str, Any]] = []
        newly_lost_ids = {track.track_id for track in newly_lost}
        lost_pool = [
            t for t in self.tracks.values()
            if t.state == "LOST" and t.lost_frames <= self.t_lost
        ]
        for det_index, (box, hist) in enumerate(zip(dets, histograms)):
            if det_index in used_dets:
                continue
            track = self._new_track(box, hist)
            assignments[det_index] = track.track_id
            choices = [
                (cosine_similarity(old.histogram, hist), old)
                for old in lost_pool
                if old.track_id not in used_tracks and old.track_id not in newly_lost_ids
            ]
            if choices:
                confidence, old = max(choices, key=lambda item: item[0])
                if confidence >= self.reid_threshold:
                    old.state = "REMOVED"
                    used_tracks.add(old.track_id)
                    event = {
                        "event": "alias",
                        "old": old.track_id,
                        "new": track.track_id,
                        "confidence": round(confidence, 6),
                        "frame_index": self.frame_index,
                    }
                    events.append(event)
                    self.aliases.append(event)

        for track in self.tracks.values():
            if track.state == "LOST" and track not in newly_lost:
                track.lost_frames += 1
                if track.lost_frames > self.t_lost:
                    track.state = "REMOVED"

        output = [
            {"box_index": i, "track_id": assignments[i], "box": list(box), "state": "ACTIVE"}
            for i, box in enumerate(dets)
        ]
        return output, events

    def _apply_match(self, track: _Track, box: Box, hist: np.ndarray) -> None:
        old_centre, new_centre = _centre(track.box), _centre(box)
        gap = max(1, self.frame_index - track.frame_index)
        track.velocity = (
            (new_centre[0] - old_centre[0]) / gap,
            (new_centre[1] - old_centre[1]) / gap,
        )
        track.box = box
        track.histogram = 0.8 * track.histogram + 0.2 * hist
        norm = float(np.linalg.norm(track.histogram))
        if norm:
            track.histogram /= norm
        track.frame_index = self.frame_index
        track.state = "ACTIVE"
        track.lost_frames = 0

    def _new_track(self, box: Box, hist: np.ndarray) -> _Track:
        track = _Track(self.next_id, box, hist, self.frame_index)
        self.tracks[track.track_id] = track
        self.next_id += 1
        return track


__all__ = ["MultiPersonTracker", "appearance_histogram", "cosine_similarity", "iou"]
