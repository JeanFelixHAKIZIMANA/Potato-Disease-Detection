"""Step 4: evaluate the trained model on the held-out test set.

Outputs (in --run folder / eval_<split>):
  metrics.json            accuracy, macro/weighted P/R/F1, per-class metrics
  classification_report.txt
  confusion_matrix.png    counts and row-normalised
  misclassified.csv       every wrong prediction, for error analysis
  uncertainty.json        confidence threshold for "not sure" (tuned on VAL)
  summary.md              human-readable summary
Also measures CPU latency (batch 1) and model size.

Usage:
    python evaluate.py --data "D:/Potato_Dataset" --splits splits/splits.csv --run runs/mnv3
    python evaluate.py ... --split field      # real Rwandan field photos, if provided
"""
import argparse
import csv
import json
import time
from pathlib import Path

import numpy as np
import timm
import torch
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, precision_recall_fscore_support
from torch.utils.data import DataLoader

from common import SplitDataset, build_transforms, get_device, read_splits


def load_model(run_dir, device):
    ck = torch.load(Path(run_dir) / "best.pt", map_location=device)
    m = timm.create_model(ck["arch"], pretrained=False, num_classes=len(ck["classes"]))
    m.load_state_dict(ck["model"])
    return m.to(device).eval(), ck


@torch.no_grad()
def predict(model, rows, data_root, classes, img_size, device, batch=64, workers=2):
    ds = SplitDataset(rows, data_root, classes, build_transforms(img_size, False))
    dl = DataLoader(ds, batch_size=batch, shuffle=False, num_workers=workers)
    probs, ys = [], []
    for x, y in dl:
        probs.append(torch.softmax(model(x.to(device)), 1).cpu())
        ys.append(y)
    return torch.cat(probs).numpy(), torch.cat(ys).numpy()


def pick_threshold(probs, y, target_acc=0.95):
    """Lowest confidence threshold whose accepted predictions reach target accuracy."""
    conf, pred = probs.max(1), probs.argmax(1)
    table = []
    for t in np.round(np.arange(0.30, 0.991, 0.01), 2):
        keep = conf >= t
        cov = float(keep.mean())
        acc = float((pred[keep] == y[keep]).mean()) if keep.any() else 1.0
        table.append({"threshold": float(t), "coverage": round(cov, 4), "accuracy_on_accepted": round(acc, 4)})
    chosen = next((r for r in table if r["accuracy_on_accepted"] >= target_acc), table[-1])
    return chosen, table


