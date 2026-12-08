"""Step 0: merge several datasets into one, with unified class names and
duplicates removed.

Input: a JSON class map  {"Late_Blight": ["/path/a/Late_blight", "/path/b/late"], ...}
Output (--out):
  <out>/<Class>/<source>__<n>.<ext>   links to the kept images (no copying)
  manifest.csv                        every input image: kept or why it was dropped
  dedup_report.json                   counts per class / per source / per reason
  conflicts.json                      same picture found under different labels (all dropped)
  embed_groups.json                   look-alike images (CNN similarity); kept, but forced
                                      into the same train/val/test split (pass to split_dataset.py)

Duplicate rules
  1. Exact copy (same bytes)                       -> keep one
  2. Same picture flipped / rotated 90-180-270, or
     re-saved / resized / brightness-changed
     (perceptual hash, flip/rotation invariant)    -> keep one (largest resolution)
  3. Any of the above but with DIFFERENT labels    -> drop all, list in conflicts.json
  4. --embed: very similar by CNN features (zoom, shear, shift copies from
     pre-augmented datasets)                       -> keep, but grouped for the split
     (or removed with --embed-remove)

Usage:
    python merge_datasets.py --map class_map.json --out merged --embed
"""
import argparse
import csv
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

import imagehash
import numpy as np
from PIL import Image, ImageOps
from tqdm import tqdm

from common import IMG_EXTS
from inspect_dataset import UnionFind


def files_under(d):
    for dirpath, _, files in os.walk(d, followlinks=True):
        for f in sorted(files):
            if Path(f).suffix.lower() in IMG_EXTS:
                yield Path(dirpath) / f


def source_tag(d):
    """Short readable id of the dataset a folder comes from."""
    parts = Path(d).parts
    for anchor in ("input", "mendeley"):
        if anchor in parts:
            i = parts.index(anchor)
            if i + 1 < len(parts):
                tag = parts[i + 1]
                # Kaggle may nest as input/datasets/<owner>/<slug>
                if tag == "datasets" and i + 3 < len(parts):
                    tag = parts[i + 3]
                return re.sub(r"[^A-Za-z0-9]+", "-", tag).strip("-")[:30]
    return re.sub(r"[^A-Za-z0-9]+", "-", Path(d).parent.name)[:30] or "src"


def invariant_phash(im):
    """pHash that is the same for flipped / 90-degree-rotated copies."""
    best = None
    for flip in (False, True):
        base = ImageOps.mirror(im) if flip else im
        for k in range(4):
            h = int(str(imagehash.phash(base.rotate(90 * k, expand=True))), 16)
            best = h if best is None or h < best else best
    return best


def phash_clusters(hashes, max_dist):
    """Union images with Hamming distance <= max_dist (band bucketing; exact for max_dist <= 3)."""
    n = len(hashes)
    uf = UnionFind(n)
    for band in range(4):
        buckets = defaultdict(list)
        for i, v in enumerate(hashes):
            buckets[(v >> (16 * band)) & 0xFFFF].append(i)
        for idx in buckets.values():
            if len(idx) < 2 or len(idx) > 3000:
                continue
            for a in range(len(idx)):
                for b in range(a + 1, len(idx)):
                    i, j = idx[a], idx[b]
                    if bin(hashes[i] ^ hashes[j]).count("1") <= max_dist:
                        uf.union(i, j)
    groups = defaultdict(list)
    for i in range(n):
        groups[uf.find(i)].append(i)
    return list(groups.values())


