"""Evidence handling: locking verified findings and exporting a .zip bundle.

Everything is written under ``data/evidence`` on the local disk. Bundles are only
created when the parent asks for one.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import bagit
import database
import paths


def sha256_of(path: Path) -> str | None:
    if not path or not path.exists():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def case_id(match: dict[str, Any]) -> str:
    return f"KIDGUARD-MATCH-{int(match['id']):06d}"


def reference_path(match: dict[str, Any]) -> Path | None:
    """The photo this finding was compared against.

    Quick scans delete their upload afterwards, so a finding carries its own
    copy; older findings still point at a photo in the vault.
    """
    copied = paths.from_rel(match.get("reference_rel"))
    if copied is not None and copied.exists():
        return copied
    photo = database.get_vault_photo(match.get("vault_photo_id")) or {}
    return paths.from_rel(photo.get("rel_path"))


TIER_TEXT = {
    "high_review": "strong lead — review this first",
    "borderline": "borderline — compare the two pictures before deciding",
    "visual_lead": "visual lead (experimental) — composition only, not identity",
}


def build_scoring_metadata(match: dict[str, Any]) -> dict[str, Any]:
    """Everything a reviewer needs to judge the score, not just read it."""
    settings = database.get_settings()
    gated: list[dict[str, Any]] = []
    raw_gated = match.get("gated_faces") or ""
    if raw_gated:
        try:
            gated = json.loads(raw_gated)
        except (TypeError, ValueError):
            gated = []
    return {
        "case_id": case_id(match),
        "generated_at": database.utcnow(),
        "review_tier": match.get("review_tier") or "",
        "review_tier_meaning": TIER_TEXT.get(match.get("review_tier") or "", "review"),
        "match_type": match.get("match_type"),
        "score_metric": match.get("score_metric") or "",
        "scoring_model": match.get("scoring_model") or "",
        "scores": {
            "best": match.get("best_score"),
            "second_best": match.get("second_best_score"),
            "margin": match.get("margin"),
            "centroid": None,
            "top_k_mean": None,
            "vault_size": match.get("vault_size"),
            "comparisons_count": match.get("comparisons_count"),
        },
        "faces": {
            "detected": match.get("faces_detected"),
            "scored": match.get("faces_scored"),
            "gated_out": len(gated),
            "gated": gated,
        },
        "thresholds_in_force": {
            "face_similarity_threshold": settings.get("face_similarity_threshold"),
            "high_review_threshold": settings.get("high_review_threshold"),
            "margin_floor": settings.get("margin_floor"),
            "phash_hamming_threshold": settings.get("phash_hamming_threshold"),
            "visual_similarity_threshold": settings.get("visual_similarity_threshold"),
        },
        "quality_gates_in_force": {
            "face_min_pixels": settings.get("face_min_pixels"),
            "face_min_sharpness": settings.get("face_min_sharpness"),
            "face_max_yaw": settings.get("face_max_yaw"),
            "face_max_pitch": settings.get("face_max_pitch"),
            "face_min_det_score": settings.get("face_min_det_score"),
            "max_faces_per_image": settings.get("max_faces_per_image"),
        },
        "interpretation": (
            "Scores are cosine similarities between local face embeddings, or hash "
            "distances, not probabilities. A strong lead clears the high-review "
            "threshold with a clear runner-up margin; a borderline finding does not. "
            "A visual lead compares composition only and is experimental."
        ),
        "calibration_note": (
            "Thresholds shipped with this build come from a small set of verified "
            "pairs. Run scripts/eval_face_calibration.py on your own labelled set "
            "before treating any threshold as calibrated for your child."
        ),
    }


def build_coverage_report(match: dict[str, Any]) -> dict[str, Any]:
    """How much of the page was actually read, and by which capture mode."""
    coverage: dict[str, Any] = {}
    raw = match.get("coverage_json") or ""
    if raw:
        try:
            coverage = json.loads(raw)
        except (TypeError, ValueError):
            coverage = {}
    tier = match.get("capture_tier") or "public"
    capture_mode = coverage.get("capture_mode") or "automated"
    preview_only = bool(coverage.get("public_preview_only"))
    warnings = list(coverage.get("warnings") or [])
    if preview_only:
        warnings.insert(
            0,
            "The site showed a login wall. Only its public preview (the picture it "
            "advertises for this URL) could be checked; the rest of the page needs "
            "an account, which KidGuard never uses.",
        )
    return {
        "case_id": case_id(match),
        "generated_at": database.utcnow(),
        "capture_mode": capture_mode,
        "public_preview_only": preview_only,
        "capture_method": _captured_via(match)["method"],
        "capture_tier": tier,
        "capture_policy": match.get("capture_policy") or "not recorded",
        "counters": {
            key: coverage.get(key)
            for key in (
                "candidates_found",
                "media_fetched",
                "media_decoded",
                "media_gated_out",
                "media_scored",
                "faces_detected",
                "faces_scored",
                "faces_gated_out",
                "expired_urls",
                "pages_scanned",
                "login_walls",
            )
            if key in coverage
        },
        "warnings": warnings,
        "honesty": (
            "A finding proves the matched picture was public at the recorded time. "
            "It does not prove the rest of the page was read: check the counters."
        ),
    }


def build_metadata(match: dict[str, Any]) -> dict[str, Any]:
    photo = database.get_vault_photo(match.get("vault_photo_id")) or {}
    reference = reference_path(match)
    matched = paths.from_rel(match.get("image_rel"))
    screenshot = paths.from_rel(match.get("screenshot_rel"))
    page_copy = paths.from_rel(match.get("snapshot_rel"))
    return {
        "case_id": case_id(match),
        "generated_at": database.utcnow(),
        "generator": "KidGuard Local (local-only open-source build)",
        "privacy_notice": (
            "This evidence bundle was generated on the owner's local computer. "
            "No photo, URL or metadata was uploaded to any cloud service."
        ),
        "child_reference_photo": {
            "vault_photo_id": match.get("vault_photo_id"),
            "filename": photo.get("filename") or "upload used for this scan",
            "perceptual_hash": photo.get("phash"),
            "faces_detected": photo.get("face_count"),
            "sha256": sha256_of(reference) if reference else None,
        },
        "found_at": {
            "platform": match.get("platform"),
            "account_or_site": match.get("account_name"),
            "watchlist_label": match.get("watchlist_label"),
            "page_title": match.get("page_title"),
            "page_url": match.get("page_url"),
            "domain": match.get("domain"),
            "image_url": match.get("image_url"),
            "discovered_at": match.get("discovered_at"),
            "captured_via": _captured_via(match),
            "capture_policy": match.get("capture_policy") or "not recorded",
        },
        "match_analysis": {
            "type": match.get("match_type"),
            "review_tier": match.get("review_tier") or "",
            "score": match.get("best_score"),
            "runner_up_score": match.get("second_best_score"),
            "margin": match.get("margin"),
            "confidence_percent": match.get("confidence"),
            "perceptual_hash_distance_out_of_64": match.get("phash_distance"),
            "pdq_hash_distance_out_of_256": match.get("pdq_distance"),
            "pdq_quality": match.get("pdq_quality"),
            "pdq_hash": match.get("pdq_hash") or None,
            "face_similarity": match.get("face_similarity"),
            "visual_similarity": match.get("visual_similarity"),
            "explanation": match.get("reason"),
        },
        "review": {
            "status": match.get("status"),
            "reviewed_at": match.get("reviewed_at"),
        },
        "files": {
            "scoring_metadata": "scoring_metadata.json",
            "coverage_report": "coverage_report.json",
            "screenshot": "screenshot.png" if screenshot else None,
            "matched_image": "matched_image.jpg" if matched else None,
            "reference_photo": "reference_photo.jpg" if reference else None,
            "page_snapshot": "page_snapshot.html" if page_copy else None,
            "screenshot_sha256": sha256_of(screenshot) if screenshot else None,
            "matched_image_sha256": sha256_of(matched) if matched else None,
            "page_snapshot_sha256": sha256_of(page_copy) if page_copy else None,
        },
    }


_TIER_TEXT = {
    "public": "the public page itself",
    "plugin": "the platform's public page/post plugin (no login)",
    "embed": "the platform's public embed view (no login)",
    "mobile": "the lightweight mobile view",
    "json": "the platform's public JSON listing (no login)",
    "manual": "an image URL the owner copied from their own browser",
}


def _captured_via(match: dict[str, Any]) -> dict[str, Any]:
    tier = match.get("capture_tier") or "public"
    return {
        "method": _TIER_TEXT.get(tier, tier),
        "tier": tier,
        "scanned_url": match.get("scan_url") or match.get("page_url"),
    }


def _score(value: Any) -> str:
    if value is None:
        return "not used for this match"
    if isinstance(value, (int, float)):
        return f"{value * 100:.1f}%" if value <= 1 else f"{value:.1f}"
    return str(value)


def build_report(match: dict[str, Any]) -> str:
    metadata = build_metadata(match)
    found = metadata["found_at"]
    analysis = metadata["match_analysis"]
    reference = metadata["child_reference_photo"]
    return "\n".join(
        [
            "KIDGUARD LOCAL — EVIDENCE REPORT",
            "=" * 60,
            f"Case ID ............. {metadata['case_id']}",
            f"Generated (UTC) ..... {metadata['generated_at']}",
            f"Review status ....... {metadata['review']['status']}",
            f"Reviewed at (UTC) ... {metadata['review']['reviewed_at'] or 'not reviewed'}",
            "",
            "WHO PUBLISHED THE PHOTO",
            f"  Account / site .... {found['account_or_site'] or 'unknown'}",
            f"  Platform .......... {found['platform'] or 'general web'}",
            f"  Watchlist label ... {found['watchlist_label'] or 'n/a'}",
            f"  Domain ............ {found['domain']}",
            "",
            "WHERE IT WAS PUBLISHED",
            f"  Page title ........ {found['page_title']}",
            f"  Page URL .......... {found['page_url']}",
            f"  Image URL ......... {found['image_url']}",
            f"  Discovered at ..... {found['discovered_at']}",
            f"  Captured via ...... {found['captured_via']['method']}",
            f"  robots.txt ........ {found['capture_policy']}",
            f"  Scanned URL ....... {found['captured_via']['scanned_url']}",
            "",
            "WHY IT MATCHED",
            f"  Match type ........ {analysis['type']}",
            f"  Review tier ....... {analysis['review_tier'] or 'not recorded'}"
            f" ({TIER_TEXT.get(analysis['review_tier'], 'review')})",
            f"  Score ............. {_score(analysis.get('score'))}"
            f" ({analysis.get('score_metric') or 'not recorded'})",
            f"  Runner-up ......... {_score(analysis.get('runner_up_score'))}"
            f" — margin {_score(analysis.get('margin'))}",
            f"  pHash distance .... {analysis['perceptual_hash_distance_out_of_64']} / 64 bits",
            f"  PDQ distance ...... {analysis['pdq_hash_distance_out_of_256']} / 256 bits",
            f"  PDQ quality ....... {_score(analysis.get('pdq_quality'))}",
            f"  Face similarity ... {_score(analysis['face_similarity'])}",
            f"  Visual similarity . {_score(analysis.get('visual_similarity'))}",
            f"  Explanation ....... {analysis['explanation']}",
            "",
            "REFERENCE PHOTO",
            f"  Vault photo ID .... {reference['vault_photo_id']}",
            f"  File name ......... {reference['filename']}",
            f"  SHA-256 ........... {reference['sha256']}",
            "",
            "COVERAGE (how much of the page was read)",
            "  See coverage_report.json for capture mode and exact counters.",
            "",
            "FILES IN THIS BUNDLE",
            f"  screenshot.png ....... full-page screenshot proof (SHA-256 {metadata['files']['screenshot_sha256']})",
            f"  matched_image.jpg .... local copy of the found image (SHA-256 {metadata['files']['matched_image_sha256']})",
            "  reference_photo.jpg .. the approved vault photo used for comparison",
            "  page_snapshot.html ... offline copy of the page, images inlined"
            f" (SHA-256 {metadata['files']['page_snapshot_sha256'] or 'not captured'})",
            "  metadata.json ........ machine-readable version of this report",
            "  scoring_metadata.json  thresholds, gates, model and runner-up margin",
            "  coverage_report.json . capture mode, counters and warnings",
            "",
            metadata["privacy_notice"],
            "",
        ]
    )


def build_summary(match: dict[str, Any]) -> str:
    """One screen of plain English: who, where, when, how sure, what next."""
    metadata = build_metadata(match)
    found = metadata["found_at"]
    analysis = metadata["match_analysis"]
    coverage = build_coverage_report(match)
    tier = TIER_TEXT.get(analysis["review_tier"], "needs your review")
    score = analysis.get("confidence_percent")
    lines = [
        "KIDGUARD LOCAL — PROOF PACK",
        "=" * 60,
        "",
        "WHAT THIS IS",
        "  A local record of a public web page that showed a picture matching your",
        "  child's vault photo. Every comparison happened on your own computer.",
        "",
        "WHO",
        f"  Account or site: {found['account_or_site'] or 'unknown'}",
        f"  Platform:        {found['platform'] or 'general web'}",
        f"  Domain:          {found['domain']}",
        "",
        "WHERE",
        f"  Page:  {found['page_url']}",
        f"  Title: {found['page_title'] or 'no title'}",
        f"  Image: {found['image_url']}",
        "",
        "WHEN",
        f"  Found: {found['discovered_at']}",
        f"  Method: {coverage['capture_method']} ({coverage['capture_mode']})",
        "",
        "WHY IT MATCHED",
        f"  Kind of match: {analysis['type']}",
        f"  Confidence: {score if score is not None else 'not recorded'}% — {tier}",
        f"  In plain words: {analysis['explanation']}",
        "",
        "HOW SURE TO BE",
        "  The score is a similarity measurement, not a probability. Look at the two",
        "  pictures side by side before you decide. If this is not your child, press",
        '  "Not this person" in KidGuard so the same picture is never flagged again.',
        "",
        "HOW MUCH OF THE PAGE WAS READ",
        f"  Capture mode: {coverage['capture_mode']}",
        f"  Public preview only: {'yes' if coverage['public_preview_only'] else 'no'}",
        f"  Pages scanned: {coverage['counters'].get('pages_scanned', 'not recorded')}",
        f"  Pictures scored: {coverage['counters'].get('media_scored', 'not recorded')}",
        f"  Login walls hit: {coverage['counters'].get('login_walls', 'not recorded')}",
        "",
        "WHAT IS IN THIS PACK",
        "  screenshot.png ....... the whole page as it looked when the match was found",
        "  matched_image.jpg .... a local copy of the picture that matched",
        "  reference_photo.jpg .. the vault photo it was compared with",
        "  metadata.json ........ machine-readable record",
        "  report.txt ........... the long-form report",
        "  scoring_metadata.json  thresholds, gates and runner-up margin",
        "  coverage_report.json . capture mode, counters and warnings",
        "",
        coverage["honesty"],
        "",
        "This pack was built on your computer. No photo or URL was uploaded anywhere.",
        "",
    ]
    return "\n".join(lines)


def _copy_if_exists(source: str | None, destination: Path) -> bool:
    path = paths.from_rel(source)
    if path is None or not path.exists():
        return False
    if path.resolve() == destination.resolve():
        return True
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, destination)
    return True


def lock_verified_evidence(match: dict[str, Any]) -> dict[str, Any]:
    """Copy evidence into the immutable verified folder and refresh the report."""
    target_dir = paths.verified_evidence_dir() / f"match_{int(match['id'])}"
    target_dir.mkdir(parents=True, exist_ok=True)

    _copy_if_exists(match.get("screenshot_rel"), target_dir / "screenshot.png")
    _copy_if_exists(match.get("snapshot_rel"), target_dir / "page_snapshot.html")
    _copy_if_exists(match.get("image_rel"), target_dir / "matched_image.jpg")
    reference = reference_path(match)
    if reference is not None:
        _copy_if_exists(paths.to_rel(reference), target_dir / "reference_photo.jpg")

    fresh = database.get_match(int(match["id"])) or match
    fresh["status"] = "verified"
    (target_dir / "metadata.json").write_text(
        json.dumps(build_metadata(fresh), indent=2), encoding="utf-8"
    )
    (target_dir / "report.txt").write_text(build_report(fresh), encoding="utf-8")
    write_scoring_files(target_dir, fresh)

    return (
        database.update_match(
            int(match["id"]),
            image_rel=paths.to_rel(target_dir / "matched_image.jpg")
            if (target_dir / "matched_image.jpg").exists()
            else match.get("image_rel"),
            screenshot_rel=paths.to_rel(target_dir / "screenshot.png")
            if (target_dir / "screenshot.png").exists()
            else match.get("screenshot_rel"),
            evidence_dir=paths.to_rel(target_dir),
        )
        or fresh
    )


BAG_PAYLOAD = (
    "SUMMARY.txt",
    "screenshot.png",
    "matched_image.jpg",
    "reference_photo.jpg",
    "page_snapshot.html",
    "metadata.json",
    "scoring_metadata.json",
    "coverage_report.json",
    "report.txt",
)


def write_scoring_files(target_dir: Path, match: dict[str, Any]) -> None:
    (target_dir / "SUMMARY.txt").write_text(build_summary(match), encoding="utf-8")
    (target_dir / "scoring_metadata.json").write_text(
        json.dumps(build_scoring_metadata(match), indent=2), encoding="utf-8"
    )
    (target_dir / "coverage_report.json").write_text(
        json.dumps(build_coverage_report(match), indent=2), encoding="utf-8"
    )


def _write_bag(target_dir: Path, match: dict[str, Any]) -> Path:
    """Lay the evidence out as a BagIt bag.

    BagIt is what libraries, archives and courts already accept: a payload plus
    a checksum manifest, so a bundle that was altered in transit fails to
    validate instead of quietly passing as evidence.
    """
    bag_root = target_dir / case_id(match)
    if bag_root.exists():
        shutil.rmtree(bag_root)
    bag_root.mkdir(parents=True)
    # make_bag() moves whatever sits in the bag root into its data/ payload, so
    # the files are copied in flat and end up under data/ with a manifest.
    for name in BAG_PAYLOAD:
        source = target_dir / name
        if source.exists():
            shutil.copy2(source, bag_root / name)
    bagit.make_bag(
        str(bag_root),
        {
            "Source-Organization": "KidGuard Local",
            "External-Description": f"{case_id(match)} evidence bundle",
            "Bagging-Date": database.utcnow()[:10],
            "Bag-Software-Agent": "KidGuard Local (local-only open-source build)",
        },
    )
    return bag_root


def _ots_binary() -> str | None:
    found = shutil.which("ots")
    if found:
        return found
    beside_interpreter = Path(sys.executable).with_name("ots")
    return str(beside_interpreter) if beside_interpreter.exists() else None


def notarize(path: Path) -> Path | None:
    """Anchor a bundle in Bitcoin via OpenTimestamps. Only a digest leaves."""
    binary = _ots_binary()
    if binary is None or not path.exists():
        return None
    proof = path.with_suffix(path.suffix + ".ots")
    if proof.exists():
        return proof
    try:
        subprocess.run(  # noqa: S603 - fixed argument list, no shell
            [binary, "stamp", path.name],
            cwd=path.parent,
            timeout=120,
            check=True,
            capture_output=True,
        )
    except Exception:
        return None
    return proof if proof.exists() else None


def build_bundle(match: dict[str, Any]) -> Path:
    """Zip the evidence for one finding (rebuilds the report each time).

    A pack can be downloaded at any time — a parent may want to show it to a
    school before deciding anything. Only a finding the parent marked as a leak
    is copied into the locked ``verified`` folder; downloading never changes the
    review status by itself.
    """
    fresh = database.get_match(int(match["id"])) or match
    locked = fresh.get("status") == "verified"
    if locked:
        target_dir = paths.verified_evidence_dir() / f"match_{int(fresh['id'])}"
        if not target_dir.exists():
            locked_match = lock_verified_evidence(fresh)
            target_dir = (
                paths.verified_evidence_dir() / f"match_{int(locked_match['id'])}"
            )
    else:
        target_dir = paths.bundle_dir() / "work" / f"match_{int(fresh['id'])}"
        target_dir.mkdir(parents=True, exist_ok=True)
        _copy_if_exists(fresh.get("screenshot_rel"), target_dir / "screenshot.png")
        _copy_if_exists(fresh.get("snapshot_rel"), target_dir / "page_snapshot.html")
        _copy_if_exists(fresh.get("image_rel"), target_dir / "matched_image.jpg")
        reference = reference_path(fresh)
        if reference is not None:
            _copy_if_exists(paths.to_rel(reference), target_dir / "reference_photo.jpg")
    (target_dir / "metadata.json").write_text(
        json.dumps(build_metadata(fresh), indent=2), encoding="utf-8"
    )
    (target_dir / "report.txt").write_text(build_report(fresh), encoding="utf-8")
    write_scoring_files(target_dir, fresh)

    bag_root = _write_bag(target_dir, fresh)

    paths.bundle_dir().mkdir(parents=True, exist_ok=True)
    bundle_path = paths.bundle_dir() / f"{case_id(fresh)}_evidence.zip"
    with zipfile.ZipFile(bundle_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(bag_root.rglob("*")):
            if file.is_file():
                archive.write(file, arcname=str(file.relative_to(bag_root.parent)))
    database.update_match(int(match["id"]), bundle_rel=paths.to_rel(bundle_path))
    if not locked:
        shutil.rmtree(target_dir, ignore_errors=True)

    if database.get_settings().get("notarize_bundles"):
        proof = notarize(bundle_path)
        if proof is not None:
            database.update_match(int(match["id"]), ots_rel=paths.to_rel(proof))
    return bundle_path


def clear_pending_findings() -> int:
    """Start a new search from a blank list.

    Pending findings belong to the previous search and would only clutter the
    new one, so they go — with their evidence copies, which are still in
    ``evidence/pending``. Verified leaks keep their locked evidence and false
    positives stay in the ignore list, because the parent made a decision on
    those.
    """
    removed = 0
    for match in database.list_matches(status="pending"):
        remove_evidence(match)
        if database.delete_match(int(match["id"])):
            removed += 1
    return removed


def clear_scratch_files() -> int:
    """Delete what a finished search left behind, so a reset is a clean slate.

    Only scratch space: the downloaded candidates in ``tmp_scan`` and any
    screenshots in ``evidence/pending`` that no remaining finding points at.
    Verified evidence lives in its own locked folder and is never touched here.
    """
    removed = 0
    for directory in (paths.tmp_scan_dir(), paths.pending_evidence_dir()):
        if not directory.exists():
            continue
        for path in directory.rglob("*"):
            if path.is_file():
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
    return removed


def remove_evidence(match: dict[str, Any]) -> None:
    target_dir = paths.verified_evidence_dir() / f"match_{int(match['id'])}"
    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    for rel in (
        match.get("image_rel"),
        match.get("screenshot_rel"),
        match.get("reference_rel"),
    ):
        path = paths.from_rel(rel)
        if path and path.exists() and paths.pending_evidence_dir() in path.parents:
            path.unlink(missing_ok=True)
    bundle_path = paths.bundle_dir() / f"{case_id(match)}_evidence.zip"
    bundle_path.unlink(missing_ok=True)
