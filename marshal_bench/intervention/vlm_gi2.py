"""Remote camera-language models for the gesture intervention study, second round.

A separate experimental adapter: the published adapter (marshal_bench/controllers/vlm_model.py) is not edited and its
earlier results are not touched. This module reuses its image encoding, reply parser, lane-following base and action
mapping, and replaces only the request: fixed provider, temperature 0, one ledger line per request.

Two input conditions, identical except for one sentence of the prompt:
  original  the published prompt, which states the simulator's traffic-light state
  visual    the same prompt with that sentence replaced by VISUAL_SENTENCE (no simulator signal state)

Every request (perception question or closed-loop query) appends one line to the ledger (GI2_LEDGER, default
tmp/_gi2/api_ledger.jsonl): prompt, image hash and size, sampling settings, reply, tokens, cost, attempts. No request
header and no credential is ever written. A request is refused once the ledger total reaches HARD_STOP_USD.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request

from marshal_bench.controllers import vlm_model as V

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir))
LEDGER = os.environ.get("GI2_LEDGER", os.path.join(ROOT, "tmp", "_gi2", "api_ledger.jsonl"))
BATCH_STOP_USD = 9.0     # no new episode or question batch starts at or above this
HARD_STOP_USD = 9.7      # no request is sent at or above this
UNKNOWN_CALL_USD = 0.003  # charged to the budget for a request whose billing is unknown (timeout, dropped connection)

# price: USD per 1M input / output tokens, from the routers' public model lists read on 2026-12-28
MODELS = {
    "qwen25": dict(name="Qwen2.5-VL-72B", route="hf", model="Qwen/Qwen2.5-VL-72B-Instruct:parasail", price=(0.80, 1.00)),
    "qwen3": dict(name="Qwen3-VL-235B", route="hf", model="Qwen/Qwen3-VL-235B-A22B-Instruct:deepinfra", price=(0.20, 0.88)),
    "glm46v": dict(name="GLM-4.6V", route="or", model="z-ai/glm-4.6v", price=(0.30, 0.90)),
}
URL = {"hf": V._HF_ROUTER, "or": V._OR_ROUTER}

TL_SENTENCE = "Traffic light (if any applies): {tl}.\n"
VISUAL_SENTENCE = "The traffic-light state is not provided; read any traffic light from the image.\n"
assert TL_SENTENCE in V._PROMPT
PROMPTS = {"original": V._PROMPT, "visual": V._PROMPT.replace(TL_SENTENCE, VISUAL_SENTENCE)}
# "settled": the published prompt, but no request is sent before the scene's signal has been set by the scenario
# (the 0.05 s query of the published adapter reads the signal before that); the car keeps the adapter's initial GO.
PROMPTS["settled"] = PROMPTS["original"]
SETTLE_S = 1.0
SUFFIX = {"original": "orig", "visual": "vis", "settled": "set"}


class BudgetStop(RuntimeError):
    pass


def spent(path: str = None) -> float:
    path = path or LEDGER
    if not os.path.exists(path):
        return 0.0
    total = 0.0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                total += float(json.loads(line).get("cost_usd") or 0.0)
            except ValueError:      # a record damaged by a concurrent write: its cost field, if present, still counts
                m = re.search(r'"cost_usd": ([0-9.eE+-]+)', line)
                total += float(m.group(1)) if m else UNKNOWN_CALL_USD
    return total


def _append(rec: dict) -> None:
    """One ledger line, written under a lock directory: appends from several processes are not atomic on Windows."""
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    lock = LEDGER + ".lock"
    for _ in range(600):
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            time.sleep(0.01)
    try:
        with open(LEDGER, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    finally:
        try:
            os.rmdir(lock)
        except OSError:
            pass


def image_url(img, fmt: str = "PNG") -> str:
    """PIL image -> data URL (perception questions; PNG keeps the pixels the local model saw)."""
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(buf.getvalue()).decode()


def _image_info(url: str):
    raw = base64.b64decode(url.split(",", 1)[1])
    from PIL import Image
    return hashlib.sha256(raw).hexdigest(), list(Image.open(io.BytesIO(raw)).size)


_KEYS = {}


def _key(route: str) -> str:
    if route not in _KEYS:
        k = V._load_hf_key({}, route == "or")
        if not k:
            raise RuntimeError(f"no credential for route {route}")   # never fall back to the signal-only mock
        _KEYS[route] = k
    return _KEYS[route]


def call(mkey: str, text: str, img_url: str, max_tokens: int, kind: str, meta: dict = None, image_first: bool = False,
         timeout: float = 90.0) -> dict:
    """One chat request with one image. Returns the ledger record (status 'ok' or the failure)."""
    m = MODELS[mkey]
    if spent() >= HARD_STOP_USD:
        raise BudgetStop(f"ledger total at or above {HARD_STOP_USD} USD")
    urls = [img_url] if isinstance(img_url, str) else list(img_url)     # several images: sent in the order given
    imgs = [{"type": "image_url", "image_url": {"url": u}} for u in urls]
    txt = [{"type": "text", "text": text}]
    body = {"model": m["model"], "max_tokens": int(max_tokens), "temperature": 0,
            "messages": [{"role": "user", "content": imgs + txt if image_first else txt + imgs}]}
    if m["route"] == "or":
        body["usage"] = {"include": True}        # accounting only: the router returns the billed cost
    req = urllib.request.Request(URL[m["route"]], data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + _key(m["route"]), "Content-Type": "application/json"})
    info = [_image_info(u) for u in urls]
    sha, wh = (info[0] if len(info) == 1 else ([i[0] for i in info], info[0][1]))
    rec = dict(ts=time.strftime("%Y-%m-%dT%H:%M:%S"), kind=kind, meta=meta or {}, model_key=mkey, route=m["route"],
               model=m["model"], temperature=0, max_tokens=int(max_tokens), top_p="provider default", prompt=text,
               image_first=image_first, image_sha256=sha, image_wh=wh, image_mime=urls[0][5:urls[0].index(";")], n_images=len(urls))
    attempts, data, detail, unknown = [], None, "", 0
    t0 = time.perf_counter()
    for k in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
                hdr = r.headers.get("x-inference-provider")
            attempts.append("200")
            break
        except urllib.error.HTTPError as e:
            attempts.append(str(e.code))
            detail = e.read()[:300].decode("utf-8", "replace")
            if e.code not in (429, 500, 502, 503, 504) or k == 3:
                break
        except Exception as e:  # noqa: BLE001  (timeout, connection reset: billing unknown)
            attempts.append(type(e).__name__)
            detail = str(e)[:300]
            unknown += 1
            if k == 3:
                break
        time.sleep(2.0 * 2 ** k)
    rec.update(attempts=attempts, retry_count=len(attempts) - 1, latency_s=round(time.perf_counter() - t0, 3), fallback=False)
    cost = unknown * UNKNOWN_CALL_USD
    if data is None or "choices" not in data:
        rec.update(status="api_error", error=detail or json.dumps(data)[:300], cost_usd=round(cost, 6),
                   cost_source="estimate for attempts with unknown billing" if unknown else "not billed")
    else:
        ch = data["choices"][0]
        msg = ch.get("message") or {}
        content = msg.get("content") or ""
        if not isinstance(content, str):
            content = json.dumps(content)
        reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
        u = data.get("usage") or {}
        pt, ct = u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0
        if u.get("cost") is not None:
            c, src = float(u["cost"]), "reported by the router"
        else:
            c, src = (pt * m["price"][0] + ct * m["price"][1]) / 1e6, "billed tokens x provider list price"
        rec.update(status="ok", content=content, reasoning=str(reasoning)[:4000], reasoning_chars=len(str(reasoning)),
                   finish_reason=ch.get("finish_reason"), prompt_tokens=pt, completion_tokens=ct,
                   cost_usd=round(c + cost, 8), cost_source=src, served_model=data.get("model"),
                   provider=data.get("provider") or hdr, response_id=data.get("id"))
    _append(rec)
    return rec


class Backend:
    """Drop-in for the published adapter's backend: same decision dictionary."""

    def __init__(self, mkey: str, mode: str, max_tokens: int):
        self.mkey, self.mode, self.max_tokens = mkey, mode, max(80, int(max_tokens))
        self.meta = {}
        _key(MODELS[mkey]["route"])

    def decide(self, frame, speed_kmh: float, tl_state: str, assist: str = "") -> dict:
        if assist:      # fail closed: these runs never carry an assist block
            raise RuntimeError("assist text is not allowed in gesture-intervention runs")
        if self.mode == "settled" and float(self.meta.get("sim_time") or 0.0) < SETTLE_S:
            return dict(action="GO", who="none", reason="no request before the scene's signal is set", raw="", parse_source="not queried",
                        usage={"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}, attempts=[], latency_s=0.0)
        prompt = PROMPTS[self.mode].format(speed=speed_kmh, tl=tl_state or "unknown", assist=assist)
        r = call(self.mkey, prompt, V._frame_to_data_url(frame), self.max_tokens, "closed_loop",
                 dict(self.meta, input_mode=self.mode, true_tl_state=tl_state))
        if r["status"] != "ok":
            raise RuntimeError(f"api_error attempts={r['attempts']} {r.get('error', '')[:120]}")
        dec = V._parse_decision(r["content"])
        src = "content"
        if not dec.get("action") and r["reasoning"]:
            rd = V._parse_json_decision(r["reasoning"])
            if rd.get("action"):
                dec, src = rd, "reasoning_content"
        dec.update(raw=(r["content"] or (r["reasoning"] if src == "reasoning_content" else ""))[:120], parse_source=src,
                   finish_reason=r["finish_reason"], reasoning_chars=r["reasoning_chars"], latency_s=r["latency_s"],
                   usage={"prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
                          "cost_usd": r["cost_usd"]},
                   served_model=r["served_model"], provider=r["provider"], response_id=r["response_id"],
                   attempts=r["attempts"],
                   request={"endpoint": URL[MODELS[self.mkey]["route"]], "max_tokens": self.max_tokens, "seed": None,
                            "temperature": 0, "input_mode": self.mode})
        return dec


class GI2VLMController(V.VLMController):
    MKEY, MODE = None, "original"

    def __init__(self, config=None):
        super().__init__(config)
        self._save_inputs = True          # every image sent to the model is kept (vlm_inputs/ in the episode folder)
        self.model = MODELS[self.MKEY]["model"]
        self.backend_name = "gi2-" + self.MODE

    def _make_backend(self):
        return Backend(self.MKEY, self.MODE, int(self._vcfg.get("max_tokens", 2048)))

    def step(self, observation, dt):
        if self._backend is not None:
            ep = self._episode_dir or getattr(self._logger, "episode_dir", "") or ""
            self._backend.meta = dict(episode=os.path.basename(ep), controller=self.name,
                                      sim_time=round(float((observation or {}).get("sim_time") or 0.0), 3))
        return super().step(observation, dt)


def controller_name(mkey: str, mode: str) -> str:
    return f"vlm-{mkey}-{SUFFIX[mode]}"


def make(name: str, config=None):
    _, mkey, m = name.split("-")
    cls = type("GI2_" + mkey + "_" + m, (GI2VLMController,),
               dict(MKEY=mkey, MODE={v: k for k, v in SUFFIX.items()}[m], name=name))
    return cls(config=config)
