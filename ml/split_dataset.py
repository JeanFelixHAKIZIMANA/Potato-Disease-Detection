"""Step 2: group-aware, stratified train / val / test split.

Images that belong together (same plant, farm, photo session, or simply
near-duplicates) are kept in the SAME split, so the test score is honest.

Group sources, combined:
  1. --group-regex : regex on the filename; group 1 is the group id.
                     e.g. "^(farm\\d+_plant\\d+)_" for farm03_plant12_001.jpg
  2. --group-depth : use sub-folders below the class folder as the group,
                     e.g. Late_Blight/<session_id>/img.jpg -> depth 1
  3. near_duplicates.json from inspect_dataset.py (always merged if present)
If none apply, each image is its own group.

Usage:
    python split_dataset.py --data "D:/Potato_Dataset" --out splits \
        --dups reports/near_duplicates.json --val 0.15 --test 0.15
"""
import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.model_selection import StratifiedGroupKFold

from common import list_images


def group_aware_split(labels, groups, frac, seed):
    """Return boolean mask selecting ~frac of samples, whole groups only."""
    n_splits = max(2, round(1 / frac))
    sgkf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)
    _, held = next(sgkf.split(np.zeros(len(labels)), labels, groups))
    mask = np.zeros(len(labels), dtype=bool)
    mask[held] = True
    return mask


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default="splits")
    ap.add_argument("--dups", nargs="+", default=["reports/near_duplicates.json"],
                    help="One or more near-duplicate cluster files (inspect / merge output)")
    ap.add_argument("--group-regex", default=None)
    ap.add_argument("--group-depth", type=int, default=0)
    ap.add_argument("--val", type=float, default=0.15)
    ap.add_argument("--test", type=float, default=0.15)
    ap.add_argument("--field-test", default=None,
                    help="Optional folder of real Rwandan field photos (same class sub-folders). "
                         "Kept entirely as a separate 'field' split, never trained on.")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    root = Path(args.data)
    items = [(p.relative_to(root).as_posix(), c) for p, c in list_images(root)]
    rx = re.compile(args.group_regex) if args.group_regex else None

    # Base group id per image
    gid = {}
    for rel, c in items:
        parts = rel.split("/")
        g = rel
        if args.group_depth and len(parts) > 2:
            g = "/".join(parts[: 1 + args.group_depth])
        if rx:
            m = rx.search(Path(rel).name)
            if m:
                g = f"{c}/{m.group(1)}"
        gid[rel] = g

    # Merge near-duplicate clusters into one group (union-find over group ids)
    parent, merged = {}, 0

    def find(x):
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    for dp in args.dups:
        dups_path = Path(dp)
        if not dups_path.exists():
            print(f"Note: {dups_path} not found (run inspect_dataset.py first for duplicate-safe splits).")
            continue
        for cluster in json.loads(dups_path.read_text(encoding="utf-8")):
            roots = [find(gid[r]) for r, _ in cluster if r in gid]
            for r in roots[1:]:
                a, b = find(r), find(roots[0])
                if a != b:
                    parent[a] = b
                    merged += 1
    gid = {k: find(v) for k, v in gid.items()}

    rels = [r for r, _ in items]
    labels = np.array([c for _, c in items])
    groups = np.array([gid[r] for r in rels])

    test_mask = group_aware_split(labels, groups, args.test, args.seed)
    rest = np.where(~test_mask)[0]
    val_rel = args.val / (1 - args.test)
    val_sub = group_aware_split(labels[rest], groups[rest], val_rel, args.seed + 1)
    split = np.array(["train"] * len(rels), dtype=object)
    split[test_mask] = "test"
    split[rest[val_sub]] = "val"

    # Sanity: no group crosses splits
    seen = defaultdict(set)
    for g, s in zip(groups, split):
        seen[g].add(s)
    leaks = sum(1 for v in seen.values() if len(v) > 1)
    assert leaks == 0, f"{leaks} groups leak across splits"

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [{"path": r, "label": l, "group": g, "split": s}
            for r, l, g, s in zip(rels, labels, groups, split)]

    if args.field_test:
        froot = Path(args.field_test)
        for p, c in list_images(froot):
            # absolute path so it can live outside --data
            rows.append({"path": str(p.resolve()), "label": c, "group": "field", "split": "field"})

    with open(out / "splits.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["path", "label", "group", "split"])
        w.writeheader()
        w.writerows(rows)

    classes = sorted(set(labels))
    (out / "labels.json").write_text(json.dumps(classes, indent=2), encoding="utf-8")

    print(f"Groups: {len(set(groups))} (merged {merged} via near-duplicates) | leaks: {leaks}")
    print(f"{'class':<30}{'train':>8}{'val':>8}{'test':>8}")
    tab = Counter((r["label"], r["split"]) for r in rows)
    for c in classes:
        print(f"{c:<30}{tab[(c, 'train')]:>8}{tab[(c, 'val')]:>8}{tab[(c, 'test')]:>8}")
    for c in classes:
        if tab[(c, "test")] == 0 or tab[(c, "val")] == 0:
            print(f"WARNING: class '{c}' has no val or test images - collect more or merge groups.")
    print(f"\nWrote {out / 'splits.csv'} and {out / 'labels.json'}")


if __name__ == "__main__":
    main()
