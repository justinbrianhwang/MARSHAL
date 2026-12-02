"""Candidate 8 (+4, 5): lightweight temporal gesture / role classifier on native-resolution, person-centred crops.

Input (operational at run time): K = 4 crops of ONE tracked person at t-0.75, t-0.5, t-0.25, t s, each a square
native-resolution crop around the detector box (side 2.2 x box height), resized to 64 x 64 (crops of far persons are
already about that size: no detail is invented; near persons are downscaled). Frame encoder = ImageNet ResNet18 (local
weights), temporal head on the 4 frame embeddings and their 3 successive differences (arm motion).
Outputs: gesture in {STOP, PROCEED, NONE, OTHER} and role in {AUTH, NONAUTH}, with softmax probabilities.

Training labels come from the scene trace (scoring/training only; they are never run-time inputs). The run-time track
is the tracker's; in training the director's crops are linked through the projected box (devset `crop_src`).
Split (by source, so no test episode or run is seen in training):
    train/val  S2E4 + DEV-2 + DEV-3 + ID-PILOT + ID-PILOT-2 + S4DEV (Stage-4 Town03 dev captures)  (validation = 15 % of these episodes, by episode hash)
    test       S3E4 (Stage-3 main runs; the legacy-pose block S3E4_legacy is reported separately)
Samples within 0.83 s after a truth gesture change are excluded from training and evaluation (the rendered pose is still moving) and
flagged `transition` in the evaluation output.

    <transfuser_ui python> c2_stage4/recog/gesture_net.py train   -> models/gesture_net.pt, TRAIN_LOG.txt
    <transfuser_ui python> c2_stage4/recog/gesture_net.py eval    -> GESTURE_NET_PRED.csv (every test sample)
"""
import csv
import os
import glob
import hashlib
import json
import random
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from PIL import Image

HERE = Path(__file__).resolve().parent
DEV = HERE / "devset"
MODELS = HERE / "models"
GEST = ["STOP", "PROCEED", "NONE", "OTHER"]
ROLE = ["AUTH", "NONAUTH"]
FACE = ["FACING", "TURNED"]       # body orientation w.r.t. the camera (truth: |yaw_rel| >= 135 / <= 100 deg)
K, DT, SIDE = 4, 0.25, 64
SAMPLE_TOLERANCE = 0.08
TRANSITION_EXCLUSION_S = (K - 1) * DT + SAMPLE_TOLERANCE
TRAIN_SRC = {"S2E4", "DEV-2", "DEV-3", "ID-PILOT", "ID-PILOT-2", "S4DEV"}
TEST_SRC = {"S3E4", "S3E4_legacy"}
HOLDOUT_SUFFIX = "_s103"
WEIGHTS = Path.home() / ".cache/torch/hub/checkpoints/resnet18-f37072fd.pth"
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def g_label(g):
    g = (g or "").upper()
    return g if g in ("STOP", "PROCEED") else ("NONE" if g in ("", "IDLE", "NONE", "NULL") else "OTHER")


def r_label(r):
    auth = str(r["authorized"]).lower() == "true" and r["authority"] in ("police", "flagger", "traffic_police_officer")
    return "AUTH" if auth else "NONAUTH"


def f_label(r):
    try:
        y = abs(float(r["yaw_rel"]))
    except (TypeError, ValueError):
        return -1
    return 0 if y >= 135 else (1 if y <= 100 else -1)


def is_transition(elapsed_s):
    return elapsed_s <= TRANSITION_EXCLUSION_S + 1e-9


def load_runtime_view():
    runtime = {}
    for path in sorted(glob.glob(str(DEV / "RT_*.csv"))):
        for row in csv.DictReader(open(path, encoding="utf-8")):
            key = tuple(row[name] for name in ("source", "episode", "frame", "role"))
            if key in runtime:
                raise ValueError(f"duplicate runtime-view key: {key}")
            runtime[key] = row
    return runtime


