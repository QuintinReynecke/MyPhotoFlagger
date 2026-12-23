import uuid

import database
import numpy as np
import paths
import pytest
import vision_engine


def _add_photo(phash: str, faces=()):
    return database.add_vault_photo(
        filename="ref.jpg",
        rel_path=f"vault/ref_{uuid.uuid4().hex[:8]}.jpg",
        phash=phash,
        width=100,
        height=100,
        byte_size=1234,
        faces=faces,
    )


def _face(vector):
    return {
        "embedding": np.asarray(vector, dtype="float32"),
        "det_score": 0.9,
        "bbox": [0, 0, 10, 10],
    }


def test_default_settings_are_parent_friendly():
    settings = database.get_settings()
    # 0.45 rather than 0.55: a second photograph of the same person measured 0.52
    # on this engine, so the stricter default missed the case that matters.
    assert settings["face_similarity_threshold"] == 0.45
    assert settings["phash_hamming_threshold"] == 10
    assert settings["min_image_dimension"] == 150
    assert settings["max_faces_per_page"] == 400


def test_settings_are_clamped_to_safe_ranges():
    updated = database.update_settings(
        {
            "face_similarity_threshold": 0.99,
            "phash_hamming_threshold": 500,
            "min_image_dimension": 1,
        }
    )
    assert updated["face_similarity_threshold"] == 0.95
    assert updated["phash_hamming_threshold"] == 32
    assert updated["min_image_dimension"] == 32

    low = database.update_settings({"face_similarity_threshold": 0.1})
    assert low["face_similarity_threshold"] == 0.30


def test_unknown_setting_is_rejected():
    with pytest.raises(ValueError):
        database.update_settings({"nonsense": 1})


def test_settings_persist():
    database.update_settings({"face_similarity_threshold": 0.62})
    assert database.get_settings()["face_similarity_threshold"] == 0.62


def test_vault_photo_faces_and_index():
    photo = _add_photo(
        "00000000000000ff", [_face([1.0, 0.0, 0.0]), _face([0.0, 1.0, 0.0])]
    )
    assert photo["face_count"] == 2
    photos = database.list_vault_photos()
    assert len(photos) == 1

    index = database.vault_index()
    assert index[0]["id"] == photo["id"]
    assert len(index[0]["embeddings"]) == 2
    assert index[0]["embeddings"][0]["vector"].shape == (3,)


def test_delete_vault_photo_removes_embeddings():
    photo = _add_photo("00000000000000ff", [_face([1.0, 0.0])])
    assert database.delete_vault_photo(photo["id"]) is not None
    assert database.list_vault_photos() == []
    assert database.vault_index() == []


def test_duplicate_phash_lookup():
    _add_photo("00000000000000aa")
    assert database.find_vault_photo_by_hash("00000000000000aa") is not None
    assert database.find_vault_photo_by_hash("ffffffffffffffff") is None


def test_watchlist_crud_and_unique_url():
    entry = database.add_watchlist_entry("Grandma FB", "https://facebook.com/grandma")
    assert entry["active"] == 1
    with pytest.raises(Exception):
        database.add_watchlist_entry("Duplicate", "https://facebook.com/grandma")

    updated = database.update_watchlist_entry(entry["id"], active=0, label="Renamed")
    assert updated["active"] == 0
    assert updated["label"] == "Renamed"

    assert database.delete_watchlist_entry(entry["id"]) is True
    assert database.list_watchlist() == []


def test_scan_lifecycle_and_interruption_marking():
    scan_id = database.create_scan(2)
    scan = database.get_scan(scan_id)
    assert scan["status"] == "running"

    database.finish_scan(
        scan_id,
        status="completed",
        pages_scanned=2,
        images_scanned=10,
        matches_found=1,
        login_walls=0,
        message="done",
        log=[{"level": "info", "message": "hello"}],
    )
    finished = database.get_scan(scan_id)
    assert finished["status"] == "completed"
    assert finished["images_scanned"] == 10
    assert finished["log"][0]["message"] == "hello"

    database.create_scan(1)
    database.mark_interrupted_scans()
    assert database.list_scans()[0]["status"] == "interrupted"


