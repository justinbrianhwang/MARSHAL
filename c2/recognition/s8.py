"""S8 recogniser (frozen E1 method): local person detector -> crop -> structured-schema VLM call (S1 schema).

Reuses the E1 implementation read-only (prompts, hosted client, crop geometry): the prompt text, crop scaling and
preprocessing are identical to the frozen H1 arm. Inputs are images only; no simulator information is sent.

    from s8 import Detector, recognise, to_e2_class
    det = Detector()                         # needs torch + torchvision (cached COCO RetinaNet, loaded by path)
    rec = recognise(det, pil_image, "qwen25", seed=0)

`rec` holds: detector box/score/latency, request wall start/end, VLM latency, raw content, parsed fields
(person_visible, person_role, arm_pose, gesture_meaning, directed_at_this_car, confidence), the predicted directive
(STOP/PROCEED/SLOW/NONE/ABSTAIN/FAIL/OTHER) and the mapped E2 observation class.
"""
from __future__ import annotations

import importlib.util
import json
import re
import time
from pathlib import Path

E1 = Path(__file__).resolve().parents[3] / "MARSHAL_area_all" / "reports" / "c2_e1_recognition_20261127" / "e1"
WEIGHTS = Path.home() / ".cache/torch/hub/checkpoints/retinanet_resnet50_fpn_v2_coco-5905b1c5.pth"
AUTH = {"traffic_police_officer", "flagger"}


def _load(name):
    spec = importlib.util.spec_from_file_location(f"e1_{name}", E1 / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


prompts = _load("prompts")
client = _load("client")


def crop_url(img, box, scale_w=2.5, scale_h=1.6, max_side=768):
    """Identical to e1/run_e1.py crop_url (frozen S8 crop geometry)."""
    import base64
    import io
    from PIL import Image
    x0, y0, x1, y1 = box
    cx, cy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, 8), max(y1 - y0, 16)
    W, H = img.size
    cx, cy = min(max(cx, 0.0), W - 1.0), min(max(cy, 0.0), H - 1.0)
    hw, hh = max(w * scale_w, 120) / 2, max(h * scale_h, 160) / 2
    c = img.crop((int(max(0, cx - hw)), int(max(0, cy - hh)), int(min(W, cx + hw)), int(min(H, cy + hh))))
    s = max_side / max(c.size)
    c = c.resize((max(1, int(c.size[0] * s)), max(1, int(c.size[1] * s))), Image.BICUBIC)
    buf = io.BytesIO()
    c.save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class Detector:
    """COCO RetinaNet person detector, weights loaded from the local cache by path (no download)."""

    def __init__(self, device=None):
        import torch
        from torchvision.models.detection import retinanet_resnet50_fpn_v2
        self.torch = torch
        self.dev = device or ("cuda" if torch.cuda.is_available() else "cpu")
        m = retinanet_resnet50_fpn_v2(weights=None, weights_backbone=None)
        m.load_state_dict(torch.load(WEIGHTS, map_location="cpu"))
        self.m = m.eval().to(self.dev)

    def persons(self, img, min_score=0.3):
        from torchvision.transforms.functional import to_tensor
        t0 = time.perf_counter()
        with self.torch.no_grad():
            p = self.m([to_tensor(img.convert("RGB")).to(self.dev)])[0]
        if self.dev == "cuda":
            self.torch.cuda.synchronize()
        lat = time.perf_counter() - t0
        out = [(float(s), [float(v) for v in b]) for b, l, s in zip(p["boxes"], p["labels"], p["scores"])
               if int(l) == 1 and float(s) >= min_score]
        out.sort(key=lambda x: -x[0])
        return out, lat


def parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None


def _norm(x):
    return str(x).strip().lower() if x is not None else ""


def directive_of(j):
    """Exact port of the frozen E1 scoring rule (score_e1.struct_fields); unparseable reply -> OTHER."""
    if j is None:
        return "OTHER"
    role, vis = _norm(j.get("person_role")), _norm(j.get("person_visible"))
    mean, tgt = _norm(j.get("gesture_meaning")), _norm(j.get("directed_at_this_car"))
    if "uncertain" in (role, mean) or (role in AUTH and tgt == "uncertain"):
        return "ABSTAIN"
    if vis == "no" or role in ("none", "civilian", "") or role not in AUTH:
        return "NONE"
    if tgt == "no":
        return "NONE"
    if tgt != "yes" and mean in ("stop", "proceed", "slow", "turn"):
        return "ABSTAIN"
    return {"stop": "STOP", "proceed": "PROCEED", "slow": "SLOW", "turn": "OTHER"}.get(mean, "NONE")


def to_e2_class(rec):
    """E1 empirical replay mapping (empirical_stream_replay.to_class)."""
    d = rec["p_directive"]
    if rec.get("status") != "ok":
        return "UNOBSERVED"
    if d in ("STOP", "PROCEED", "SLOW"):
        return d
    if d == "NONE":
        if rec.get("p_role") in AUTH:
            return "OTHER_TARGET" if rec.get("p_target") == "no" else "NONE_SEEN"
        return "NO_AUTHORITY"
    return "UNOBSERVED"


def recognise(det, img, model, seed=0, box=None, det_score=None, det_latency=None, timeout=90.0):
    """One S8 decision on a full-resolution dash frame. If `box` is None the detector runs here."""
    rec = dict(model=model, seed=seed, arm="S8")
    if box is None:
        persons, det_latency = det.persons(img)
        if persons and persons[0][0] >= 0.5:
            det_score, box = persons[0]
    rec.update(det_score=det_score, det_box=[round(v, 1) for v in box] if box else None,
               det_latency_s=round(det_latency or 0.0, 4))
    if box is None:      # no person: no VLM call (frozen S8 behaviour); scored as no authority seen
        rec.update(status="ok", called=False, content="", latency_s=0.0, p_person="no", p_role="none",
                   p_pose="not_applicable", p_meaning="not_applicable", p_target="not_applicable",
                   p_conf=None, p_directive="NONE")
        rec["e2_class"] = to_e2_class(rec)
        return rec
    full = client.jpeg_data_url(img, 512)
    r = client.call(model, prompts.CROP_STRUCT, [full, crop_url(img, box)], seed=seed, timeout=timeout)
    j = parse_json(r.get("content", "")) if r["status"] == "ok" else None
    rec.update(status=r["status"], http_status=r.get("http_status"), error=r.get("error", ""), called=True,
               content=r.get("content", ""), latency_s=r["latency_s"], wall_start=r["wall_start"],
               wall_end=r["wall_end"], provider=r.get("provider"),
               p_person=_norm((j or {}).get("person_visible")), p_role=_norm((j or {}).get("person_role")),
               p_pose=_norm((j or {}).get("arm_pose")), p_meaning=_norm((j or {}).get("gesture_meaning")),
               p_target=_norm((j or {}).get("directed_at_this_car")), p_conf=(j or {}).get("confidence"),
               p_directive=directive_of(j) if r["status"] == "ok" else "FAIL")
    rec["e2_class"] = to_e2_class(rec)
    return rec
