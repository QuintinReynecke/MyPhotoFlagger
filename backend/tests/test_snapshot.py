"""The offline page copy that keeps evidence readable after a page is deleted."""

from __future__ import annotations

import base64
import io

import snapshot
from PIL import Image


def _jpeg(size=(64, 64), colour=(200, 40, 40)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_remote_images_become_data_uris():
    html = (
        '<html><body><img src="/a.jpg"><img src="https://x.test/b.png"></body></html>'
    )
    fetched: list[str] = []

    def fetch(url: str) -> bytes:
        fetched.append(url)
        return _jpeg()

    result, inlined = snapshot.inline_images(
        html, fetch, base_url="https://page.test/gallery/"
    )

    assert inlined == 2
    assert fetched == ["https://page.test/a.jpg", "https://x.test/b.png"]
    assert "data:image/jpeg;base64," in result
    assert 'src="/a.jpg"' not in result
    assert "https://x.test/b.png" not in result
    # The data URI decodes back to a real image, not a broken tag.
    encoded = result.split("base64,", 1)[1].split('"', 1)[0]
    assert Image.open(io.BytesIO(base64.b64decode(encoded))).size == (64, 64)


def test_srcset_is_dropped_so_no_remote_url_survives():
    html = '<img src="/a.jpg" srcset="/a-2x.jpg 2x, /a-3x.jpg 3x">'

    result, _ = snapshot.inline_images(html, lambda url: _jpeg())

    assert "srcset" not in result
    assert "/a-2x.jpg" not in result


def test_an_image_that_cannot_be_fetched_is_left_alone():
    html = '<img src="/gone.jpg">'

    def fetch(url: str) -> bytes | None:
        raise RuntimeError("404")

    result, inlined = snapshot.inline_images(html, fetch)

    assert inlined == 0
    assert 'src="/gone.jpg"' in result


def test_bytes_that_are_not_an_image_are_skipped():
    result, inlined = snapshot.inline_images(
        '<img src="/junk.jpg">', lambda url: b"<html>not an image</html>"
    )

    assert inlined == 0
    assert 'src="/junk.jpg"' in result


def test_the_image_budget_is_respected():
    html = "".join(f'<img src="/{index}.jpg">' for index in range(10))

    result, inlined = snapshot.inline_images(html, lambda url: _jpeg(), max_images=3)

    assert inlined == 3
    assert result.count("data:image/jpeg;base64,") == 3
    assert result.count('src="/') == 7


def test_the_same_url_is_inlined_once():
    html = '<img src="/a.jpg"><img src="/a.jpg">'
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return _jpeg()

    result, inlined = snapshot.inline_images(html, fetch)

    assert calls == ["/a.jpg"]
    assert inlined == 1
    assert result.count("data:image/jpeg;base64,") == 2


def test_large_images_are_shrunk_before_inlining():
    html = '<img src="/big.jpg">'

    result, _ = snapshot.inline_images(html, lambda url: _jpeg(size=(4000, 3000)))

    encoded = result.split("base64,", 1)[1].split('"', 1)[0]
    saved = Image.open(io.BytesIO(base64.b64decode(encoded)))
    assert max(saved.size) == snapshot.INLINE_MAX_PIXELS


def test_a_lazy_loader_attribute_is_not_read_as_src():
    html = '<img data-src="/lazy.jpg" alt="x">'

    result, inlined = snapshot.inline_images(html, lambda url: _jpeg())

    assert inlined == 1
    assert "data-src" not in result
    assert result.count("data:image/jpeg;base64,") == 1


def test_a_lazy_src_left_beside_a_real_src_cannot_survive():
    # This is what a page looks like after its own scroll handler ran: both
    # attributes are present, and the relative one would break offline.
    html = '<img data-src="lazy-copy.jpg" src="lazy-copy.jpg" width="380">'

    result, inlined = snapshot.inline_images(
        html, lambda url: _jpeg(), base_url="http://page.test/index.html"
    )

    assert inlined == 1
    assert "lazy-copy.jpg" not in result
    assert "data-src" not in result
    assert result.count("data:image/jpeg;base64,") == 1


def test_background_images_in_a_style_attribute_are_inlined():
    html = "<div style=\"height:40px;background-image:url('/banner.jpg')\">hi</div>"

    result, inlined = snapshot.inline_images(html, lambda url: _jpeg())

    assert inlined == 1
    assert "/banner.jpg" not in result
    assert "data:image/jpeg;base64," in result


def test_every_image_on_a_page_with_several_tags_is_inlined():
    html = (
        '<img src="/a.jpg"><img src="/b.jpg"><img data-src="/c.jpg">'
        '<img src="data:image/gif;base64,R0lGOD">'
    )

    result, inlined = snapshot.inline_images(html, lambda url: _jpeg())

    assert inlined == 3
    assert 'src="/a.jpg"' not in result
    assert 'src="/b.jpg"' not in result
    assert "data:image/gif;base64,R0lGOD" in result
