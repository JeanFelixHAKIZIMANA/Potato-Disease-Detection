"""Predict one or more photos with the trained PyTorch model.

Usage:
    python predict.py --run runs/mnv3 photo1.jpg photo2.jpg
"""
import argparse
import json
from pathlib import Path

import torch
from PIL import Image

from common import build_transforms
from evaluate import load_model


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("images", nargs="+")
    ap.add_argument("--threshold", type=float, default=None, help="defaults to value tuned in evaluate.py")
    args = ap.parse_args()

    model, ck = load_model(args.run, torch.device("cpu"))
    thr = args.threshold
    unc = Path(args.run) / "eval_test" / "uncertainty.json"
    if thr is None:
        thr = json.loads(unc.read_text())["threshold_from_val"] if unc.exists() else 0.7
    tf = build_transforms(ck["img_size"], False)

    for path in args.images:
        x = tf(Image.open(path).convert("RGB"))[None]
        with torch.no_grad():
            probs = torch.softmax(model(x), 1)[0]
        top = probs.topk(min(3, len(probs)))
        best_p, best_i = float(top.values[0]), int(top.indices[0])
        verdict = ck["classes"][best_i] if best_p >= thr else "NOT SURE - retake photo / ask extension officer"
        alts = ", ".join(f"{ck['classes'][int(i)]} {float(v):.0%}" for v, i in zip(top.values, top.indices))
        print(f"{path}: {verdict}  (top: {alts}; threshold {thr:.2f})")


if __name__ == "__main__":
    main()