def load_samples(runtime_crops=False):
    rows = []
    for f in sorted(glob.glob(str(DEV / "SAMPLES_*.csv"))):
        rows += list(csv.DictReader(open(f, encoding="utf-8")))
    runtime = load_runtime_view() if runtime_crops else {}
    if runtime_crops:
        for r in rows:
            key = tuple(r[name] for name in ("source", "episode", "frame", "role"))
            rt = runtime.get(key)
            if rt is None:
                raise ValueError(f"missing runtime-view row: {key}")
            r.update(rt_detected=rt["rt_detected"] == "True", rt_crop_path=rt["rt_crop_path"],
                     rt_box=rt["rt_box"], rt_src=rt["rt_src"],
                     same_as_devset_crop=rt["same_as_devset_crop"] == "True")
    by = defaultdict(list)
    for r in rows:
        r["t"] = float(r["sim_time"])
        by[(r["source"], r["episode"], r["role"])].append(r)
    out = []
    for key, rr in by.items():
        rr.sort(key=lambda r: r["t"])
        last_g, t_change = None, -1e9
        crop_field = "rt_crop_path" if runtime_crops else "crop_path"
        crops = [sample for sample in rr if sample.get(crop_field)]
        ts = np.array([sample["t"] for sample in crops]) if crops else np.array([])
        for r in rr:
            if r["gesture"] != last_g:
                if last_g is not None:
                    t_change = r["t"]
                last_g = r["gesture"]
            r["transition"] = is_transition(r["t"] - t_change)
            if not r.get(crop_field):
                r["window"] = None
                out.append(r)
                continue
            win = []
            for k in range(K - 1, -1, -1):
                tt = r["t"] - k * DT
                j = int(np.argmin(np.abs(ts - tt)))
                if abs(ts[j] - tt) <= SAMPLE_TOLERANCE and ts[j] <= r["t"] + 1e-6:
                    win.append(crops[j][crop_field])
                else:
                    win.append(None)
            first = next(p for p in win if p)          # earlier frames missing (track just started): repeat oldest
            r["window"] = [p or first for p in win]
            r["window_complete"] = all(win)
            out.append(r)
    return out


def split_of(r):
    if r["source"] in TEST_SRC:
        return "test"
    if r["source"] == "S4DEV" and r["episode"].endswith(HOLDOUT_SUFFIX):
        return "holdout"            # Town03 dev seed never used for training, validation or thresholds
    if r["source"] in TRAIN_SRC:
        h = int(hashlib.sha256(r["episode"].encode()).hexdigest(), 16) % 100
        return "val" if h < 15 else "train"
    return "unused"


_cache = {}


def load_crop(p):
    a = _cache.get(p)
    if a is None:
        im = Image.open(DEV / p).convert("RGB").resize((SIDE, SIDE), Image.BILINEAR)
        a = ((np.asarray(im, np.float32) / 255.0 - MEAN) / STD).transpose(2, 0, 1)
        if len(_cache) < 400000:
            _cache[p] = a
    return a


class Net(nn.Module):
    def __init__(self, pretrained=True):
        super().__init__()
        import torchvision
        m = torchvision.models.resnet18(weights=None)
        if pretrained:
            m.load_state_dict(torch.load(WEIGHTS, map_location="cpu"))
        m.fc = nn.Identity()
        self.enc = m
        self.head = nn.Sequential(nn.Linear(512 * (2 * K - 1), 256), nn.ReLU(), nn.Dropout(0.2))
        self.g = nn.Linear(256, len(GEST))
        self.r = nn.Linear(256, len(ROLE))
        self.f = nn.Linear(256, len(FACE))

    def forward(self, x):                       # x: B, K, 3, H, W
        B = x.shape[0]
        f = self.enc(x.flatten(0, 1)).view(B, K, -1)
        d = f[:, 1:] - f[:, :-1]
        h = self.head(torch.cat([f.flatten(1), d.flatten(1)], 1))
        return self.g(h), self.r(h), self.f(h)


def batch(rows, aug=False):
    X = np.stack([np.stack([load_crop(p) for p in r["window"]]) for r in rows])
    X = torch.from_numpy(X)
    if aug:
        X = X * (1 + 0.2 * (torch.rand(len(rows), 1, 3, 1, 1) - 0.5)) + 0.2 * (torch.rand(len(rows), 1, 3, 1, 1) - 0.5)
        sh = random.randint(-4, 4), random.randint(-4, 4)
        X = torch.roll(X, shifts=sh, dims=(3, 4))
    yg = torch.tensor([GEST.index(g_label(r["gesture"])) for r in rows])
    yr = torch.tensor([ROLE.index(r_label(r)) for r in rows])
    yf = torch.tensor([f_label(r) for r in rows])
    return X, yg, yr, yf


