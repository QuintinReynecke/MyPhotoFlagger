import database
import sources


def _names() -> list[str]:
    return [row["name"] for row in database.list_sites()]


def test_the_roster_ships_with_the_required_places_switched_on(roster):
    rows = sources.list_sites()
    names = [row["name"] for row in rows]
    for required in (
        "Instagram",
        "TikTok",
        "Facebook",
        "Pinterest",
        "Meta",
        "WhatsApp",
        "Reddit",
        "Internet",
    ):
        assert required in names, required
    assert all(row["enabled"] for row in rows)
    assert all(row["builtin"] for row in rows)
    assert [row["status"] for row in rows if row["name"] == "Internet"] == [
        "needs_permission"
    ]


def test_select_none_then_all_leaves_the_defaults_in_place():
    sources.select_all(False)
    assert [row["enabled"] for row in sources.list_sites()] == [False] * 10
    sources.select_all(True)
    assert all(row["enabled"] for row in sources.list_sites())
    assert _names().count("Facebook") == 1


def test_a_site_the_parent_adds_is_checked_and_can_be_removed():
    result = sources.add_site("Daycare blog", "https://daycare.example.org/gallery")
    assert result["created"] is True
    added = [row for row in sources.list_sites() if not row["builtin"]]
    assert [row["name"] for row in added] == ["Daycare blog"]
    assert added[0]["enabled"] is True
    assert added[0]["status"] == "never"

    again = sources.add_site("", "https://daycare.example.org/gallery")
    assert again["created"] is False, "the same address must not be listed twice"

    assert database.delete_site(added[0]["id"]) is True
    assert [row["builtin"] for row in database.list_sites()]


def test_adding_nonsense_is_refused():
    for bad in ("daycare.example.org", "ftp://example.org", ""):
        try:
            sources.add_site("", bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} should have been refused")


def test_clear_all_starts_from_scratch_and_stays_cleared():
    sources.add_site("Daycare blog", "https://daycare.example.org/gallery")
    database.add_watchlist_entry("Grandma public page", "https://facebook.com/grandma")

    result = sources.clear_all()

    assert result["custom_removed"] == 1
    assert result["saved_removed"] == 1
    assert database.list_watchlist() == []
    assert not any(row["enabled"] for row in sources.list_sites())
    assert not any(not row["builtin"] for row in sources.list_sites())

    # Restarting must not quietly put the cleared rows back.
    database.init_db()
    assert not any(row["enabled"] for row in sources.list_sites())


def test_restore_brings_the_defaults_back_after_a_clear():
    sources.clear_all()
    assert sources.restore_defaults() == 10
    assert all(row["enabled"] for row in sources.list_sites())


def test_a_saved_profile_is_preferred_over_the_platform_front_page(roster):
    database.add_watchlist_entry(
        "Grandma public page", "https://www.facebook.com/grandma.public"
    )
    seeds = sources.scan_seeds()
    assert seeds[0] == "https://www.facebook.com/grandma.public"
    assert "https://www.facebook.com/watch/" not in seeds
    assert "https://www.reddit.com/r/popular/" in seeds, "the rest is still checked"


def test_switching_a_site_off_takes_it_out_of_the_scan():
    reddit = next(row for row in database.list_sites() if row["key"] == "reddit")
    database.update_site(reddit["id"], enabled=0)
    assert "https://www.reddit.com/r/popular/" not in sources.scan_seeds()
    assert not [
        entry for entry in sources.roster_entries() if entry["platform"] == "reddit"
    ]


def test_the_internet_row_decides_whether_the_engines_speak(roster):
    settings = dict(database.get_settings())
    settings["allow_photo_upload_for_search"] = True
    assert sources.engines_for(settings) == ["lens", "yandex", "expand"]

    internet = database.get_site_by_key("internet")
    database.update_site(internet["id"], enabled=0)
    assert sources.engines_for(settings) == ["expand"], "the parent said no"


