"""Local camera-language model on image sequences (same model, parser and decoding as scripts/gi_vlm_perception.py).

    python scripts/gi2_local_seq.py <frames.csv> <out.jsonl> --questions <json> [--sizes 1280,512] [--video]

frames.csv: item_id, image (one path, or several joined by "|", sent in that order), optional prefix (put before the
question), other columns copied. --video sends the frames of an item as ONE video input (frame list) instead of
separate images; the processor pads an odd frame count by repeating the last frame, the count used is recorded.
"""
import csv, json, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gi_vlm_perception import parse  # noqa: E402


def main():
    frames, out = sys.argv[1], sys.argv[2]
    arg = lambda k, d: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d   # noqa: E731
    root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    model_dir = arg("--model-dir", os.path.join(root, "Models/OpenEMMA/OpenEMMA/local/Qwen2-VL-7B-Instruct"))
    sizes, video = arg("--sizes", "1280,512").split(","), "--video" in sys.argv
    questions = json.load(open(arg("--questions", ""), encoding="utf-8"))
    items = list(csv.DictReader(open(frames, encoding="utf-8")))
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
            src = [Image.open(p).convert("RGB") for p in it["image"].split("|")]
            for size in sizes:
                s = int(size) if size != "native" else src[0].width
                imgs = [im if s >= im.width else im.resize((s, round(im.height * s / im.width)), Image.LANCZOS) for im in src]
                for q, (text, labels) in questions.items():
                    if (it["item_id"], size, q) in done:
                        continue
                    w, h = imgs[0].size
                    vis = [{"type": "video", "video": imgs, "resized_width": w // 28 * 28, "resized_height": h // 28 * 28}] if video \
                        else [{"type": "image", "image": im} for im in imgs]
                    msgs = [{"role": "user", "content": vis + [{"type": "text", "text": (it.get("prefix") or "") + text}]}]
                    rendered = proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
                    im, vid = process_vision_info(msgs)
                    inp = proc(text=[rendered], images=im, videos=vid, padding=True, return_tensors="pt").to(model.device)
                    t0 = time.perf_counter()
                    with torch.no_grad():
                        gen = model.generate(**inp, max_new_tokens=40, do_sample=False)
                    reply = proc.batch_decode([gen[0][inp.input_ids.shape[-1]:]], skip_special_tokens=True)[0].strip()
                    fh.write(json.dumps(dict({k: v for k, v in it.items() if k not in ("image", "prefix")}, size=size,
                                             image_wh=[w, h], n_images=len(imgs), input_kind="video" if video else "images",
                                             video_frames_used=(int(vid[0].shape[0]) if video else None), question=q, status="ok",
                                             reply=reply, answer=parse(reply, labels), input_tokens=int(inp.input_ids.shape[-1]),
                                             latency_s=round(time.perf_counter() - t0, 3))) + "\n")
                    fh.flush()
            print(it["item_id"], flush=True)


if __name__ == "__main__":
    main()
