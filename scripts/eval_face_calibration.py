#!/usr/bin/env python3
"""Turn a labelled local photo set into an honest threshold.

Point this at a manifest of pairs you have labelled yourself — same child or
different child — and it reports the ROC/DET points, the false-positive rate at
each threshold, and the score/margin distributions. It refuses to pretend a
proxy set is the real thing: anything marked ``proxy_only`` stays labelled that
way in the output.

Manifest format (keep it outside the repository; it names private photos):

    {
      "proxy_only": true,
      "note": "public-domain adult pairs used as a stand-in",
      "pairs": [
        {"a": "/path/one.jpg", "b": "/path/two.jpg", "same": true, "person": "child-a"},
        {"a": "/path/one.jpg", "b": "/path/other.jpg", "same": false, "person": "child-b"}
      ]
    }

Usage:
    python scripts/eval_face_calibration.py --manifest ~/kidguard-labels.json \
        --json ~/kidguard-calibration.json
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "backend"))

import database  # noqa: E402
import vision_engine  # noqa: E402


def _best_face(path: Path):
    image = vision_engine.load_image(path)
    faces = vision_engine.scored_faces(vision_engine.detect_faces(image))
    if not faces:
        return None
    return max(faces, key=vision_engine._face_rank)


def _auc(points: list[dict[str, float]]) -> float:
    """Area under the ROC curve, with the (0,0) and (1,1) corners included.

    Without the corners a perfectly separated set integrates to zero, which is
    the opposite of what it means.
    """
    best_at_fpr: dict[float, float] = {0.0: 0.0, 1.0: 1.0}
    for row in points:
        fpr = float(row["false_positive_rate"])
        best_at_fpr[fpr] = max(
            best_at_fpr.get(fpr, 0.0), float(row["true_positive_rate"])
        )
    ordered = sorted(best_at_fpr.items())
    area = 0.0
    for (left_x, left_y), (right_x, right_y) in itertools.pairwise(ordered):
        area += (right_x - left_x) * (left_y + right_y) / 2
    return round(area, 4)


def evaluate(manifest: dict) -> dict:
    pairs = manifest.get("pairs") or []
    scored: list[dict] = []
    skipped: list[dict] = []
    for index, pair in enumerate(pairs):
        try:
            first = _best_face(Path(pair["a"]))
            second = _best_face(Path(pair["b"]))
        except Exception as exc:
            skipped.append({"pair": index, "reason": f"{type(exc).__name__}: {exc}"})
            continue
        if first is None or second is None:
            skipped.append(
                {
                    "pair": index,
                    "reason": "no face passed the quality gates on "
                    + ("a" if first is None else "b"),
                }
            )
            continue
        if first.dim != second.dim or first.model_id != second.model_id:
            skipped.append({"pair": index, "reason": "different model provenance"})
            continue
        similarity = vision_engine.cosine_similarity(first.embedding, second.embedding)
        scored.append(
            {
                "pair": index,
                "person": pair.get("person") or "",
                "same": bool(pair.get("same")),
                "similarity": round(float(similarity), 4),
            }
        )

    positives = [row["similarity"] for row in scored if row["same"]]
    negatives = [row["similarity"] for row in scored if not row["same"]]
    curve = []
    for step in range(30, 91, 2):
        threshold = step / 100
        tpr = (
            sum(1 for value in positives if value >= threshold) / len(positives)
            if positives
            else 0.0
        )
        fpr = (
            sum(1 for value in negatives if value >= threshold) / len(negatives)
            if negatives
            else 0.0
        )
        curve.append(
            {
                "threshold": round(threshold, 2),
                "true_positive_rate": round(tpr, 4),
                "false_positive_rate": round(fpr, 4),
            }
        )

    shipped = float(database.get_settings().get("face_similarity_threshold", 0.45))
    at_shipped = {
        "threshold": shipped,
        "true_positive_rate": round(
            sum(1 for value in positives if value >= shipped) / len(positives), 4
        )
        if positives
        else 0.0,
        "false_positive_rate": round(
            sum(1 for value in negatives if value >= shipped) / len(negatives), 4
        )
        if negatives
        else 0.0,
    }
    safe = [
        row
        for row in curve
        if row["false_positive_rate"] <= 0.01 and row["true_positive_rate"] > 0
    ]
    recommended = (
        max(safe, key=lambda row: (row["true_positive_rate"], -row["threshold"]))
        if safe
        else None
    )

    def _stats(values: list[float]) -> dict:
        if not values:
            return {"count": 0}
        ordered = sorted(values)
        return {
            "count": len(values),
            "min": ordered[0],
            "median": ordered[len(ordered) // 2],
            "max": ordered[-1],
        }

    return {
        "proxy_only": bool(manifest.get("proxy_only")),
        "note": manifest.get("note") or "",
        "pairs_scored": len(scored),
        "pairs_skipped": skipped,
        "same_person_scores": _stats(positives),
        "different_person_scores": _stats(negatives),
        "auc": _auc(curve) if positives and negatives else None,
        "shipped_threshold": shipped,
        "at_shipped_threshold": at_shipped,
        "recommended_threshold_fpr_1pct": recommended,
        "roc": curve,
        "margin_note": (
            "A single score is not a decision. Compare the runner-up margin shown "
            "on each finding: a 0.53 with a 0.02 margin is a coin toss, a 0.53 with "
            "a 0.20 margin is a clear winner."
        ),
    }


def _print_table(report: dict) -> None:
    tag = " (PROXY SET — not your child)" if report["proxy_only"] else ""
    print(
        f"pairs scored: {report['pairs_scored']}  skipped: {len(report['pairs_skipped'])}{tag}"
    )
    print(f"same-person scores: {report['same_person_scores']}")
    print(f"different-person scores: {report['different_person_scores']}")
    print(f"AUC: {report['auc']}")
    print(f"shipped threshold: {report['shipped_threshold']}")
    print(f"  at that threshold: {report['at_shipped_threshold']}")
    print(
        f"  best threshold with FPR <= 1%: {report['recommended_threshold_fpr_1pct']}"
    )
    print("\nthreshold  TPR   FPR")
    for row in report["roc"]:
        print(
            f"  {row['threshold']:>5.2f}  {row['true_positive_rate']:>4.2f}  "
            f"{row['false_positive_rate']:>4.2f}"
        )
    for item in report["pairs_skipped"][:5]:
        print(f"  skipped pair {item['pair']}: {item['reason']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not manifest.get("pairs"):
        print("The manifest has no pairs.", file=sys.stderr)
        return 2
    report = evaluate(manifest)
    _print_table(report)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nreport written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