def _match(**overrides):
    photo_id = overrides.pop("vault_photo_id", None)
    if photo_id is None:
        photo_id = _add_photo("0000000000000001")["id"]
    payload = {
        "vault_photo_id": photo_id,
        "watchlist_id": None,
        "watchlist_label": "Daycare blog",
        "account_name": "Little Sprouts",
        "page_title": "Gallery",
        "page_url": "https://example.com/gallery",
        "domain": "example.com",
        "image_url": "https://example.com/a.jpg",
        "match_type": "edited",
        "confidence": 92.2,
        "phash_distance": 5,
        "face_similarity": None,
        "reason": "resized copy",
    }
    payload.update(overrides)
    return database.add_match(**payload)


def test_matches_are_hidden_after_false_positive():
    _match()
    match = _match(image_url="https://example.com/b.jpg", status="false_positive")
    assert len(database.list_matches(status="all")) == 2
    assert [m["id"] for m in database.list_matches(status="pending")] == [
        database.list_matches()[0]["id"]
    ]
    assert [m["id"] for m in database.list_matches(status="false_positive")] == [
        match["id"]
    ]


def test_dismissals_ignore_url_and_near_duplicate_hashes():
    photo = _add_photo("0000000000000001")
    database.add_dismissal(
        match_id=1,
        vault_photo_id=photo["id"],
        found_phash="ff00000000000000",
        image_url="https://example.com/a.jpg",
        page_url="https://example.com/gallery",
    )
    assert database.is_dismissed(
        vault_photo_id=photo["id"],
        found_phash="0000000000000000",
        image_url="https://example.com/a.jpg",
        page_url="https://example.com/gallery",
    )
    # Different URL but a near-identical found image is also ignored.
    assert database.is_dismissed(
        vault_photo_id=photo["id"],
        found_phash="fe00000000000000",
        image_url="https://example.com/other.jpg",
        page_url="https://other.example.com/",
    )
    # A genuinely different image is not ignored.
    assert not database.is_dismissed(
        vault_photo_id=photo["id"],
        found_phash="0f0f0f0f0f0f0f0f",
        image_url="https://example.com/other.jpg",
        page_url="https://other.example.com/",
    )


def test_deleting_vault_photo_cascades_to_matches():
    match = _match()
    database.delete_vault_photo(int(match["vault_photo_id"]))
    assert database.get_match(match["id"]) is None


def test_stats_summary():
    photo = _add_photo("0000000000000001", [_face([1.0])])
    database.add_watchlist_entry("Blog", "https://example.com")
    _match(vault_photo_id=photo["id"])
    database.add_match(
        vault_photo_id=photo["id"],
        watchlist_id=None,
        watchlist_label="",
        account_name="",
        page_title="",
        page_url="https://example.com/x",
        domain="example.com",
        image_url="https://example.com/x.jpg",
        match_type="facial",
        confidence=70,
        phash_distance=64,
        status="verified",
    )
    summary = database.stats()
    assert summary["vault_photos"] == 1
    assert summary["vault_faces"] == 1
    assert summary["active_watchlist"] == 1
    assert summary["pending_matches"] == 1
    assert summary["verified_matches"] == 1


def test_evidence_paths_helpers():
    photo = _add_photo("0000000000000001")
    target = paths.vault_dir() / "x.jpg"
    target.write_bytes(b"data")
    rel = paths.to_rel(target)
    assert rel == "vault/x.jpg"
    assert paths.from_rel(rel) == target.resolve()
    assert database.get_vault_photo(photo["id"])["rel_path"].startswith("vault/ref_")

    # Vision helpers shared with the dismissal logic
    assert vision_engine.phash_from_hex("00000000000000ff") == 255
    assert vision_engine.hamming_distance(0b101, 0b001) == 1