def plot_cm(cm, classes, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    norm = cm / np.maximum(cm.sum(1, keepdims=True), 1)
    n = len(classes)
    fig, axes = plt.subplots(1, 2, figsize=(max(10, n * 1.6), max(4.5, n * 0.75)))
    for ax, mat, title, fmt in [(axes[0], cm, "Counts", "d"), (axes[1], norm, "Row-normalised (recall)", ".2f")]:
        ax.imshow(mat, cmap="Greens")
        ax.set_xticks(range(n), classes, rotation=40, ha="right")
        ax.set_yticks(range(n), classes)
        ax.set_xlabel("Predicted")
        ax.set_ylabel("True")
        ax.set_title(title)
        thr = mat.max() / 2
        for i in range(n):
            for j in range(n):
                ax.text(j, i, format(mat[i, j], fmt), ha="center", va="center",
                        color="white" if mat[i, j] > thr else "black", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def latency_ms(model, img_size, runs=50):
    model = model.cpu().eval()
    x = torch.randn(1, 3, img_size, img_size)
    with torch.no_grad():
        for _ in range(5):
            model(x)
        t = time.perf_counter()
        for _ in range(runs):
            model(x)
    return (time.perf_counter() - t) / runs * 1000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--splits", default="splits/splits.csv")
    ap.add_argument("--run", required=True)
    ap.add_argument("--split", default="test", help="test | field | val")
    ap.add_argument("--target-acc", type=float, default=0.95,
                    help="Accuracy required on predictions shown as confident")
    ap.add_argument("--workers", type=int, default=2)
    args = ap.parse_args()

    device = get_device()
    model, ck = load_model(args.run, device)
    classes, img_size = ck["classes"], ck["img_size"]
    rows = read_splits(args.splits)
    ev_rows = [r for r in rows if r["split"] == args.split]
    va_rows = [r for r in rows if r["split"] == "val"]
    if not ev_rows:
        raise SystemExit(f"No rows with split='{args.split}'")
    out = Path(args.run) / f"eval_{args.split}"
    out.mkdir(parents=True, exist_ok=True)

    probs, y = predict(model, ev_rows, args.data, classes, img_size, device, workers=args.workers)
    pred = probs.argmax(1)
    labels_idx = list(range(len(classes)))

    acc = accuracy_score(y, pred)
    p, r, f, s = precision_recall_fscore_support(y, pred, labels=labels_idx, zero_division=0)
    mp, mr, mf, _ = precision_recall_fscore_support(y, pred, average="macro", zero_division=0)
    wp, wr, wf, _ = precision_recall_fscore_support(y, pred, average="weighted", zero_division=0)
    cm = confusion_matrix(y, pred, labels=labels_idx)
    report = classification_report(y, pred, labels=labels_idx, target_names=classes, digits=4, zero_division=0)

    # Uncertainty threshold: tuned on VAL, reported on this split (avoids tuning on test)
    vprobs, vy = predict(model, va_rows, args.data, classes, img_size, device, workers=args.workers) if va_rows else (probs, y)
    chosen, table = pick_threshold(vprobs, vy, args.target_acc)
    t = chosen["threshold"]
    keep = probs.max(1) >= t
    unc = {
        "threshold_from_val": t,
        "target_accuracy": args.target_acc,
        f"{args.split}_coverage": round(float(keep.mean()), 4),
        f"{args.split}_accuracy_on_accepted": round(float((pred[keep] == y[keep]).mean()) if keep.any() else 0.0, 4),
        "val_table": table,
    }

    # Top confusions
    conf_pairs = sorted(((cm[i, j], classes[i], classes[j]) for i in labels_idx for j in labels_idx if i != j),
                        reverse=True)[:5]

    with open(out / "misclassified.csv", "w", newline="", encoding="utf-8") as fh:
        wr_ = csv.writer(fh)
        wr_.writerow(["path", "true", "pred", "confidence"])
        for row, yt, yp, pr in zip(ev_rows, y, pred, probs):
            if yt != yp:
                wr_.writerow([row["path"], classes[yt], classes[yp], round(float(pr.max()), 4)])

    n_params = sum(q.numel() for q in model.parameters())
    lat = latency_ms(model, img_size)
    metrics = {
        "split": args.split, "n_images": int(len(y)),
        "accuracy": round(acc, 4),
        "macro": {"precision": round(mp, 4), "recall": round(mr, 4), "f1": round(mf, 4)},
        "weighted": {"precision": round(wp, 4), "recall": round(wr, 4), "f1": round(wf, 4)},
        "per_class": {c: {"precision": round(float(p[i]), 4), "recall": round(float(r[i]), 4),
                          "f1": round(float(f[i]), 4), "support": int(s[i])} for i, c in enumerate(classes)},
        "confusion_matrix": cm.tolist(),
        "top_confusions": [{"true": a, "pred": b, "count": int(n)} for n, a, b in conf_pairs if n > 0],
        "params_millions": round(n_params / 1e6, 2),
        "fp32_size_mb": round(n_params * 4 / 1e6, 1),
        "cpu_latency_ms_batch1_pytorch": round(lat, 1),
    }
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    (out / "uncertainty.json").write_text(json.dumps(unc, indent=2), encoding="utf-8")
    (out / "classification_report.txt").write_text(report, encoding="utf-8")
    plot_cm(cm, classes, out / "confusion_matrix.png")

    worst = min(metrics["per_class"].items(), key=lambda kv: kv[1]["recall"])
    md = [f"# Evaluation on `{args.split}` ({len(y)} images)", "",
          f"- Accuracy: **{acc:.2%}** | Macro F1: **{mf:.2%}**",
          f"- Weakest class (recall): **{worst[0]}** at {worst[1]['recall']:.2%}",
          f"- Confidence threshold (tuned on val for {args.target_acc:.0%} accuracy): **{t:.2f}** "
          f"-> answers {unc[f'{args.split}_coverage']:.1%} of images confidently at "
          f"{unc[f'{args.split}_accuracy_on_accepted']:.2%} accuracy; the rest should say 'not sure'.",
          f"- Model: {ck['arch']}, {metrics['params_millions']}M params, ~{metrics['fp32_size_mb']} MB fp32, "
          f"{lat:.1f} ms/image on this PC's CPU", "", "## Per class", "", "```", report, "```", "",
          "## Top confusions", ""]
    md += [f"- {c['true']} -> {c['pred']}: {c['count']}" for c in metrics["top_confusions"]] or ["- none"]
    (out / "summary.md").write_text("\n".join(md), encoding="utf-8")

    print(report)
    print("\n".join(md[2:6]))
    print(f"\nSaved to {out.resolve()}")


if __name__ == "__main__":
    main()
