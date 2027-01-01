"""Artist, title and readable audio file names for tracks."""

from __future__ import annotations

import re
import unicodedata

MAX_SLUG = 60
# Upload noise only; anything that marks a different recording stays.
_NOISE = re.compile(
    r"\s*(?:\((?:official (?:audio|video|music video)|lyric video|visualizer|hd|hq|audio)\)"
    r"|\[official\b[^\]]*\]|\[(?:hq|hd)(?: audio)?\])",
    re.IGNORECASE,
)
_DASH = re.compile(r" [-\u2013\u2014] ")
_APOSTROPHES = str.maketrans("", "", "'\u2019\u2018\u00b4`")
# Letters that NFKD does not reduce to ASCII.
_LETTERS = str.maketrans({"\u00f8": "o", "\u00e6": "ae", "\u0153": "oe", "\u00df": "ss",
                          "\u0111": "d", "\u0142": "l", "\u00fe": "th", "&": " and "})


def _clean(title: str) -> str:
    return " ".join(_NOISE.sub("", title).split()) or title.strip()


def artist_and_title(listing_title: str, channel: str, details: dict | None) -> tuple[str, str, str]:
    """(artist, title, name_source) for a track; `details` is yt-dlp's description of it, if any."""
    details = details or {}
    artist, track = (details.get("artist") or "").strip(), (details.get("track") or "").strip()
    if artist and track:
        return artist, _clean(track), "youtube-music"
    uploader = channel.strip().removesuffix(" - Topic").strip()
    parts = _DASH.split(listing_title, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and _clean(parts[1]):
        left, right = parts[0].strip(), _clean(parts[1])
        if right.startswith("(") and right.endswith(")"):
            # "Song - (some edit)": the bracket qualifies the song, it is not a title
            return uploader, f"{left} {right}", "channel"
        if uploader and right.casefold() == uploader.casefold() != left.casefold():
            return right, left, "title-split"  # written as "title - artist" by the artist's own channel
        return left, right, "title-split"
    head, colon, tail = listing_title.partition(": ")
    if colon and head.strip() and _clean(tail) and len(head.split()) <= 4:
        return head.strip(), _clean(tail), "title-split"  # "Artist: Title"
    return uploader, _clean(listing_title), "channel"


def slug(text: str) -> str:
    """Lowercase ASCII words joined by hyphens, at most 60 characters; may be empty."""
    text = text.translate(_APOSTROPHES)  # "don't" reads as "dont", not "don-t"
    text = unicodedata.normalize("NFKD", text.lower().translate(_LETTERS))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(text) > MAX_SLUG:
        cut = text.rfind("-", 0, MAX_SLUG + 1)
        text = text[:cut if cut > 0 else MAX_SLUG].strip("-")
    return text


def file_name(artist: str, title: str, video_id: str, ext: str, taken: set[str]) -> str:
    """`<artist>--<title><ext>`, with the video id added if the name is in `taken` (any case)."""
    first, second = slug(artist), slug(title)
    if not first and not second:
        return video_id + ext
    stem = f"{first or 'unknown'}--{second or 'unknown'}"
    used = {name.casefold() for name in taken}
    name, number = stem + ext, 1
    while name.casefold() in used:
        name = f"{stem}--{video_id}{'' if number == 1 else f'-{number}'}{ext}"
        number += 1
    return name