def test_find_match_by_image_ignores_rotating_cdn_tokens():
    import database

    photo = database.add_vault_photo(
        filename="ref.jpg",
        rel_path="vault/ref.jpg",
        phash="0f0f0f0f0f0f0f0f",
        width=100,
        height=100,
        byte_size=10,
        faces=[],
    )
    first = database.add_match(
        vault_photo_id=photo["id"],
        page_url="https://www.tiktok.com/@kid",
        image_url="https://cdn.example.com/a/post.jpg?token=aaa",
        match_type="exact",
        confidence=99.0,
    )
    again = database.find_match_by_image(
        photo["id"],
        "https://cdn.example.com/a/post.jpg?token=bbb",
        "https://www.tiktok.com/@kid",
    )
    assert again is not None
    assert again["id"] == first["id"]
    assert (
        database.find_match_by_image(
            photo["id"],
            "https://cdn.example.com/a/other.jpg",
            "https://www.tiktok.com/@kid",
        )
        is None
    )


def test_vault_index_exposes_crop_hashes_and_visual_vectors():
    photo = database.add_vault_photo(
        filename="ref.jpg",
        rel_path=f"vault/ref_{uuid.uuid4().hex[:8]}.jpg",
        phash="0000000000000abc",
        width=100,
        height=100,
        byte_size=1234,
        faces=[],
        hashes={"original": 0xABC, "crop92": 0xABD, "crop84": 0xABE},
    )
    vector = np.arange(384, dtype="float32")
    database.set_visual_embeddings(photo["id"], [("original", vector)])

    index = database.vault_index()
    assert sorted(index[0]["phashes"]) == [0xABC, 0xABD, 0xABE]
    assert len(index[0]["visual_vectors"]) == 1
    assert index[0]["visual_vectors"][0]["variant"] == "original"
    assert np.allclose(index[0]["visual_vectors"][0]["vector"], vector)

    assert database.photos_missing_hashes() == []
    assert database.photos_missing_visual_vectors() == []

    # Re-indexing replaces, never duplicates.
    database.set_visual_embeddings(photo["id"], [("original", vector)])
    assert len(database.vault_index()[0]["visual_vectors"]) == 1

    database.delete_vault_photo(photo["id"])
    assert database.vault_index() == []


def test_visual_lead_settings_are_clamped():
    settings = database.update_settings(
        {"visual_similarity_threshold": 0.1, "use_visual_leads": True}
    )
    assert settings["visual_similarity_threshold"] == 0.60
    assert settings["use_visual_leads"] is True

    settings = database.update_settings({"visual_similarity_threshold": 2})
    assert settings["visual_similarity_threshold"] == 0.95


def test_source_health_flags_a_site_that_stopped_returning_images():
    for _ in range(2):
        database.record_source_outcome("instagram", images=0, walls=False, tiers={})
    health = {row["platform"]: row for row in database.source_health()}
    assert health["instagram"]["status"] == "warning"
    assert "layout may have changed" in health["instagram"]["hint"]

    database.record_source_outcome(
        "instagram", images=4, walls=False, tiers={"embed": 4}
    )
    health = {row["platform"]: row for row in database.source_health()}
    assert health["instagram"]["status"] == "ok"
    assert health["instagram"]["consecutive_empty"] == 0
    assert health["instagram"]["last_success_at"]


def test_blocked_source_is_reported_separately():
    database.record_source_outcome("facebook", images=0, walls=True, tiers={})
    health = {row["platform"]: row for row in database.source_health()}
    assert health["facebook"]["status"] == "blocked"
    assert "own browser session" in health["facebook"]["hint"]


def test_tier_ranking_promotes_working_tiers_over_failing_ones():
    for _ in range(3):
        database.record_source_outcome(
            "tiktok", images=0, walls=False, tiers={"public": 0, "embed": 0}
        )
    database.record_source_outcome("tiktok", images=5, walls=False, tiers={"json": 5})
    ranking = database.tier_ranking("tiktok")
    assert ranking[0] == "json"
    assert ranking[-1] in {"public", "embed"}


