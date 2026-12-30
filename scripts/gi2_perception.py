"""Questions on saved frames to a remote camera-language model (same questions, sizes and parser as the local run).

    python scripts/gi2_perception.py <frames.csv> <out.jsonl> --model qwen25|qwen3|glm46v [--sizes 1280,512]
           [--questions <json>] [--kind perception] [--workers 4] [--max-tokens 300] [--limit N] [--native]

frames.csv: item_id, image, plus metadata columns that are copied to the output and never sent. One request = one
image + one question, no history. --native sends the file as it is (frames that are already the model's input).
Resumable: answered (item, size, question) triples are skipped; a failed request is recorded and can be retried by
running again. Stops before a request once the ledger reaches the batch stop.
"""
import csv
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."), os.path.dirname(os.path.abspath(__file__))]
from gi_vlm_perception import QUESTIONS, parse  # noqa: E402
from marshal_bench.intervention import vlm_gi2 as G  # noqa: E402


def main():
    from PIL import Image
    frames, out = sys.argv[1], sys.argv[2]
    arg = lambda k, d: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d   # noqa: E731
    mkey, kind = arg("--model", ""), arg("--kind", "perception")
    sizes = ["native"] if "--native" in sys.argv else arg("--sizes", "1280,512").split(",")
    questions = QUESTIONS
    if "--questions" in sys.argv:
        questions = {k: (v[0], v[1]) for k, v in json.load(open(arg("--questions", ""), encoding="utf-8")).items()}
    items = list(csv.DictReader(open(frames, encoding="utf-8")))
    if int(arg("--limit", "0")):
        items = items[:int(arg("--limit", "0"))]
    done = set()
    if os.path.exists(out):
        done = {(r["item_id"], r["size"], r["question"]) for r in map(json.loads, open(out, encoding="utf-8"))
                if r["status"] == "ok"}
    lock = threading.Lock()
    fh = open(out, "a", encoding="utf-8")

    def one(job):
        it, size, q = job
        if G.spent() >= G.BATCH_STOP_USD:
            return "budget"
        imgs = []
        for path in it["image"].split("|"):          # several paths: an image sequence, sent in this order
            src = Image.open(path).convert("RGB")
            imgs.append(src if size == "native" or int(size) >= src.width else
                        src.resize((int(size), round(src.height * int(size) / src.width)), Image.LANCZOS))
        img = imgs[0]
        text, labels = questions[q]
        text = (it.get("prefix") or "") + text
        r = G.call(mkey, text, G.image_url(img) if len(imgs) == 1 else [G.image_url(i) for i in imgs],
                   int(arg("--max-tokens", "300")), kind,
                   dict(item_id=it["item_id"], size=size, question=q), image_first=True)
        reply = r.get("content") or ""
        rec = dict({k: v for k, v in it.items() if k not in ("image", "prefix")}, n_images=len(imgs), size=size, image_wh=list(img.size), question=q,
                   model=G.MODELS[mkey]["model"], status=r["status"], reply=reply,
                   answer=parse(reply, labels) if r["status"] == "ok" else "API_ERROR",
                   reasoning_chars=r.get("reasoning_chars"), finish_reason=r.get("finish_reason"),
                   input_tokens=r.get("prompt_tokens"), output_tokens=r.get("completion_tokens"),
                   cost_usd=r["cost_usd"], latency_s=r["latency_s"], attempts=r["attempts"], ts=r["ts"])
        with lock:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
        return r["status"]

    jobs = [(it, s, q) for it in items for s in sizes for q in questions if (it["item_id"], s, q) not in done]
    with ThreadPoolExecutor(int(arg("--workers", "4"))) as ex:
        res = list(ex.map(one, jobs))
    print(mkey, kind, "jobs", len(jobs), {k: res.count(k) for k in set(res)}, "ledger_usd", round(G.spent(), 4))


if __name__ == "__main__":
    main()