def test_a_finished_page_writes_its_health_onto_the_row_it_came_from(roster):
    facebook = next(row for row in database.list_sites() if row["key"] == "facebook")
    sources.record_outcome(
        {
            "url": "https://www.facebook.com/grandma",
            "platform": "facebook",
            "status": "ok",
            "images": 12,
            "matches": 1,
        }
    )
    row = database.get_site(facebook["id"])
    assert (row["last_status"], row["last_images"], row["last_findings"]) == (
        "ok",
        12,
        1,
    )
    assert sources.list_sites()[2]["status"] == "connected"

    sources.record_outcome(
        {"url": "https://www.facebook.com/grandma", "status": "login_wall", "images": 0}
    )
    assert database.get_site(facebook["id"])["last_status"] == "login_wall"


def test_an_added_site_is_reported_by_its_own_address():
    added = sources.add_site("Daycare", "https://daycare.example.org/gallery")["site"]
    sources.record_outcome(
        {"url": "https://daycare.example.org/gallery", "status": "ok", "images": 4}
    )
    row = database.get_site(added["id"])
    assert (row["last_status"], row["last_images"]) == ("ok", 4)
    assert (
        next(s for s in sources.list_sites() if s["id"] == added["id"])["status"]
        == "connected"
    )


def test_the_settings_api_lists_toggles_and_clears(client, roster):
    body = client.get("/api/sites").json()
    assert body["selected"] == 10
    assert [site["name"] for site in body["sites"]][:3] == [
        "Instagram",
        "TikTok",
        "Facebook",
    ]

    created = client.post(
        "/api/sites", json={"name": "Daycare", "url": "https://daycare.example.org/"}
    ).json()
    assert created["created"] is True
    added = next(site for site in created["sites"] if not site["builtin"])
    assert added["enabled"] is True

    off = client.patch(f"/api/sites/{added['id']}", json={"enabled": False}).json()
    assert next(s for s in off["sites"] if s["id"] == added["id"])["enabled"] is False

    none = client.post("/api/sites/select-all", json={"enabled": False}).json()
    assert all(not site["enabled"] for site in none["sites"])

    every = client.post("/api/sites/select-all", json={"enabled": True}).json()
    assert all(site["enabled"] for site in every["sites"])

    cleared = client.post("/api/sites/clear-all").json()
    assert cleared["custom_removed"] == 1
    assert all(not site["enabled"] for site in cleared["sites"])

    restored = client.post("/api/sites/restore-defaults").json()
    assert restored["restored"] == 10
    assert all(site["enabled"] for site in restored["sites"])


def test_a_builtin_cannot_be_deleted_out_of_the_list(client, roster):
    instagram = next(
        site
        for site in client.get("/api/sites").json()["sites"]
        if site["key"] == "instagram"
    )
    body = client.delete(f"/api/sites/{instagram['id']}").json()
    assert body["deleted"] is True
    still_there = next(site for site in body["sites"] if site["key"] == "instagram")
    assert still_there["enabled"] is False


def test_site_row_says_how_many_posts_the_walk_covered():
    database.restore_default_sites()
    pinterest = next(row for row in database.list_sites() if row["key"] == "pinterest")
    sources.record_outcome(
        {
            "site_id": pinterest["id"],
            "url": pinterest["url"],
            "platform": "pinterest",
            "status": "ok",
            "images": 300,
            "walked": 300,
            "walk_total": 364,
            "matches": 0,
        }
    )

    row = next(item for item in sources.list_sites() if item["id"] == pinterest["id"])
    assert row["last_walked"] == 300
    assert row["last_walk_total"] == 364
    assert row["status_detail"] == "300 images checked from 300 posts of ~364 walked"


def test_site_row_without_a_walk_keeps_the_simple_image_count():
    database.restore_default_sites()
    blog = next(row for row in database.list_sites() if row["key"] == "youtube")
    sources.record_outcome(
        {
            "site_id": blog["id"],
            "url": blog["url"],
            "platform": "youtube",
            "status": "ok",
            "images": 12,
            "matches": 1,
        }
    )

    row = next(item for item in sources.list_sites() if item["id"] == blog["id"])
    assert row["last_walked"] == 0
    assert row["status_detail"] == "12 photos checked"