def test_clearing_findings_empties_the_list_but_keeps_the_ignore_list():
    photo = _add_photo("0000000000000001")
    _match(vault_photo_id=photo["id"], status="verified")
    _match(
        vault_photo_id=photo["id"], status="pending", image_url="https://e.com/b.jpg"
    )
    database.add_dismissal(
        match_id=999,
        vault_photo_id=photo["id"],
        found_phash="0000000000000002",
        image_url="https://example.com/gone.jpg",
        page_url="https://example.com/gallery",
    )

    removed = database.clear_matches()

    assert len(removed) == 2
    assert database.list_matches(status="all") == []
    assert (
        database.is_dismissed(
            vault_photo_id=photo["id"],
            found_phash="0000000000000002",
            image_url="https://example.com/gone.jpg",
            page_url="https://example.com/gallery",
        )
        is True
    ), "a dismissed image stays dismissed after the list is cleared"


def test_clearing_can_keep_the_verified_leaks():
    photo = _add_photo("0000000000000001")
    kept = _match(vault_photo_id=photo["id"], status="verified")
    _match(vault_photo_id=photo["id"], status="pending")

    removed = database.clear_matches(keep_verified=True)

    assert len(removed) == 1
    assert [match["id"] for match in database.list_matches(status="all")] == [
        kept["id"]
    ]


def test_upgrade_corrects_superseded_defaults_once():
    """An install saved with the old defaults must not keep the weaker values."""
    with database.connect() as conn:
        for key, value in (
            ("face_similarity_threshold", 0.55),
            ("max_faces_per_page", 60),
            ("phash_hamming_threshold", 10),
        ):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, database.json.dumps(value)),
            )

    settings = database.get_settings()
    assert settings["face_similarity_threshold"] == 0.45
    assert settings["max_faces_per_page"] == 400
    assert settings["settings_version"] == database.SETTINGS_VERSION

    # The correction is written, so it happens once and never re-applies.
    with database.connect() as conn:
        stored = {
            row["key"]: database.json.loads(row["value"])
            for row in conn.execute("SELECT key, value FROM settings")
        }
    assert stored["face_similarity_threshold"] == 0.45
    assert stored["settings_version"] == database.SETTINGS_VERSION


def test_upgrade_leaves_a_deliberate_threshold_alone():
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("face_similarity_threshold", database.json.dumps(0.65)),
        )
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("max_faces_per_page", database.json.dumps(60)),
        )

    settings = database.get_settings()

    assert settings["face_similarity_threshold"] == 0.65
    # 60 is also a plausible deliberate choice, but it is the old default; the
    # correction only rewrites a value that still equals it.
    assert settings["max_faces_per_page"] == 400


def test_one_photo_at_several_sizes_is_one_finding():
    """Wikimedia offers the same picture at 250, 500 and 960 px."""
    urls = [
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/X.jpg/250px-X.jpg",
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/X.jpg/500px-X.jpg",
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/X.jpg/960px-X.jpg",
    ]
    keys = {database.normalize_media_url(url) for url in urls}
    assert len(keys) == 1


def test_thumbnail_size_tokens_collapse_across_cdns():
    pairs = [
        (
            "https://i.pinimg.com/236x/aa/bb/cc.jpg",
            "https://i.pinimg.com/280x280_RS/aa/bb/cc.jpg",
        ),
        (
            "https://res.cloudinary.com/demo/image/upload/w_500/sample.jpg",
            "https://res.cloudinary.com/demo/image/upload/h_900/sample.jpg",
        ),
    ]
    for first, second in pairs:
        assert database.normalize_media_url(first) == database.normalize_media_url(
            second
        )


def test_different_pictures_stay_different_after_normalizing():
    urls = [
        "https://cdn.example.com/photos/one.jpg",
        "https://cdn.example.com/photos/two.jpg",
        "https://cdn.example.com/other/one.jpg",
    ]
    assert len({database.normalize_media_url(url) for url in urls}) == 3