def train(epochs=8, seed=0):
    random.seed(seed)
    torch.manual_seed(seed)
    S = [r for r in load_samples(runtime_crops=True) if r.get("window")]
    tr = [r for r in S if split_of(r) == "train" and not r["transition"]]
    va = [r for r in S if split_of(r) == "val" and not r["transition"]]
    dev = "cuda"
    net = Net().to(dev)
    cg = np.bincount([GEST.index(g_label(r["gesture"])) for r in tr], minlength=len(GEST)) + 1
    cr = np.bincount([ROLE.index(r_label(r)) for r in tr], minlength=len(ROLE)) + 1
    lg = nn.CrossEntropyLoss(weight=torch.tensor((cg.sum() / cg) / (cg.sum() / cg).mean(), dtype=torch.float32).to(dev))
    lr_ = nn.CrossEntropyLoss(weight=torch.tensor((cr.sum() / cr) / (cr.sum() / cr).mean(), dtype=torch.float32).to(dev))
    lf = nn.CrossEntropyLoss(ignore_index=-1)
    opt = torch.optim.AdamW(net.parameters(), lr=3e-4, weight_decay=1e-4)
    log = open(HERE / "TRAIN_LOG.txt", "w", encoding="utf-8")
    msg = f"train {len(tr)} val {len(va)} gest counts {dict(zip(GEST, cg - 1))} role counts {dict(zip(ROLE, cr - 1))}"
    print(msg, flush=True)
    log.write(msg + "\n")
    for ep in range(epochs):
        net.train()
        random.shuffle(tr)
        t0, tot = time.time(), 0.0
        for i in range(0, len(tr), 128):
            X, yg, yr, yf = batch(tr[i:i + 128], aug=True)
            X, yg, yr, yf = X.to(dev), yg.to(dev), yr.to(dev), yf.to(dev)
            og, orr, of = net(X)
            loss = lg(og, yg) + 0.5 * lr_(orr, yr) + (0.5 * lf(of, yf) if (yf >= 0).any() else 0.0)
            opt.zero_grad()
            loss.backward()
            opt.step()
            tot += float(loss) * len(yg)
        acc = evaluate(net, va)
        msg = f"epoch {ep} loss {tot / len(tr):.4f} val_gesture_acc {acc[0]:.3f} val_role_acc {acc[1]:.3f} {time.time() - t0:.0f}s"
        print(msg, flush=True)
        log.write(msg + "\n")
    MODELS.mkdir(exist_ok=True)
    checkpoint = {"state": net.state_dict(), "gest": GEST, "role": ROLE, "face": FACE, "K": K, "dt": DT,
                  "side": SIDE, "transition_exclusion_s": TRANSITION_EXCLUSION_S,
                  "train_sources": sorted(TRAIN_SRC), "seed": seed, "epochs": epochs}
    model_path = MODELS / "gesture_net.pt"
    candidate_path = MODELS / "gesture_net_dev2.pt"
    torch.save(checkpoint, model_path)
    shutil.copyfile(model_path, candidate_path)
    digest = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
    (MODELS / "gesture_net_dev2.sha256").write_text(
        f"{digest} *c2_stage4/recog/models/gesture_net_dev2.pt\n", encoding="utf-8")
    log.close()


@torch.no_grad()
def predict(net, rows, dev="cuda"):
    net.eval()
    P = []
    for i in range(0, len(rows), 256):
        X = batch(rows[i:i + 256])[0]
        og, orr, of = net(X.to(dev))
        P += list(zip(torch.softmax(og, 1).cpu().numpy(), torch.softmax(orr, 1).cpu().numpy(),
                      torch.softmax(of, 1).cpu().numpy()))
    return P


def evaluate(net, rows):
    if not rows:
        return (float("nan"), float("nan"))
    P = predict(net, rows)
    g = np.mean([GEST[int(np.argmax(p[0]))] == g_label(r["gesture"]) for p, r in zip(P, rows)])
    ro = np.mean([ROLE[int(np.argmax(p[1]))] == r_label(r) for p, r in zip(P, rows)])
    return g, ro


def eval_test():
    S = load_samples(runtime_crops=True)
    ck = torch.load(MODELS / os.environ.get("GNET_MODEL", "gesture_net.pt"), map_location="cpu")
    net = Net(pretrained=False)
    net.load_state_dict(ck["state"])
    net = net.to("cuda")
    te = [r for r in S if split_of(r) in ("test", "val", "holdout")]
    withw = [r for r in te if r.get("window")]
    P = dict(zip([id(r) for r in withw], predict(net, withw)))
    out = HERE / os.environ.get("GNET_OUT", "GESTURE_NET_PRED.csv")
    keys = ["split", "source", "episode", "frame", "role", "sim_time", "gesture", "authority", "authorized", "target", "dist_m",
            "proj_h_px", "det_full_h", "det_ms_h", "crop_src", "transition", "window_complete", "truth_g", "truth_r",
            "rt_detected", "rt_box", "rt_src", "rt_crop_path", "same_as_devset_crop",
            "pred_g", "p_STOP", "p_PROCEED", "p_NONE", "p_OTHER", "pred_r", "p_AUTH", "truth_f", "p_FACING", "yaw_rel", "occl"]
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for r in te:
            p = P.get(id(r))
            row = {k: r.get(k) for k in keys if k in r}
            row.update(split=split_of(r), truth_g=g_label(r["gesture"]), truth_r=r_label(r),
                       truth_f={0: "FACING", 1: "TURNED"}.get(f_label(r), ""))
            if p is not None:
                row.update(pred_g=GEST[int(np.argmax(p[0]))], pred_r=ROLE[int(np.argmax(p[1]))],
                           p_AUTH=round(float(p[1][0]), 4), p_FACING=round(float(p[2][0]), 4), **{f"p_{g}": round(float(x), 4) for g, x in zip(GEST, p[0])})
            else:
                row.update(pred_g="NOT_DETECTED", pred_r="NOT_DETECTED")
            w.writerow(row)
    print("wrote", out)


if __name__ == "__main__":
    {"train": train, "eval": eval_test}[sys.argv[1]]()
