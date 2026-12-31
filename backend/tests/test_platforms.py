"""Unit tests for the platform adapters (pure parsing, no browser)."""

from __future__ import annotations

import json

import platforms


def test_detect_maps_hosts_to_platforms():
    assert platforms.detect("https://www.facebook.com/some.page").key == "facebook"
    assert platforms.detect("https://m.facebook.com/photo.php?fbid=1").key == "facebook"
    assert platforms.detect("https://www.instagram.com/nasa/").key == "instagram"
    assert platforms.detect("https://www.tiktok.com/@nasa").key == "tiktok"
    assert platforms.detect("https://x.com/nasa").key == "twitter"
    assert platforms.detect("https://www.reddit.com/r/pics").key == "reddit"
    assert platforms.detect("https://www.pinterest.com/pin/1/").key == "pinterest"
    assert platforms.detect("https://www.youtube.com/@nasa").key == "youtube"
    assert (
        platforms.detect("https://littlesprouts-daycare.example/gallery").key == "web"
    )


def test_facebook_profile_plan_starts_with_the_photo_grid():
    """The photo tab is the only view a logged-out visitor gets the grid from."""
    attempts = platforms.plan("https://www.facebook.com/littlesprouts")
    assert attempts[0].tier == "photos"
    assert attempts[0].url == "https://www.facebook.com/littlesprouts/photos"
    assert attempts[1].url == "https://www.facebook.com/littlesprouts/photos_by"
    tiers = [attempt.tier for attempt in attempts]
    assert tiers == ["photos", "photos", "plugin", "public", "mobile"]
    plugin = attempts[2]
    assert "plugins/page.php" in plugin.url
    assert "href=https%3A%2F%2Fwww.facebook.com%2Flittlesprouts" in plugin.url
    assert attempts[-1].url == "https://mbasic.facebook.com/littlesprouts"


def test_facebook_numeric_profile_plan_uses_the_sk_parameter():
    attempts = platforms.plan("https://www.facebook.com/profile.php?id=1000123")
    assert attempts[0].tier == "photos"
    assert (
        attempts[0].url == "https://www.facebook.com/profile.php?id=1000123&sk=photos"
    )


def test_facebook_post_plan_skips_the_photo_grid():
    attempts = platforms.plan("https://www.facebook.com/littlesprouts/posts/123")
    assert all(attempt.tier != "photos" for attempt in attempts)


def test_facebook_post_plan_uses_post_plugin_then_original():
    url = "https://www.facebook.com/littlesprouts/posts/123456"
    attempts = platforms.plan(url)
    assert "plugins/post.php" in attempts[0].url
    assert attempts[1].url == url


def test_instagram_plan_uses_embed_views():
    post = platforms.plan("https://www.instagram.com/p/CabcdEFG123/")
    assert post[0].tier == "embed"
    assert post[0].url == "https://www.instagram.com/p/CabcdEFG123/embed/captioned/"

    profile = platforms.plan("https://www.instagram.com/littlesprouts/")
    assert profile[0].tier == "embed"
    assert profile[0].url == "https://www.instagram.com/littlesprouts/embed/"


def test_reddit_plan_adds_public_json_listing():
    attempts = platforms.plan("https://www.reddit.com/r/pics")
    urls = [attempt.url for attempt in attempts]
    assert "https://www.reddit.com/r/pics/.json" in urls
    assert any("old.reddit.com" in url for url in urls)


def test_tiktok_images_come_from_the_rehydration_blob():
    blob = {
        "__DEFAULT_SCOPE__": {
            "webapp.user-detail": {
                "userInfo": {
                    "itemList": [
                        {
                            "video": {
                                "cover": "https://p16-sign.tiktokcdn.com/a/cover1.jpeg?x=1",
                                "originCover": "https://p16-sign.tiktokcdn.com/a/origin1.jpeg",
                            }
                        },
                        {
                            "video": {
                                "cover": "https://p16-sign.tiktokcdn.com/a/cover2.jpeg",
                                "originCover": "https://p16-sign.tiktokcdn.com/a/cover2.jpeg",
                            }
                        },
                    ]
                }
            }
        }
    }
    html = (
        "<html><head><title>@littlesprouts</title></head><body>"
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        + json.dumps(blob)
        + "</script></body></html>"
    )
    urls = platforms.extract_html("tiktok", html)
    assert "https://p16-sign.tiktokcdn.com/a/origin1.jpeg" in urls
    assert "https://p16-sign.tiktokcdn.com/a/cover2.jpeg" in urls
    # The same URL twice is reported once.
    assert len(urls) == len(set(urls))


