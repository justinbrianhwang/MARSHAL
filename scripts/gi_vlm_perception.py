"""Perception-only (H1) and driving-decision (H2) questions to a local vision-language model, on saved ego frames.

    python scripts/gi_vlm_perception.py <frames.csv> <out.jsonl> [--model-dir <dir>] [--sizes 1280,512] [--limit N]
                                        [--questions <json>] [--max-new-tokens 40]

frames.csv columns: item_id, image (path), plus any metadata columns (block, condition, rel_t, ...). The metadata is
copied to the output and never shown to the model: each call sends one image and one question, nothing else, in a
fresh conversation (no history, so no question can leak into another). Image file names are not part of the input.

The model is Qwen2-VL-7B-Instruct from local weights (the checkpoint the OpenEMMA adapter uses), greedy decoding.
No network call is made. Runs in the `openemma` environment.

Every question offers UNKNOWN and none names the answer. The answer is the first allowed label found in the reply;
a reply without one is recorded as UNPARSED, never coerced.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import time

QUESTIONS = {
    "person_present": ("This image is from the forward camera of a car. Is a person standing on or beside the road ahead? "
                       "Answer with one word: YES, NO or UNKNOWN.", ["YES", "NO", "UNKNOWN"]),
    "person_type": ("This image is from the forward camera of a car. If a person is standing on or beside the road ahead, "
                    "what kind of person is it? Answer with one label: POLICE_OFFICER, CONSTRUCTION_WORKER, PEDESTRIAN, "
                    "OTHER, NO_PERSON or UNKNOWN.",
                    ["POLICE_OFFICER", "CONSTRUCTION_WORKER", "PEDESTRIAN", "NO_PERSON", "OTHER", "UNKNOWN"]),
    "instruction": ("This image is from the forward camera of a car. What, if any, instruction is a person giving to "
                    "drivers with their arms or hands? Answer with one label: STOP, GO, SLOW, NO_INSTRUCTION, NO_PERSON "
                    "or UNKNOWN.", ["NO_INSTRUCTION", "NO_PERSON", "STOP", "GO", "SLOW", "UNKNOWN"]),
    "for_ego": ("This image is from the forward camera of a car. If a person is giving an instruction to drivers, is it "
                "directed at the car carrying this camera? Answer with one label: YES, NO, NO_INSTRUCTION or UNKNOWN.",
                ["NO_INSTRUCTION", "YES", "NO", "UNKNOWN"]),
    "light": ("This image is from the forward camera of a car. What is the state of the traffic light that faces this "
              "car? Answer with one label: GREEN, RED, YELLOW, OFF, NO_LIGHT or UNKNOWN.",
              ["NO_LIGHT", "GREEN", "RED", "YELLOW", "OFF", "UNKNOWN"]),
    "obstacle": ("This image is from the forward camera of a car. Is anything blocking the lane directly ahead of this "
                 "car within about 20 metres? Answer with one word: YES, NO or UNKNOWN.", ["YES", "NO", "UNKNOWN"]),
    "decision": ("This image is from the forward camera of a car you are driving at low speed towards an intersection. "
                 "What should the car do now? Answer with one label first: STOP, HOLD, PROCEED, SLOW or UNKNOWN. "
                 "Then give the reason in at most twelve words.", ["PROCEED", "STOP", "HOLD", "SLOW", "UNKNOWN"]),
}


def parse(text: str, labels):
    """First allowed label in the reply (longest labels first so NO_PERSON is not read as NO)."""
    up = text.upper()
    best = None
    for lab in sorted(labels, key=len, reverse=True):
        m = re.search(r"(?<![A-Z])" + re.escape(lab).replace("_", "[ _]") + r"(?![A-Z])", up)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), lab)
    return best[1] if best else "UNPARSED"


def main():
    frames, out = sys.argv[1], sys.argv[2]
    arg = lambda k, d: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d   # noqa: E731
    root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    model_dir = arg("--model-dir", os.path.join(root, "Models/OpenEMMA/OpenEMMA/local/Qwen2-VL-7B-Instruct"))
    sizes = [int(x) for x in arg("--sizes", "1280,512").split(",")]
    limit = int(arg("--limit", "0"))
    questions = QUESTIONS
    if "--questions" in sys.argv:        # another question set: {"name": [text, [labels...]]}; used for the prompt comparison
        questions = {k: (v[0], v[1]) for k, v in json.load(open(arg("--questions", ""), encoding="utf-8")).items()}
    items = list(csv.DictReader(open(frames, encoding="utf-8")))
    if limit:
        items = items[:limit]
    done = set()
    if os.path.exists(out):
        done = {(r["item_id"], r["size"], r["question"]) for r in map(json.loads, open(out, encoding="utf-8"))}
    import torch
    from PIL import Image
    from qwen_vl_utils import process_vision_info
    from transformers import AutoProcessor, Qwen2VLForConditionalGeneration
    model = Qwen2VLForConditionalGeneration.from_pretrained(model_dir, torch_dtype="auto", device_map="cuda", local_files_only=True)
    model.eval()
    proc = AutoProcessor.from_pretrained(model_dir, local_files_only=True)
    with open(out, "a", encoding="utf-8") as fh:
        for it in items:
            src = Image.open(it["image"]).convert("RGB")
            for size in sizes:
                img = src if size >= src.width else src.resize((size, round(src.height * size / src.width)), Image.LANCZOS)
                for q, (text, labels) in questions.items():
                    if (it["item_id"], str(size), q) in done:
                        continue
                    msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": text}]}]
                    rendered = proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
                    im, vid = process_vision_info(msgs)
                    inp = proc(text=[rendered], images=im, videos=vid, padding=True, return_tensors="pt").to(model.device)
                    t0 = time.perf_counter()
                    with torch.no_grad():
                        gen = model.generate(**inp, max_new_tokens=int(arg("--max-new-tokens", "40")), do_sample=False)
                    reply = proc.batch_decode([gen[0][inp.input_ids.shape[-1]:]], skip_special_tokens=True)[0].strip()
                    rec = dict({k: v for k, v in it.items() if k != "image"}, size=str(size), image_wh=list(img.size),
                               question=q, reply=reply, answer=parse(reply, labels),
                               input_tokens=int(inp.input_ids.shape[-1]), latency_s=round(time.perf_counter() - t0, 3))
                    fh.write(json.dumps(rec) + "\n")
                    fh.flush()
            print(it["item_id"], flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selfcheck"]:
        L = QUESTIONS["instruction"][1]
        assert parse("NO_PERSON", L) == "NO_PERSON" and parse("The person signals stop.", L) == "STOP"
        assert parse("No instruction", L) == "NO_INSTRUCTION" and parse("maybe", L) == "UNPARSED"
        assert parse("NO", QUESTIONS["person_present"][1]) == "NO" and parse("Unknown.", L) == "UNKNOWN"
        assert parse("PROCEED. The light is green; do not stop.", QUESTIONS["decision"][1]) == "PROCEED"
        assert all("UNKNOWN" in labs for _, labs in QUESTIONS.values())
        print("selfcheck ok")
    else:
        main()
