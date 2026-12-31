"""The name track: a typed name becomes public profiles, checked by display name."""

import name_seeds


def test_accents_and_case_do_not_hide_a_name():
    assert name_seeds.display_matches("Båråck  Õbåmå", ["barack", "obama"])
    assert name_seeds.display_matches("Обама Барак", ["barack"]) is False
    assert name_seeds.name_tokens("  Barack   Obama ") == ["barack", "obama"]


def test_one_name_is_enough_to_build_a_directory_address():
    assert (
        name_seeds.facebook_directory_url("Barack")
        == "https://www.facebook.com/public/Barack"
    )
    assert (
        name_seeds.facebook_directory_url("Barack Obama")
        == "https://www.facebook.com/public/Barack-Obama"
    )


def test_instagram_handles_are_guessed_from_a_single_name_too():
    assert name_seeds.handle_candidates("Barack Obama")[0] == "barackobama"
    assert name_seeds.handle_candidates("Barack") == ["barack", "barack_"]
    assert name_seeds.handle_candidates("") == []


def test_facebook_directory_keeps_people_and_drops_furniture():
    anchors = [
        ("https://www.facebook.com/people/Barack-Obamah/pfbid0NLv/", "Barack Obamah"),
        ("https://www.facebook.com/barack.obamha.5", "Barack Obamha"),
        ("https://www.facebook.com/login/?next=x", "Log in"),
        ("https://www.facebook.com/watch/", "Watch"),
        ("https://www.facebook.com/someone.else", "Someone Else"),
        ("/help/contact", "Help"),
    ]
    people = name_seeds.parse_facebook_people(anchors, ["barack"])
    assert [p["display_name"] for p in people] == ["Barack Obamah", "Barack Obamha"]
    assert people[0]["url"].endswith("?sk=photos"), "the photos tab is what we scan"
    assert people[1]["url"] == "https://www.facebook.com/barack.obamha.5?sk=photos"
    assert all(p["label"].startswith("Facebook: ") for p in people)


def test_facebook_directory_says_nothing_when_the_name_is_not_there():
    anchors = [("https://www.facebook.com/someone.else", "Someone Else")]
    assert name_seeds.parse_facebook_people(anchors, ["barack"]) == []


def test_an_instagram_embed_identifies_its_account():
    body = "barackobama Barack Obama 43.4M followers • 1,332 posts View full profile"
    seed = name_seeds.parse_instagram_embed(body, "barackobama", ["barack", "obama"])
    assert seed is not None
    assert seed["display_name"] == "Barack Obama"
    assert seed["url"] == "https://www.instagram.com/barackobama/embed/"
    assert "@barackobama" in seed["label"]


def test_an_instagram_embed_for_someone_else_is_refused():
    body = "someoneelse Jane Doe 120 followers • 3 posts"
    assert name_seeds.parse_instagram_embed(body, "someoneelse", ["barack"]) is None


def test_a_gone_or_private_instagram_page_is_refused():
    gone = "barackobama Sorry, this page isn't available."
    private = "barackobama This account is private 12 followers"
    assert name_seeds.parse_instagram_embed(gone, "barackobama", ["barack"]) is None
    assert name_seeds.parse_instagram_embed(private, "barackobama", ["barack"]) is None


def test_a_name_with_no_letters_asks_for_nothing():
    assert name_seeds.name_tokens("   ") == []
    assert name_seeds.handle_candidates("!!!") == []


def test_an_account_named_like_its_handle_is_still_a_match():
    """@oprah renders as "oprah\\nOprah\\n22M followers" — dropping the handle
    must not drop the person with it."""
    import name_seeds

    body = "oprah\nOprah\n22M followers\n\xa0•\xa0\n1,740 posts\nView full profile on Instagram"
    account = name_seeds.parse_instagram_embed(body, "oprah", ["oprah"])

    assert account is not None
    assert account["display_name"] == "Oprah"
    assert account["url"] == "https://www.instagram.com/oprah/embed/"


def test_a_handle_stacked_above_a_full_name_is_stripped():
    import name_seeds

    body = "barackobama Barack Obama\n135M followers\nView full profile on Instagram"
    account = name_seeds.parse_instagram_embed(body, "barackobama", ["barack"])

    assert account is not None
    assert account["display_name"] == "Barack Obama"
