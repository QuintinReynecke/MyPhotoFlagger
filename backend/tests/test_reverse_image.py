"""The upload path must hand over a small, stripped copy — never the original."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
import reverse_image
from PIL import Image


def _photo(path: Path, size=(1200, 900), exif=True) -> Path:
    image = Image.new("RGB", size, (120, 140, 160))
    if exif:
        data = Image.Exif()
        data[0x010F] = "PhoneMaker"  # Make
        data[0x0110] = "PhoneModel"  # Model
        data[0x0112] = 6  # Orientation
        image.save(path, "JPEG", quality=95, exif=data)
    else:
        image.save(path, "JPEG", quality=95)
    return path


def test_the_uploaded_copy_is_small_and_carries_no_metadata(tmp_path):
    source = _photo(tmp_path / "original.jpg")
    copy = reverse_image.derivative(source, tmp_path / "copy.jpg", 320)

    with Image.open(copy) as made, Image.open(source) as kept:
        assert max(made.size) == 320
        assert max(kept.size) == 1200
        assert made.size[0] / made.size[1] == pytest.approx(1200 / 900, rel=0.02)
        assert not made.getexif()

    assert copy.stat().st_size < source.stat().st_size / 4


def test_the_original_is_untouched_by_building_the_copy(tmp_path):
    source = _photo(tmp_path / "original.jpg")
    before = source.read_bytes()

    reverse_image.derivative(source, tmp_path / "copy.jpg", 320)

    assert source.read_bytes() == before
    with Image.open(io.BytesIO(before)) as kept:
        assert kept.getexif()[0x0110] == "PhoneModel"


def test_a_copy_is_written_then_deleted_and_the_original_never_uploaded(tmp_path):
    source = _photo(tmp_path / "original.jpg")
    seen: list[bytes] = []

    def fake_engine(key, context, path, limit):
        assert path.name == "search.jpg"
        seen.append(Path(path).read_bytes())
        assert Path(path).exists()
        return reverse_image.Result(key, key, "ok", pages=["https://example.org/a"])

    results = reverse_image.search(
        object(),
        [source],
        {"reverse_image_enabled": True},
        runner=fake_engine,
    )

    assert [result.key for result in results] == ["lens", "yandex"]
    assert seen and all(payload != source.read_bytes() for payload in seen)
    # The temporary folder is gone by the time search() returns.
    assert not any(p.name == "search.jpg" for p in tmp_path.iterdir())
    assert results[0].pages == ["https://example.org/a"]


def test_only_the_configured_number_of_photos_is_sent(tmp_path):
    photos = [_photo(tmp_path / f"p{index}.jpg", size=(600, 600)) for index in range(4)]
    sent: list[str] = []

    def fake_engine(key, context, path, limit):
        sent.append(key)
        return reverse_image.Result(key, key)

    reverse_image.search(
        object(),
        photos,
        {"reverse_image_max_photos": 2, "reverse_image_engines": "lens"},
        runner=fake_engine,
    )

    assert sent == ["lens", "lens"]


def test_a_switched_off_engine_is_not_asked(tmp_path):
    source = _photo(tmp_path / "original.jpg")
    asked: list[str] = []

    def fake_engine(key, context, path, limit):
        asked.append(key)
        return reverse_image.Result(key, key)

    results = reverse_image.search(
        object(), [source], {"reverse_image_engines": "yandex"}, runner=fake_engine
    )

    assert asked == ["yandex"]
    assert [result.key for result in results] == ["yandex"]


def test_harvest_keeps_real_copies_and_drops_the_provider_chrome():
    page = """
    <html><body>
      <a href="https://www.google.com/search?q=x">Google</a>
      <a href="https://www.blog.example/post/1">A blog post that used the photo</a>
      <img src="https://cdn.example/photos/child-copy.jpg">
      <script src="https://ssl.gstatic.com/app.js"></script>
      <img src="https://www.yastatic.net/logo.svg">
      <a href="https://ads.doubleclick.net/track">ad</a>
    </body></html>
    """

    pages, images = reverse_image.harvest(page, "lens")

    assert pages == ["https://www.blog.example/post/1"]
    assert images == ["https://cdn.example/photos/child-copy.jpg"]


def test_a_google_redirect_wrapper_is_unwrapped():
    page = '<a href="https://www.google.com/url?q=https://news.example/story%3Fid%3D2">x</a>'

    pages, _ = reverse_image.harvest(page, "lens")

    assert pages == ["https://news.example/story?id=2"]


def test_a_captcha_is_reported_as_blocked_not_as_no_results(monkeypatch):
    class Response:
        url = "https://lens.google.com/v3/upload"
        text = staticmethod(lambda: "<html>unusual traffic from your network</html>")

    class Context:
        request = type("R", (), {"post": staticmethod(lambda *a, **k: Response())})()

    result = reverse_image._run_lens(Context(), Path("/dev/null"), 10)

    assert result.status == "blocked"
    assert "captcha" in result.note


def test_results_from_several_photos_are_merged_per_engine(tmp_path):
    photos = [_photo(tmp_path / f"p{index}.jpg", size=(600, 600)) for index in range(3)]
    pages = iter(["https://a.example/1", "https://b.example/2", "https://c.example/3"])

    def fake_engine(key, context, path, limit):
        return reverse_image.Result(key, key, pages=[next(pages)])

    results = reverse_image.search(
        object(),
        photos,
        {"reverse_image_engines": "lens", "reverse_image_max_photos": 3},
        runner=fake_engine,
    )

    assert len(results) == 1
    assert results[0].pages == [
        "https://a.example/1",
        "https://b.example/2",
        "https://c.example/3",
    ]
