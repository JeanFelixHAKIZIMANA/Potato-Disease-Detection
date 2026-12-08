"""Step 5: export the trained model for Android (LiteRT / TFLite) and ONNX.

The exported model is built to be easy to call from Flutter:
  input : float32 [1, H, W, 3]  RGB pixels in 0..255 (NHWC, no normalisation needed)
  output: float32 [1, num_classes] probabilities (softmax already applied)
Normalisation and softmax are baked into the graph, so the app only resizes
the photo to HxW and passes raw pixel values.

Files written to --run/export:
  hinga_potato_fp32.tflite     full precision
  hinga_potato_int8w.tflite    int8 weights (~4x smaller), usually same accuracy
  hinga_potato.onnx            portable backup format
  labels.txt                   one class per line, same order as outputs
  model_meta.json              input size, threshold, classes
A parity check compares every exported model against PyTorch.

LiteRT conversion (litert-torch / ai-edge-torch) runs on Linux / macOS / WSL2,
not native Windows. On Windows use WSL2 or Google Colab for this step only
(see README). ONNX export works everywhere.

Usage:
    python export.py --run runs/mnv3
"""
import argparse
import json
from pathlib import Path

import numpy as np
import timm
import torch
import torch.nn as nn

from common import MEAN, STD


class MobileWrapper(nn.Module):
    """NHWC 0..255 in -> probabilities out."""

    def __init__(self, net):
        super().__init__()
        self.net = net
        self.register_buffer("mean", torch.tensor(MEAN).view(1, 3, 1, 1) * 255.0)
        self.register_buffer("std", torch.tensor(STD).view(1, 3, 1, 1) * 255.0)

    def forward(self, x):
        x = x.permute(0, 3, 1, 2)
        x = (x - self.mean) / self.std
        return torch.softmax(self.net(x), dim=1)


def get_converter():
    for name in ("litert_torch", "ai_edge_torch"):
        try:
            return __import__(name)
        except ImportError:
            continue
    return None


def quantize_int8_weights(fp32_path, out_path):
    from ai_edge_quantizer import quantizer, recipe
    qt = quantizer.Quantizer(str(fp32_path))
    qt.load_quantization_recipe(recipe.dynamic_wi8_afp32())
    qt.quantize().export_model(str(out_path), overwrite=True)


def run_tflite(path, x):
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        import tensorflow as tf
        Interpreter = tf.lite.Interpreter
    it = Interpreter(model_path=str(path))
    it.allocate_tensors()
    inp, out = it.get_input_details()[0], it.get_output_details()[0]
    it.set_tensor(inp["index"], x)
    it.invoke()
    return it.get_tensor(out["index"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--skip-tflite", action="store_true")
    args = ap.parse_args()

    run = Path(args.run)
    ck = torch.load(run / "best.pt", map_location="cpu")
    classes, size = ck["classes"], ck["img_size"]
    net = timm.create_model(ck["arch"], pretrained=False, num_classes=len(classes))
    net.load_state_dict(ck["model"])
    model = MobileWrapper(net).eval()

    out = run / "export"
    out.mkdir(parents=True, exist_ok=True)
    (out / "labels.txt").write_text("\n".join(classes) + "\n", encoding="utf-8")

    thr = None
    unc = run / "eval_test" / "uncertainty.json"
    if unc.exists():
        thr = json.loads(unc.read_text(encoding="utf-8"))["threshold_from_val"]
    meta = {"arch": ck["arch"], "input_shape": [1, size, size, 3], "input_range": [0, 255],
            "input_layout": "NHWC RGB float32", "output": "softmax probabilities",
            "classes": classes, "confidence_threshold": thr}
    (out / "model_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    rng = np.random.default_rng(0)
    x_np = rng.uniform(0, 255, size=(1, size, size, 3)).astype(np.float32)
    x = torch.from_numpy(x_np)
    with torch.no_grad():
        ref = model(x).numpy()

    # ONNX
    onnx_path = out / "hinga_potato.onnx"
    torch.onnx.export(model, (x,), str(onnx_path), input_names=["image"], output_names=["probs"],
                      opset_version=17, dynamo=False)
    try:
        import onnxruntime as ort
        o = ort.InferenceSession(str(onnx_path)).run(None, {"image": x_np})[0]
        print(f"ONNX   max |diff| vs PyTorch: {np.abs(o - ref).max():.2e}  ({onnx_path.stat().st_size / 1e6:.1f} MB)")
    except ImportError:
        print("onnxruntime not installed; ONNX parity check skipped")

    if args.skip_tflite:
        return
    conv = get_converter()
    if conv is None:
        print("\nLiteRT converter not installed. Run this step in WSL2/Colab: pip install litert-torch")
        return

    fp32 = out / "hinga_potato_fp32.tflite"
    conv.convert(model, (x,)).export(str(fp32))
    t = run_tflite(fp32, x_np)
    print(f"TFLite fp32  max |diff|: {np.abs(t - ref).max():.2e}  ({fp32.stat().st_size / 1e6:.1f} MB)")

    try:
        q = out / "hinga_potato_int8w.tflite"
        quantize_int8_weights(fp32, q)
        tq = run_tflite(q, x_np)
        agree = int(tq.argmax() == ref.argmax())
        print(f"TFLite int8w max |diff|: {np.abs(tq - ref).max():.2e}  top-1 agrees: {bool(agree)}  "
              f"({q.stat().st_size / 1e6:.1f} MB)")
        print("  -> confirm int8 accuracy with: python evaluate_tflite.py (real test images)")
    except Exception as e:
        print(f"int8 quantisation skipped: {e}")

    print(f"\nExported to {out.resolve()}")


if __name__ == "__main__":
    main()
