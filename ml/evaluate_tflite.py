"""Step 6: check the exported .tflite model on real test images.

Confirms the mobile model (esp. int8) keeps the PyTorch accuracy, using the
same preprocessing the Flutter app will do: resize -> center crop -> raw 0..255.

Usage:
    python evaluate_tflite.py --data "D:/Potato_Dataset" --splits splits/splits.csv \
        --model runs/mnv3/export/hinga_potato_int8w.tflite
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image
from sklearn.metrics import accuracy_score, f1_score

from common import read_splits


def load_interpreter(path):
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        import tensorflow as tf
        Interpreter = tf.lite.Interpreter
    it = Interpreter(model_path=str(path), num_threads=4)
    it.allocate_tensors()
    return it


def preprocess(path, size):
    img = Image.open(path).convert("RGB")
    s = int(size * 1.14)
    w, h = img.size
    scale = s / min(w, h)
    img = img.resize((round(w * scale), round(h * scale)), Image.BILINEAR)
    w, h = img.size
    l, t = (w - size) // 2, (h - size) // 2
    img = img.crop((l, t, l + size, t + size))
    return np.asarray(img, dtype=np.float32)[None]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--splits", default="splits/splits.csv")
    ap.add_argument("--model", required=True)
    ap.add_argument("--split", default="test")
    args = ap.parse_args()

    meta = json.loads((Path(args.model).parent / "model_meta.json").read_text(encoding="utf-8"))
    classes, size = meta["classes"], meta["input_shape"][1]
    rows = [r for r in read_splits(args.splits) if r["split"] == args.split]
    it = load_interpreter(args.model)
    inp, out = it.get_input_details()[0]["index"], it.get_output_details()[0]["index"]

    y, p, times = [], [], []
    for r in rows:
        x = preprocess(Path(args.data) / r["path"], size)
        t = time.perf_counter()
        it.set_tensor(inp, x)
        it.invoke()
        times.append(time.perf_counter() - t)
        p.append(int(it.get_tensor(out)[0].argmax()))
        y.append(classes.index(r["label"]))

    print(f"{Path(args.model).name} on {len(rows)} '{args.split}' images")
    print(f"Accuracy {accuracy_score(y, p):.4f} | macro F1 {f1_score(y, p, average='macro'):.4f} | "
          f"median latency {np.median(times) * 1000:.1f} ms (this PC, 4 threads)")


if __name__ == "__main__":
    main()
