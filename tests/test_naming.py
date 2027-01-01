import pytest

from segue import naming


@pytest.mark.parametrize("text, expected", [
    ("Caf\u00e9 del M\u00e1r", "cafe-del-mar"),
    ("M\u00f8 & \u00c6ther", "mo-and-aether"),
    ("\u0152uvre, Stra\u00dfe \u0141\u00f3d\u017a \u00de", "oeuvre-strasse-lodz-th"),
    ("\u65e5\u672c", ""),
])
def test_slug(text, expected):
    assert naming.slug(text) == expected


def test_slug_is_cut_at_a_hyphen():
    assert naming.slug("abcdefghi " * 10) == "-".join(["abcdefghi"] * 6)
    assert naming.slug("a" * 80) == "a" * 60


def test_file_name():
    assert naming.file_name("A", "B", "id1", ".opus", set()) == "a--b.opus"
    assert naming.file_name("A", "B", "id1", ".opus", {"A--B.OPUS"}) == "a--b--id1.opus"
    assert naming.file_name("\u65e5", "B", "id1", ".m4a", set()) == "unknown--b.m4a"
    assert naming.file_name("\u65e5", "\u672c", "-id1", ".m4a", set()) == "-id1.m4a"


def test_artist_and_title():
    name = naming.artist_and_title
    assert name("x - y", "c", {"artist": "Eno", "track": "1/1"}) == ("Eno", "1/1", "youtube-music")
    assert name("A \u2013 B - C (Official Music Video) [Official HD]", "c", {}) == ("A", "B - C", "title-split")
    assert name("A - Song (slowed + reverb) (HQ)", "c", None)[1] == "Song (slowed + reverb)"
    assert name("A - Air (Version for Organ) (Audio)", "c", None)[1] == "Air (Version for Organ)"
    assert name("Weightless (Lyric Video)", "Marconi Union - Topic", None) == (
        "Marconi Union", "Weightless", "channel")


def test_title_shapes_seen_in_real_listings():
    name = naming.artist_and_title
    # a bracketed qualifier after the dash belongs to the song
    assert name("Some Song - (Somebody edit)", "Uploader", None) == ("Uploader", "Some Song (Somebody edit)", "channel")
    # "title - artist" on the artist's own channel
    assert name("nightfall - some.artist", "some.artist", None) == ("some.artist", "nightfall", "title-split")
    assert name("some.artist - nightfall", "some.artist", None) == ("some.artist", "nightfall", "title-split")
    # "Artist: Title" when there is no dash
    assert name("Artist: The Title (Label 2005)", "Label", None) == ("Artist", "The Title (Label 2005)", "title-split")
    assert name("a very long sentence that happens to have: a colon", "Chan", None)[2] == "channel"
    assert name("Theme [HQ AUDIO]", "Chan", None) == ("Chan", "Theme", "channel")


def test_slug_drops_apostrophes():
    assert naming.slug("everything's ok, I\u2019m fine") == "everythings-ok-im-fine"
