#!/usr/bin/env python3
"""Measure the copy-detection pipeline instead of trusting it.

Generates deterministic synthetic edits of the local fixture photos — crops,
aspect shifts, resizes, blur, JPEG re-encoding, screenshot borders, flips and
rotations — then reports exactly how many edits pHash and PDQ find at each
threshold, and how often unrelated photos are flagged.

No network. No photos leave the machine. The output is a table you can paste
into an issue when a threshold needs defending.

Usage:
    python scripts/eval_copy_recall.py --json /tmp/copy_recall.json
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "backend"))

import database  # noqa: E402
import vision_engine  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

EDIT_NAMES = (
    "crop_5pct",
    "crop_10pct",
    "aspect_pad",
    "resize_50",
    "resize_200",
    "blur",
    "jpeg_q40",
    "screenshot_border",
    "flip",
    "rotate_90",
    "rotate_3deg",
    "watermark",
)


def _crop(image: Image.Image, fraction: float) -> Image.Image:
    dx = int(image.width * fraction)
    dy = int(image.height * fraction)
    return image.crop((dx, dy, image.width - dx, image.height - dy))


def _pad(image: Image.Image) -> Image.Image:
    canvas = Image.new("RGB", (int(image.width * 1.15), image.height), (24, 24, 24))
    canvas.paste(image, (0, 0))
    return canvas


def _resize(image: Image.Image, factor: float) -> Image.Image:
    return image.resize(
        (max(1, int(image.width * factor)), max(1, int(image.height * factor))),
        Image.LANCZOS,
    )


def _reencode(image: Image.Image, quality: int) -> Image.Image:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    buffer.seek(0)
    return Image.open(buffer).convert("RGB")


def _border(image: Image.Image) -> Image.Image:
    margin = max(8, image.width // 20)
    canvas = Image.new(
        "RGB", (image.width + margin * 2, image.height + margin * 2), (245, 245, 245)
    )
    canvas.paste(image, (margin, margin))
    return canvas


def _watermark(image: Image.Image) -> Image.Image:
    copy = image.copy()
    draw = ImageDraw.Draw(copy)
    draw.rectangle(
        [0, int(copy.height * 0.82), copy.width, copy.height], fill=(255, 255, 255)
    )
    draw.text((10, int(copy.height * 0.85)), "example.com", fill=(120, 120, 120))
    return copy


def make_edits(image: Image.Image) -> dict[str, Image.Image]:
    return {
        "crop_5pct": _crop(image, 0.05),
        "crop_10pct": _crop(image, 0.10),
        "aspect_pad": _pad(image),
        "resize_50": _resize(image, 0.5),
        "resize_200": _resize(image, 2.0),
        "blur": image.filter(ImageFilter.GaussianBlur(1.2)),
        "jpeg_q40": _reencode(image, 40),
        "screenshot_border": _border(image),
        "flip": image.transpose(Image.FLIP_LEFT_RIGHT),
        "rotate_90": image.rotate(90, expand=True),
        "rotate_3deg": image.rotate(3, expand=True, fillcolor=(255, 255, 255)),
        "watermark": _watermark(image),
    }


def _hash_of(image: Image.Image) -> dict:
    variants = vision_engine.hashes_with_orientations(image)
    pdq, quality = vision_engine.compute_pdq(image)
    return {
        "phash": variants.get("original"),
        "variants": list(variants.values()),
        "pdq": pdq,
        "pdq_quality": quality,
    }


def evaluate(fixtures: list[Path], unrelated: list[Path] | None = None) -> dict:
    """Measure recall on edits of `fixtures`, and FPR against every other photo.

    `unrelated` adds photos that must never match a fixture. Without them the
    false-positive rate rests on a single pair, which is an anecdote, not a
    rate; the report says so rather than printing a confident 0.00.
    """
    originals = []
    for path in fixtures:
        image = vision_engine.load_image(path)
        originals.append({"path": str(path), "hash": _hash_of(image), "edits": {}})
        for name, edited in make_edits(image).items():
            originals[-1]["edits"][name] = _hash_of(edited)

    positives: list[dict] = []
    for item in originals:
        base = item["hash"]
        for name, hashed in item["edits"].items():
            phash_distance = min(
                vision_engine.hamming_distance(base["phash"], candidate)
                for candidate in hashed["variants"]
            )
            positives.append(
                {
                    "photo": Path(item["path"]).name,
                    "edit": name,
                    "phash_distance": phash_distance,
                    "pdq_distance": vision_engine.pdq_distance(
                        base["pdq"], hashed["pdq"]
                    ),
                }
            )

    others = list(originals)
    for path in unrelated or []:
        image = vision_engine.load_image(path)
        others.append({"path": str(path), "hash": _hash_of(image), "edits": {}})

    negatives: list[dict] = []
    for index, first in enumerate(others):
        for second in others[index + 1 :]:
            negatives.append(
                {
                    "a": Path(first["path"]).name,
                    "b": Path(second["path"]).name,
                    "phash_distance": min(
                        vision_engine.hamming_distance(
                            first["hash"]["phash"], candidate
                        )
                        for candidate in second["hash"]["variants"]
                    ),
                    "pdq_distance": vision_engine.pdq_distance(
                        first["hash"]["pdq"], second["hash"]["pdq"]
                    ),
                }
            )

    phash_curve = []
    for threshold in range(0, 33, 2):
        hits = sum(1 for item in positives if item["phash_distance"] <= threshold)
        false_hits = sum(1 for item in negatives if item["phash_distance"] <= threshold)
        phash_curve.append(
            {
                "threshold_bits": threshold,
                "recall": round(hits / len(positives), 4) if positives else 0.0,
                "false_positive_rate": round(false_hits / len(negatives), 4)
                if negatives
                else 0.0,
            }
        )

    pdq_curve = []
    for percent in (2, 5, 10, 15, 20, 25, 30, 40):
        limit = vision_engine.PDQ_BITS * percent / 100.0
        hits = sum(
            1
            for item in positives
            if item["pdq_distance"] is not None and item["pdq_distance"] <= limit
        )
        false_hits = sum(
            1
            for item in negatives
            if item["pdq_distance"] is not None and item["pdq_distance"] <= limit
        )
        pdq_curve.append(
            {
                "threshold_percent": percent,
                "recall": round(hits / len(positives), 4) if positives else 0.0,
                "false_positive_rate": round(false_hits / len(negatives), 4)
                if negatives
                else 0.0,
            }
        )

    by_edit = {}
    for name in EDIT_NAMES:
        rows = [item for item in positives if item["edit"] == name]
        if not rows:
            continue
        by_edit[name] = {
            "phash_median_distance": sorted(item["phash_distance"] for item in rows)[
                len(rows) // 2
            ],
            "pdq_median_distance": sorted(
                item["pdq_distance"]
                for item in rows
                if item["pdq_distance"] is not None
            )[len(rows) // 2],
        }

    return {
        "fixtures": [Path(path).name for path in fixtures],
        "positive_pairs": len(positives),
        "negative_pairs": len(negatives),
        "phash_curve": phash_curve,
        "pdq_curve": pdq_curve,
        "by_edit": by_edit,
        "unrelated_photos": [Path(path).name for path in unrelated or []],
        "shipped_thresholds": {
            "phash_hamming_threshold": int(
                database.DEFAULT_SETTINGS["phash_hamming_threshold"]
            ),
            "pdq_threshold_percent": round(vision_engine.PDQ_MATCH_THRESHOLD * 100, 1),
        },
    }


def _print_table(report: dict) -> None:
    print(f"fixtures: {', '.join(report['fixtures'])}")
    if report.get("unrelated_photos"):
        print(f"unrelated: {', '.join(report['unrelated_photos'])}")
    print(
        f"positive pairs: {report['positive_pairs']}  "
        f"negative pairs: {report['negative_pairs']}"
    )
    if report["negative_pairs"] < 20:
        print(
            f"  ! {report['negative_pairs']} negative pair(s): the FPR column is an\n"
            "    anecdote at this size, not a rate. Point --negatives at a folder\n"
            "    of photos of other people to make it meaningful."
        )
    print(
        f"shipped: pHash <= {report['shipped_thresholds']['phash_hamming_threshold']} bits, "
        f"PDQ <= {report['shipped_thresholds']['pdq_threshold_percent']}% of bits"
    )
    print("\npHash (64-bit Hamming distance)")
    print(f"  {'threshold':>9}  {'recall':>7}  {'FPR':>7}")
    for row in report["phash_curve"]:
        print(
            f"  {row['threshold_bits']:>9}  {row['recall']:>7.2f}  "
            f"{row['false_positive_rate']:>7.2f}"
        )
    print("\nPDQ (percent of 256 bits)")
    print(f"  {'threshold':>9}  {'recall':>7}  {'FPR':>7}")
    for row in report["pdq_curve"]:
        print(
            f"  {row['threshold_percent']:>8}%  {row['recall']:>7.2f}  "
            f"{row['false_positive_rate']:>7.2f}"
        )
    print("\nmedian distance per edit")
    for name, row in report["by_edit"].items():
        print(
            f"  {name:<18} pHash {row['phash_median_distance']:>3}  "
            f"PDQ {row['pdq_median_distance']:>4}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=PROJECT_DIR / "backend" / "tests" / "fixtures",
        help="folder holding local photos to edit",
    )
    parser.add_argument("--limit", type=int, default=4, help="how many photos to use")
    parser.add_argument(
        "--negatives",
        type=Path,
        default=None,
        help="folder of unrelated photos that must never match a fixture",
    )
    parser.add_argument("--json", type=Path, default=None, help="write the report here")
    args = parser.parse_args(argv)

    fixtures = sorted(
        path
        for path in args.fixtures.iterdir()
        if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    )[: args.limit]
    if not fixtures:
        print(f"No photos found in {args.fixtures}", file=sys.stderr)
        return 2

    unrelated = []
    if args.negatives:
        unrelated = sorted(
            path
            for path in args.negatives.iterdir()
            if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
        )
        if not unrelated:
            print(f"No photos found in {args.negatives}", file=sys.stderr)
            return 2

    report = evaluate(fixtures, unrelated)
    _print_table(report)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nreport written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
