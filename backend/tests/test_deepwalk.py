"""Feed walking: parsing helpers, honest degradation, and two live feeds."""

from __future__ import annotations

import deepwalk
import pytest


def test_brand_domains_pick_the_right_adapter():
    import platforms

    assert (
        platforms.detect("https://www.pinterest.ca/fudohub/videos/").key == "pinterest"
    )
    assert platforms.detect("https://pinterest.de/user/board/").key == "pinterest"
    assert platforms.detect("https://www.tiktok.com/@nasa").key == "tiktok"
    assert platforms.detect("https://example.com/gallery").key == "web"


def test_can_walk_covers_the_platforms_with_feed_endpoints():
    assert deepwalk.can_walk("https://www.pinterest.com/user/board/")
    assert deepwalk.can_walk("https://www.tiktok.com/@nasa")
    assert deepwalk.can_walk("https://www.instagram.com/natgeo/")
    assert not deepwalk.can_walk("https://example.com/gallery")


def test_instagram_without_a_session_says_so_instead_of_returning_nothing():
    result = deepwalk.walk(
        "https://www.instagram.com/natgeo/", platform_key="instagram", cookies=None
    )
    assert result.needs_session
    assert result.count == 0
    assert "own browser session" in result.summary()


def test_unsupported_platform_reports_the_page_scan_still_runs():
    result = deepwalk.walk("https://example.com/gallery", platform_key="web")
    assert result.count == 0
    assert "still scanned" in result.summary()


def test_largest_thumbnail_prefers_the_biggest_signed_image():
    entry = {
        "thumbnails": [
            {"url": "https://cdn/small.jpg", "width": 100, "height": 100},
            {"url": "https://cdn/big.jpg", "width": 1200, "height": 1600},
            {"url": "data:image/gif;base64,AAA", "width": 9999, "height": 9999},
        ]
    }
    assert deepwalk._largest_thumbnail(entry) == ("https://cdn/big.jpg", 1200, 1600)


def test_largest_thumbnail_falls_back_to_the_plain_thumbnail():
    assert deepwalk._largest_thumbnail({"thumbnail": "https://cdn/only.jpg"}) == (
        "https://cdn/only.jpg",
        None,
        None,
    )


def test_reddit_images_reads_galleries_previews_and_direct_links():
    data = {
        "media_metadata": {
            "a": {"s": {"u": "https://i.redd.it/a.jpg?width=1&amp;name=x"}},
            "b": {"s": {"u": "https://i.redd.it/b.jpg"}},
        },
        "preview": {"images": [{"source": {"url": "https://preview.redd.it/p.jpg"}}]},
        "url_overridden_by_dest": "https://i.redd.it/direct.png",
        "url": "https://www.reddit.com/gallery/abc",
    }
    images = deepwalk._reddit_images(data)
    assert images[0] == "https://i.redd.it/a.jpg?width=1&name=x"
    assert "https://preview.redd.it/p.jpg" in images
    assert "https://i.redd.it/direct.png" in images
    assert len(images) == len(set(images))


def test_post_url_prefers_the_post_then_builds_one_from_the_shortcode():
    assert deepwalk._post_url({"post_url": "https://x/p/1"}, "https://fallback") == (
        "https://x/p/1"
    )
    assert deepwalk._post_url({"post_shortcode": "Cabc123"}, "https://fallback") == (
        "https://www.instagram.com/p/Cabc123/"
    )
    assert deepwalk._post_url({}, "https://fallback") == "https://fallback"


@pytest.mark.live
def test_live_pinterest_board_walks_past_the_first_page():
    result = deepwalk.walk(
        "https://www.pinterest.ca/fudohub/videos/", platform_key="pinterest", limit=25
    )
    assert result.count >= 20, result.summary()
    assert any("pinimg.com" in item.image_url for item in result.items)
    assert all(item.post_url.startswith("http") for item in result.items)
    assert result.posts_total is None or result.posts_total >= result.count


@pytest.mark.live
def test_live_tiktok_profile_walks_its_cover_images():
    result = deepwalk.walk(
        "https://www.tiktok.com/@nasa", platform_key="tiktok", limit=15
    )
    assert result.count >= 10, result.summary()
    assert all("tiktok" in item.image_url for item in result.items)
    assert all("/video/" in item.post_url for item in result.items)
