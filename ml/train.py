"""Step 3: transfer-learning training.

Stage 1: freeze the pretrained backbone, train only the new classifier head.
Stage 2: unfreeze everything, fine-tune with a small learning rate.
The best epoch is chosen by validation MACRO-F1 (treats rare diseases
as equally important as common ones), not by accuracy.

Usage:
    python train.py --data "D:/Potato_Dataset" --splits splits/splits.csv \
        --model mobilenetv3_large_100 --epochs 25 --out runs/mnv3
Mobile-friendly backbones (timm names):
    mobilenetv3_large_100  (default, ~5.5M params, fast on phones)
    tf_efficientnet_lite0  (~4.7M params, very TFLite-friendly)
    efficientnet_b0        (more accurate, a bit heavier)
"""
import argparse
import csv
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
import timm
import torch
import torch.nn as nn
from sklearn.metrics import f1_score
from torch.utils.data import DataLoader
from tqdm import tqdm

from common import SplitDataset, build_transforms, get_device, read_splits, seed_all


def run_epoch(model, loader, device, criterion, optimizer=None, scaler=None):
    train = optimizer is not None
    model.train(train)
    total, loss_sum, preds, gts = 0, 0.0, [], []
    for x, y in tqdm(loader, leave=False, desc="train" if train else "val"):
        x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
        with torch.set_grad_enabled(train), torch.autocast(device.type, enabled=scaler is not None):
            logits = model(x)
            loss = criterion(logits, y)
        if train:
            optimizer.zero_grad(set_to_none=True)
            if scaler:
                scaler.scale(loss).backward()
                scaler.step(optimizer)
                scaler.update()
            else:
                loss.backward()
                optimizer.step()
        loss_sum += loss.item() * x.size(0)
        total += x.size(0)
        preds.append(logits.argmax(1).cpu())
        gts.append(y.cpu())
    p, g = torch.cat(preds).numpy(), torch.cat(gts).numpy()
    return loss_sum / total, float((p == g).mean()), float(f1_score(g, p, average="macro"))


def set_backbone_trainable(model, trainable: bool):
    head = model.get_classifier()
    head_ids = {id(p) for p in head.parameters()}
    for p in model.parameters():
        p.requires_grad = trainable or id(p) in head_ids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--splits", default="splits/splits.csv")
    ap.add_argument("--labels", default=None, help="defaults to labels.json next to splits.csv")
    ap.add_argument("--model", default="mobilenetv3_large_100")
    ap.add_argument("--img-size", type=int, default=224)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--head-epochs", type=int, default=3)
    ap.add_argument("--epochs", type=int, default=25, help="fine-tune epochs after head stage")
    ap.add_argument("--lr-head", type=float, default=1e-3)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--patience", type=int, default=6)
    ap.add_argument("--workers", type=int, default=4, help="Use 0 if Windows DataLoader errors")
    ap.add_argument("--no-pretrained", action="store_true")
    ap.add_argument("--out", default="runs/exp")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    seed_all(args.seed)
    device = get_device()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    rows = read_splits(args.splits)
    labels_path = args.labels or Path(args.splits).with_name("labels.json")
    classes = json.loads(Path(labels_path).read_text(encoding="utf-8"))
    tr = [r for r in rows if r["split"] == "train"]
    va = [r for r in rows if r["split"] == "val"]
    print(f"Device: {device} | classes: {len(classes)} | train {len(tr)} | val {len(va)}")

    pin = device.type == "cuda"
    dl_tr = DataLoader(SplitDataset(tr, args.data, classes, build_transforms(args.img_size, True)),
                       batch_size=args.batch, shuffle=True, num_workers=args.workers,
                       pin_memory=pin, drop_last=len(tr) > args.batch,
                       persistent_workers=args.workers > 0)
    dl_va = DataLoader(SplitDataset(va, args.data, classes, build_transforms(args.img_size, False)),
                       batch_size=args.batch, shuffle=False, num_workers=args.workers,
                       pin_memory=pin, persistent_workers=args.workers > 0)

    # Class-balanced loss: weight ~ 1/sqrt(frequency) (gentler than 1/freq)
    cnt = Counter(r["label"] for r in tr)
    w = torch.tensor([1 / np.sqrt(max(cnt[c], 1)) for c in classes], dtype=torch.float32)
    w = w / w.mean()
    criterion = nn.CrossEntropyLoss(weight=w.to(device), label_smoothing=0.1)

    model = timm.create_model(args.model, pretrained=not args.no_pretrained, num_classes=len(classes))
    model.to(device)
    scaler = torch.amp.GradScaler("cuda") if device.type == "cuda" else None

    cfg = {**vars(args), "classes": classes, "mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225]}
    (out / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    hist_f = open(out / "history.csv", "w", newline="", encoding="utf-8")
    hist = csv.writer(hist_f)
    hist.writerow(["stage", "epoch", "train_loss", "train_acc", "train_macro_f1", "val_loss", "val_acc", "val_macro_f1", "secs"])

    best_f1, bad_epochs = -1.0, 0

    def evaluate_and_maybe_save(stage, ep, tr_stats, t0):
        nonlocal best_f1, bad_epochs
        vl, vacc, vf1 = run_epoch(model, dl_va, device, criterion)
        hist.writerow([stage, ep, *[round(v, 4) for v in tr_stats], round(vl, 4), round(vacc, 4), round(vf1, 4),
                       round(time.time() - t0, 1)])
        hist_f.flush()
        flag = ""
        if vf1 > best_f1:
            best_f1, bad_epochs, flag = vf1, 0, "  * saved"
            torch.save({"model": model.state_dict(), "arch": args.model, "classes": classes,
                        "img_size": args.img_size}, out / "best.pt")
        else:
            bad_epochs += 1
        print(f"[{stage} {ep}] train loss {tr_stats[0]:.3f} acc {tr_stats[1]:.3f} | "
              f"val loss {vl:.3f} acc {vacc:.3f} macroF1 {vf1:.3f}{flag}")

    # Stage 1: head only
    set_backbone_trainable(model, False)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr_head, weight_decay=1e-4)
    for ep in range(1, args.head_epochs + 1):
        t0 = time.time()
        evaluate_and_maybe_save("head", ep, run_epoch(model, dl_tr, device, criterion, opt, scaler), t0)

    # Stage 2: full fine-tune
    set_backbone_trainable(model, True)
    bad_epochs = 0
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(args.epochs, 1))
    for ep in range(1, args.epochs + 1):
        t0 = time.time()
        evaluate_and_maybe_save("finetune", ep, run_epoch(model, dl_tr, device, criterion, opt, scaler), t0)
        sched.step()
        if bad_epochs >= args.patience:
            print(f"Early stop: no val macro-F1 gain for {args.patience} epochs.")
            break

    hist_f.close()
    print(f"\nBest val macro-F1: {best_f1:.4f} -> {out / 'best.pt'}")


if __name__ == "__main__":
    main()