def test_tiktok_json_api_response_yields_covers():
    payload = {
        "itemList": [
            {"video": {"cover": "https://p16-sign.tiktokcdn.com/x/c1.jpeg"}},
            {"video": {"originCover": "https://p16-sign.tiktokcdn.com/x/c2.jpeg"}},
            {"video": {"cover": "https://p16-sign.tiktokcdn.com/x/c1.jpeg"}},
        ]
    }
    urls = platforms.extract_json("tiktok", payload)
    assert urls == [
        "https://p16-sign.tiktokcdn.com/x/c1.jpeg",
        "https://p16-sign.tiktokcdn.com/x/c2.jpeg",
    ]


def test_instagram_images_include_display_urls_and_meta():
    html = """
    <html><head>
      <meta property="og:image" content="https://scontent.cdninstagram.com/og.jpg">
    </head><body>
      <script type="text/javascript">
        window.__data = {"items":[{"display_url":"https:\\/\\/scontent.cdninstagram.com\\/v\\/t51.2885-15\\/photo.jpg?stp=dst"}]};
      </script>
      <img src="data:image/gif;base64,AAA">
    </body></html>
    """
    urls = platforms.extract_html("instagram", html)
    assert "https://scontent.cdninstagram.com/v/t51.2885-15/photo.jpg?stp=dst" in urls
    assert "https://scontent.cdninstagram.com/og.jpg" in urls


def test_facebook_images_skip_interface_assets():
    html = """
    <html><body>
      <img src="https://scontent-dfw5-1.xx.fbcdn.net/v/t39.30808-6/post.jpg?_nc_cat=1">
      <img src="https://static.xx.fbcdn.net/rsrc.php/v3/logo.png">
      <meta property="og:image" content="https://scontent-dfw5-1.xx.fbcdn.net/v/preview.jpg">
    </body></html>
    """
    urls = platforms.extract_html("facebook", html)
    assert any("post.jpg" in url for url in urls)
    assert any("preview.jpg" in url for url in urls)
    assert not any("rsrc.php" in url for url in urls)


def test_generic_meta_images_and_account_hint():
    html = """
    <html><head>
      <meta property="og:title" content="Little Sprouts Daycare">
      <meta name="twitter:image" content="https://cdn.example.org/photo.jpg">
      <link rel="image_src" href="https://cdn.example.org/other.png">
    </head><body></body></html>
    """
    urls = platforms.extract_html("web", html)
    assert "https://cdn.example.org/photo.jpg" in urls
    assert "https://cdn.example.org/other.png" in urls
    assert platforms.account_hint("web", html) == "Little Sprouts Daycare"


def test_account_hint_reads_the_tiktok_profile_name():
    blob = {
        "__DEFAULT_SCOPE__": {
            "webapp.user-detail": {"userInfo": {"user": {"uniqueId": "littlesprouts"}}}
        }
    }
    html = (
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        + json.dumps(blob)
        + "</script>"
    )
    assert platforms.account_hint("tiktok", html) == "littlesprouts"


def test_login_wall_signals_are_platform_specific():
    assert "log in to instagram" in platforms.login_wall_signals(
        "https://www.instagram.com/x/"
    )
    assert "log into facebook" in platforms.login_wall_signals(
        "https://www.facebook.com/x"
    )
    assert platforms.login_wall_signals("https://example.org") == ()


def test_image_from_url_detection():
    assert platforms.image_from_url("https://cdn.example.org/a/b/photo.jpg")
    assert platforms.image_from_url("https://cdn.example.org/photo.webp?x=1")
    assert not platforms.image_from_url("https://www.instagram.com/p/Cabc/")