def embed_clusters(paths, threshold, batch=128, pretrained=True):
    """Group images whose CNN embeddings have cosine similarity >= threshold."""
    import timm
    import torch
    from torch.utils.data import DataLoader, Dataset
    from common import build_transforms, get_device

    device = get_device()
    model = timm.create_model("mobilenetv3_large_100", pretrained=pretrained, num_classes=0).to(device).eval()
    tf = build_transforms(224, False)

    class DS(Dataset):
        def __len__(self):
            return len(paths)

        def __getitem__(self, i):
            return tf(Image.open(paths[i]).convert("RGB"))

    feats = []
    with torch.no_grad():
        for x in tqdm(DataLoader(DS(), batch_size=batch, num_workers=2), desc="Embedding"):
            feats.append(torch.nn.functional.normalize(model(x.to(device)), dim=1))
    f = torch.cat(feats)
    uf = UnionFind(len(paths))
    with torch.no_grad():
        for s in range(0, len(f), 1024):
            sim = f[s:s + 1024] @ f.T
            ii, jj = torch.nonzero(sim >= threshold, as_tuple=True)
            for i, j in zip((ii + s).tolist(), jj.tolist()):
                if i < j:
                    uf.union(i, j)
    groups = defaultdict(list)
    for i in range(len(paths)):
        groups[uf.find(i)].append(i)
    return [g for g in groups.values() if len(g) > 1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", required=True, help="JSON: {class: [folders]}")
    ap.add_argument("--out", default="merged")
    ap.add_argument("--phash-dist", type=int, default=3)
    ap.add_argument("--embed", action="store_true", help="also group look-alikes by CNN similarity")
    ap.add_argument("--embed-threshold", type=float, default=0.95)
    ap.add_argument("--embed-max-group", type=int, default=30,
                    help="ignore look-alike groups bigger than this (similar backgrounds, not copies)")
    ap.add_argument("--embed-remove", action="store_true", help="remove CNN look-alikes instead of grouping")
    ap.add_argument("--no-pretrained", action="store_true", help="testing only")
    args = ap.parse_args()

    cmap = json.loads(Path(args.map).read_text(encoding="utf-8"))
    out = Path(args.out)
    if out.exists():
        import shutil
        shutil.rmtree(out)
    out.mkdir(parents=True)

    # 1. Collect + hash
    recs, seen_paths = [], set()
    for cls, dirs in cmap.items():
        for d in ([dirs] if isinstance(dirs, str) else dirs):
            tag = source_tag(d)
            for p in files_under(d):
                rp = os.path.realpath(p)
                if rp in seen_paths:  # same file mapped twice
                    continue
                seen_paths.add(rp)
                recs.append({"src_path": str(p), "label": cls, "source": tag})

    good = []
    for r in tqdm(recs, desc="Hashing"):
        try:
            data = Path(r["src_path"]).read_bytes()
            with Image.open(r["src_path"]) as im:
                im = im.convert("RGB")
                r["w"], r["h"] = im.size
                r["md5"] = hashlib.md5(data).hexdigest()
                r["phash"] = invariant_phash(im)
            r["status"] = "kept"
            good.append(r)
        except Exception as e:
            r["status"], r["reason"] = "dropped", f"unreadable: {e}"

    # 2. Exact + perceptual duplicates
    uf = UnionFind(len(good))
    by_md5 = defaultdict(list)
    for i, r in enumerate(good):
        by_md5[r["md5"]].append(i)
    for idx in by_md5.values():
        for j in idx[1:]:
            uf.union(idx[0], j)
    for g in phash_clusters([r["phash"] for r in good], args.phash_dist):
        for j in g[1:]:
            uf.union(g[0], j)
    clusters = defaultdict(list)
    for i in range(len(good)):
        clusters[uf.find(i)].append(i)

    conflicts = []
    for idx in clusters.values():
        if len(idx) == 1:
            continue
        labels = {good[i]["label"] for i in idx}
        if len(labels) > 1:
            conflicts.append([{k: good[i][k] for k in ("src_path", "label", "source")} for i in idx])
            for i in idx:
                good[i]["status"], good[i]["reason"] = "dropped", "conflicting labels"
            continue
        keep = max(idx, key=lambda i: good[i]["w"] * good[i]["h"])
        for i in idx:
            if i != keep:
                exact = good[i]["md5"] == good[keep]["md5"]
                good[i]["status"] = "dropped"
                good[i]["reason"] = "exact duplicate" if exact else "near duplicate (flip/rotate/resave)"
                good[i]["dup_of"] = good[keep]["src_path"]

    # 3. Optional CNN look-alikes among kept images
    kept = [r for r in good if r["status"] == "kept"]
    embed_groups, skipped_big = [], 0
    class_count = Counter(r["label"] for r in kept)
    if args.embed and kept:
        for g in embed_clusters([r["src_path"] for r in kept], args.embed_threshold,
                                pretrained=not args.no_pretrained):
            # A real augmentation family is a handful of copies. A group that is a big share
            # of its class means "similar-looking photos", not copies: ignore it.
            cls_n = class_count[kept[g[0]]["label"]]
            if len(g) > min(args.embed_max_group, max(5, int(0.05 * cls_n))):
                skipped_big += 1
                continue
            if len({kept[i]["label"] for i in g}) > 1:
                continue  # different labels look alike: keep both, it's legit (same disease family etc.)
            if args.embed_remove:
                keep = max(g, key=lambda i: kept[i]["w"] * kept[i]["h"])
                for i in g:
                    if i != keep:
                        kept[i]["status"], kept[i]["reason"] = "dropped", "look-alike (CNN)"
                        kept[i]["dup_of"] = kept[keep]["src_path"]
            else:
                embed_groups.append([kept[i] for i in g])
        kept = [r for r in kept if r["status"] == "kept"]

    # 4. Write linked view
    n_per = Counter()
    for r in kept:
        cls_dir = out / r["label"]
        cls_dir.mkdir(exist_ok=True)
        n_per[(r["label"], r["source"])] += 1
        name = f"{r['source']}__{n_per[(r['label'], r['source'])]:06d}{Path(r['src_path']).suffix.lower()}"
        dst = cls_dir / name
        try:
            os.symlink(os.path.abspath(r["src_path"]), dst)
        except OSError:  # e.g. Windows without symlink rights
            import shutil
            shutil.copy2(r["src_path"], dst)
        r["merged_path"] = f"{r['label']}/{name}"

    eg = [[[r["merged_path"], r["label"]] for r in g] for g in embed_groups]
    (out.parent / "embed_groups.json").write_text(json.dumps(eg, indent=1), encoding="utf-8")
    (out.parent / "conflicts.json").write_text(json.dumps(conflicts, indent=1), encoding="utf-8")

    with open(out.parent / "manifest.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["src_path", "source", "label", "status", "reason", "dup_of",
                                           "merged_path", "w", "h", "md5"], extrasaction="ignore")
        w.writeheader()
        w.writerows(recs)

    report = {
        "input_images": len(recs),
        "kept": len(kept),
        "dropped_by_reason": dict(Counter(r.get("reason", "") for r in recs if r["status"] == "dropped")),
        "conflict_groups": len(conflicts),
        "kept_per_class": dict(sorted(Counter(r["label"] for r in kept).items())),
        "kept_per_source": dict(Counter(r["source"] for r in kept)),
        "input_per_source": dict(Counter(r["source"] for r in recs)),
        "embed_lookalike_groups": len(embed_groups),
        "embed_groups_ignored_too_big": skipped_big,
    }
    (out.parent / "dedup_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n=== MERGE + DEDUP ===")
    print(f"Input {report['input_images']} -> kept {report['kept']}")
    for k, v in report["dropped_by_reason"].items():
        print(f"  dropped: {k:<40} {v}")
    print(f"Conflicting-label groups: {len(conflicts)} (see conflicts.json)")
    print("Kept per class:")
    for k, v in report["kept_per_class"].items():
        print(f"  {k:<28}{v:>7}")
    print("Kept / input per source:")
    for k, v in report["input_per_source"].items():
        print(f"  {k:<40}{report['kept_per_source'].get(k, 0):>7} / {v}")
    if args.embed and not args.embed_remove:
        print(f"Look-alike groups (kept, same split): {len(embed_groups)} -> embed_groups.json"
              f" | ignored as too big: {skipped_big} (raise --embed-threshold if many)")


if __name__ == "__main__":
    main()
