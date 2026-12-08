"""Shared helpers for the Hinga potato-disease pipeline."""
import csv
import json
import os
import random
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from torch.utils.data import Dataset
from torchvision import transforms as T

IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


def seed_all(seed: int = 42):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def list_images(root: Path):
    """Yield (path, class_name). Class = first folder under root."""
    root = Path(root)
    found = []
    # os.walk(followlinks=True) so symlinked class folders (e.g. Kaggle inputs) work
    for dirpath, _, files in os.walk(root, followlinks=True):
        for f in files:
            p = Path(dirpath) / f
            if p.suffix.lower() in IMG_EXTS:
                rel = p.relative_to(root)
                if len(rel.parts) >= 2:
                    found.append((p, rel.parts[0]))
    yield from sorted(found)


def read_splits(csv_path):
    with open(csv_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_labels(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_transforms(img_size: int, train: bool):
    if train:
        return T.Compose([
            T.RandomResizedCrop(img_size, scale=(0.6, 1.0)),
            T.RandomHorizontalFlip(),
            T.RandomVerticalFlip(),
            T.RandomRotation(20),
            # Simulates field lighting / phone cameras.
            T.ColorJitter(0.3, 0.3, 0.3, 0.05),
            T.RandomApply([T.GaussianBlur(5, sigma=(0.1, 2.0))], p=0.2),
            T.ToTensor(),
            T.Normalize(MEAN, STD),
        ])
    return T.Compose([
        T.Resize(int(img_size * 1.14)),
        T.CenterCrop(img_size),
        T.ToTensor(),
        T.Normalize(MEAN, STD),
    ])


class SplitDataset(Dataset):
    def __init__(self, rows, data_root, classes, transform):
        self.rows = rows
        self.root = Path(data_root)
        self.cls_idx = {c: i for i, c in enumerate(classes)}
        self.tf = transform

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        r = self.rows[i]
        img = Image.open(self.root / r["path"]).convert("RGB")
        return self.tf(img), self.cls_idx[r["label"]]


def get_device():
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")
