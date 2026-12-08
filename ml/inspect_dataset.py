"""Step 1: inspect the dataset.

Reports class counts, imbalance, formats, resolutions, unreadable files,
exact duplicates (MD5) and near-duplicates (perceptual hash), including
duplicates that appear under DIFFERENT labels (a label-quality red flag).

Usage:
    python inspect_dataset.py --data "D:/Potato_Dataset" --out reports
"""
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import imagehash
from PIL import Image
from tqdm import tqdm

from common import list_images


class UnionFind:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def near_duplicate_clusters(hashes, max_dist):
    """Cluster images whose pHash Hamming distance <= max_dist.

    Uses 4-band bucketing (pigeonhole) so it stays fast on ~100k images.
    Any pair within distance < 4 shares at least one identical 16-bit band.
    """
    n = len(hashes)
    uf = UnionFind(n)
    ints = [int(str(h), 16) for h in hashes]
    for band in range(4):
        buckets = defaultdict(list)
        for i, v in enumerate(ints):
            buckets[(v >> (16 * band)) & 0xFFFF].append(i)
        for idx in buckets.values():
            if len(idx) < 2 or len(idx) > 2000:
                continue
            for a in range(len(idx)):
                for b in range(a + 1, len(idx)):
                    i, j = idx[a], idx[b]
                    if bin(ints[i] ^ ints[j]).count("1") <= max_dist:
                        uf.union(i, j)
    clusters = defaultdict(list)
    for i in range(n):
        clusters[uf.find(i)].append(i)
    return [c for c in clusters.values() if len(c) > 1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="Root folder: one subfolder per class")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--phash-dist", type=int, default=3,
                    help="Max Hamming distance to call two images near-duplicates (0-3)")
    args = ap.parse_args()

    root = Path(args.data)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    items = list(list_images(root))
    if not items:
        raise SystemExit(f"No images found under {root}. Expected {root}/<class>/<image>.jpg")

    counts = Counter(c for _, c in items)
    formats, modes, sizes = Counter(), Counter(), []
    md5_map = defaultdict(list)
    phashes, ok_items, bad = [], [], []

    for p, c in tqdm(items, desc="Reading images"):
        rel = p.relative_to(root).as_posix()
        try:
            with Image.open(p) as im:
                im.load()
                formats[im.format] += 1
                modes[im.mode] += 1
                sizes.append(im.size)
                phashes.append(imagehash.phash(im.convert("RGB")))
            md5_map[hashlib.md5(p.read_bytes()).hexdigest()].append((rel, c))
            ok_items.append((rel, c))
        except Exception as e:  # corrupt / unreadable
            bad.append({"path": rel, "error": str(e)})

    exact_dups = [v for v in md5_map.values() if len(v) > 1]
    clusters = near_duplicate_clusters(phashes, args.phash_dist)
    near = [[ok_items[i] for i in c] for c in clusters]
    cross_label = [c for c in near if len({lbl for _, lbl in c}) > 1]

    ws = sorted(w for w, _ in sizes)
    hs = sorted(h for _, h in sizes)
    med = lambda v: v[len(v) // 2] if v else 0
    biggest, smallest = max(counts.values()), min(counts.values())

    report = {
        "data_root": str(root),
        "total_images": len(items),
        "readable_images": len(ok_items),
        "unreadable": bad,
        "classes": dict(sorted(counts.items())),
        "num_classes": len(counts),
        "imbalance_ratio_max_over_min": round(biggest / max(smallest, 1), 2),
        "formats": dict(formats),
        "color_modes": dict(modes),
        "resolution": {
            "width_min": ws[0] if ws else 0, "width_median": med(ws), "width_max": ws[-1] if ws else 0,
            "height_min": hs[0] if hs else 0, "height_median": med(hs), "height_max": hs[-1] if hs else 0,
            "distinct_sizes": len(set(sizes)),
        },
        "exact_duplicate_groups": len(exact_dups),
        "images_in_exact_duplicate_groups": sum(len(g) for g in exact_dups),
        "near_duplicate_groups": len(near),
        "images_in_near_duplicate_groups": sum(len(g) for g in near),
        "near_duplicate_groups_with_conflicting_labels": len(cross_label),
    }

    (out / "dataset_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "near_duplicates.json").write_text(json.dumps(near, indent=1), encoding="utf-8")
    (out / "conflicting_label_duplicates.json").write_text(json.dumps(cross_label, indent=1), encoding="utf-8")

    # Class distribution chart
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        names, vals = zip(*sorted(counts.items(), key=lambda x: -x[1]))
        plt.figure(figsize=(max(6, len(names) * 0.9), 4))
        plt.bar(names, vals, color="#3a7d44")
        plt.xticks(rotation=35, ha="right")
        plt.ylabel("Images")
        plt.title("Images per class")
        plt.tight_layout()
        plt.savefig(out / "class_distribution.png", dpi=150)
    except Exception as e:
        print("Chart skipped:", e)

    print("\n=== DATASET SUMMARY ===")
    print(f"Images: {len(items)} ({len(bad)} unreadable) | Classes: {len(counts)}")
    for k, v in sorted(counts.items(), key=lambda x: -x[1]):
        print(f"  {k:<30} {v:>7}  ({100 * v / len(items):.1f}%)")
    print(f"Imbalance (largest/smallest): {report['imbalance_ratio_max_over_min']}x")
    print(f"Formats: {dict(formats)}")
    r = report["resolution"]
    print(f"Resolution median: {r['width_median']}x{r['height_median']} ({r['distinct_sizes']} distinct sizes)")
    print(f"Exact duplicate groups: {len(exact_dups)}")
    print(f"Near-duplicate groups: {len(near)} ({report['images_in_near_duplicate_groups']} images)")
    print(f"  ...with conflicting labels: {len(cross_label)}  <- review these manually")
    print(f"\nReports written to {out.resolve()}")


if __name__ == "__main__":
    main()