def test_catalogue_mentions_every_platform_with_copy():
    entries = {item["key"]: item for item in platforms.catalogue()}
    for key in ("facebook", "instagram", "tiktok", "web"):
        assert key in entries
        assert entries[key]["coverage"]
    assert entries["instagram"]["public_hint"]


def test_account_name_falls_back_to_the_profile_in_the_url():
    plugin = (
        "https://www.facebook.com/plugins/page.php"
        "?href=https%3A%2F%2Fwww.facebook.com%2Fnasa&tabs=timeline"
    )
    assert platforms.account_from_url("facebook", plugin) == "nasa"
    assert (
        platforms.account_from_url("tiktok", "https://www.tiktok.com/@nasa") == "nasa"
    )
    assert (
        platforms.account_from_url(
            "instagram", "https://www.instagram.com/little.sprouts/embed/"
        )
        == "little sprouts"
    )
    # Post URLs carry no usable handle, so the caller keeps its own guess.
    assert (
        platforms.account_from_url(
            "instagram", "https://www.instagram.com/p/Cabc123/embed/captioned/"
        )
        == "Cabc123"
    )
    assert platforms.generic_account_name("Facebook") is True
    assert platforms.generic_account_name("Little Sprouts Daycare") is False


def test_adaptive_net_finds_images_without_known_markup():
    """A site redesign keeps working: nothing here uses a remembered class name."""
    html = """
    <html><head><title>Album</title></head><body>
      <picture>
        <source srcset="https://cdn.example.com/photos/a-800.webp 800w,
                        https://cdn.example.com/photos/a-1600.webp 1600w">
      </picture>
      <div class="hero" style="background-image:url('https://cdn.example.com/photos/b.jpg')"></div>
      <script type="application/ld+json">
        {"@type": "ImageGallery", "image": [{"url": "https://cdn.example.com/photos/c.jpg"}]}
      </script>
      <script>
        window.__STATE__ = {"renamedKey": "https:\\/\\/cdn.example.com\\/photos\\/d.jpg"};
      </script>
    </body></html>
    """
    urls = platforms.extract_html("web", html)
    for expected in ("a-800.webp", "b.jpg", "c.jpg", "d.jpg"):
        assert any(expected in url for url in urls), expected


def test_adaptive_net_ignores_asset_noise_and_templates():
    html = """
    <img src="https://static.xx.fbcdn.net/rsrc.php/v3/logo.png">
    <script>const tpl = "https://cdn.example.com/photos/{id}.jpg";</script>
    """
    assert platforms.extract_html("facebook", html) == []


def test_json_extraction_survives_renamed_keys():
    payload = {"data": [{"whateverTheyCallItNow": "https://cdn.example.com/x/1.jpg"}]}
    assert platforms.extract_json("instagram", payload) == [
        "https://cdn.example.com/x/1.jpg"
    ]


def test_proven_tiers_move_to_the_front():
    url = "https://www.reddit.com/r/pics/comments/abc/title/"
    default = platforms.plan(url)
    assert default[0].tier == "public"

    ranked = platforms.plan(url, ranking=["json", "public"])
    assert next(attempt.tier for attempt in ranked) == "json"
    assert {attempt.url for attempt in ranked} == {attempt.url for attempt in default}
    assert len(ranked) == len(default)


def test_a_profile_found_by_name_is_read_as_a_photo_grid():
    """The people directory hands back /people/<Name>/<id>/ addresses.

    The page plugin returns a one-image stub for those, so the grid has to be
    the first thing read — otherwise a named profile looks empty.
    """
    import platforms

    url = "https://www.facebook.com/people/Emma-Rivera/pfbid0abc/?sk=photos"
    attempts = platforms.plan(url)

    assert (
        attempts[0].url
        == "https://www.facebook.com/people/Emma-Rivera/pfbid0abc?sk=photos"
    )
    assert attempts[0].tier == "photos"
    assert all("plugins/page" not in attempt.url for attempt in attempts)
