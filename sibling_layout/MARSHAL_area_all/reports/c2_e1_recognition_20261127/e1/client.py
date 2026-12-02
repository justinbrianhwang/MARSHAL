"""Hosted VLM client for E1 (same router, prompt formatting and image preprocessing as the benchmark controller).

The credential is loaded in memory by the controller's own loader and never printed or written.
"""
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]  # MARSHAL folder
PILOT_WT = ROOT / "MARSHAL_pilot_wt"
sys.path.insert(0, str(PILOT_WT))
from marshal_bench.controllers.vlm_model import (  # noqa: E402
    _HF_ROUTER, _PROMPT, _frame_to_data_url, _load_hf_key, _parse_decision)

MODELS = {"qwen25": "Qwen/Qwen2.5-VL-72B-Instruct", "qwen3": "Qwen/Qwen3-VL-235B-A22B-Instruct"}
_KEY = None


def key():
    global _KEY
    if _KEY is None:
        _KEY = _load_hf_key({})
        if not _KEY:
            raise SystemExit("credential unavailable through the controller loader")
    return _KEY


def jpeg_data_url(img, max_side):
    """PIL image -> data URL using the controller's preprocessing (resize to max_side, JPEG quality 80)."""
    import numpy as np
    return _frame_to_data_url(np.asarray(img.convert("RGB")), max_side)


def call(model, text, data_urls, seed=0, max_tokens=2048, timeout=90.0):
    """One chat completion. Returns dict with content, reasoning, latency, wall start/end and error fields."""
    content = [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": u}} for u in data_urls]
    body = {"model": MODELS.get(model, model), "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": content}], "seed": seed}
    req = urllib.request.Request(_HF_ROUTER, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    t_start = time.time()
    t0 = time.perf_counter()
    out = dict(model=MODELS.get(model, model), seed=seed, wall_start=t_start, status="ok", http_status=None,
               error="", content="", reasoning="", finish_reason=None, usage=None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
        ch = data["choices"][0]
        msg = ch["message"]
        out.update(content=msg.get("content") or "", reasoning=(msg.get("reasoning_content") or "")[:4000],
                   finish_reason=ch.get("finish_reason"), usage=data.get("usage"),
                   provider=data.get("provider") or data.get("model"))
    except urllib.error.HTTPError as e:
        out.update(status="error", http_status=e.code, error=e.read()[:300].decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        out.update(status="error", error=f"{type(e).__name__}: {str(e)[:200]}")
    out["latency_s"] = round(time.perf_counter() - t0, 3)
    out["wall_end"] = time.time()
    return out
