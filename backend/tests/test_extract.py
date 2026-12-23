"""Who published the page: author, site and date read from its own metadata."""

from __future__ import annotations

import extract

ARTICLE = """
<html><head>
<title>Class trip photos | Riverdale Primary</title>
<meta name="author" content="Jane Smith" />
<meta property="og:site_name" content="Riverdale Primary" />
<meta property="article:published_time" content="2026-03-14" />
</head><body><p>Photos from the trip.</p></body></html>
"""

JUNK_AUTHOR = """
<html><head>
<meta name="author" content="Authority control databases" />
<meta property="og:site_name" content="Wikimedia Foundation, Inc." />
</head><body><p>x</p></body></html>
"""


def test_author_and_site_are_read_from_the_page():
    identity = extract.page_identity(ARTICLE, "https://riverdale.example/photos")
    assert identity["author"] == "Jane Smith"
    assert identity["sitename"] == "Riverdale Primary"
    assert identity["date"].startswith("2026")


def test_a_junk_author_field_is_ignored():
    identity = extract.page_identity(JUNK_AUTHOR, "https://example.org/x")
    assert identity["author"] == ""
    assert extract.best_author(JUNK_AUTHOR, "https://example.org/x") == (
        "Wikimedia Foundation, Inc."
    )


def test_empty_html_is_harmless():
    assert extract.page_identity("", "")["author"] == ""
    assert extract.best_author("", "") == ""
