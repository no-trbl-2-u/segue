"""Where things live on disk, and small JSON helpers shared by every stage.

Layout (all under the data directory unless noted):

    cache/audio/<video id>.<ext>            audio as first downloaded (cache directory)
    cache/audio/<artist>--<title>.<ext>     the same file once it has been named
    cache/audio/index.json                  {video id: file name} for every named file
    data/tracks/<video id>.json             one record per track, shared by all playlists; see TRACK RECORD
    data/playlists/<playlist id>/
        playlist.json                       see PLAYLIST SCHEMA
        chapters.json, proposal.json, rulings.json, log.md, snapshots/

PLAYLIST SCHEMA (playlist.json):

    {
      "playlist_id": "PL...",              # YouTube id, or a local name for a list of links
      "title": "...",
      "url": "https://..." | null,
      "fetched_at": "2026-12-31T12:00:00Z",
      "tracks": [
        {"video_id": "...", "title": "...", "channel": "...", "duration_s": 123, "position": 0}
      ],
      "failed": [{"video_id": "...", "reason": "..."}]
    }

TRACK RECORD (data/tracks/<video id>.json): one flat object that several
stages add to. Every writer goes through `update_track`, which merges, so a
stage only ever changes the keys it owns:

    ingest   video_id, url, artist, title, album, year, channel, name_source,
             audio_file, source_tags, details_at
    measure  whole, intro, outro, duration_s, sampled, measured_at, fingerprint,
             the summary keys key, camelot, key_dependable, tempo_bpm,
             tempo_dependable, loudness_db, brightness_hz, root,
             root_confidence, mode, mode_dependable, tuning_cents,
             tuning_confidence,
             and analysis, analysis_version, measure_version (every value is
             described in
             segue/analysis.py)
    tag      tags, tag_sources, tag_scores, tagged_at

A record counts as measured when it holds any key outside the ingest and tag
lists above.

Tests point SEGUE_CACHE_DIR and SEGUE_DATA_DIR at temporary folders.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from segue import config

_NOT_AUDIO = {".part", ".ytdl", ".json", ".tmp"}
# Track record keys written by ingest and tag; a record with only these is not measured.
_NOT_MEASUREMENT = {
    "video_id", "url", "artist", "title", "album", "year", "channel", "name_source",
    "audio_file", "source_tags", "details_at",
    "tags", "tag_sources", "tag_scores", "tagged_at",
}


def cache_dir() -> Path:
    return Path(os.environ.get("SEGUE_CACHE_DIR") or config.CACHE_DIR)


def data_dir() -> Path:
    return Path(os.environ.get("SEGUE_DATA_DIR") or config.DATA_DIR)


def audio_dir() -> Path:
    return cache_dir() / "audio"


def audio_index_file() -> Path:
    return audio_dir() / "index.json"


def audio_index() -> dict[str, str]:
    """{video id: file name} for audio files that have been given a readable name."""
    path = audio_index_file()
    if not path.exists():
        return {}
    try:
        data = read_json(path)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def audio_path(video_id: str) -> Path | None:
    """The cached audio file for a track, or None if it is not downloaded.

    A named file is found through index.json; a file not yet named is found
    as <video id>.<ext>.
    """
    named = audio_index().get(video_id)
    if named:
        path = audio_dir() / named
        if path.exists():
            return path
    for path in sorted(audio_dir().glob(f"{video_id}.*")):
        if path.suffix not in _NOT_AUDIO:
            return path
    return None


def playlist_dir(playlist_id: str) -> Path:
    return data_dir() / "playlists" / playlist_id


def playlist_file(playlist_id: str) -> Path:
    return playlist_dir(playlist_id) / "playlist.json"


def track_file(video_id: str) -> Path:
    return data_dir() / "tracks" / f"{video_id}.json"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(obj, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def resolve_playlist(arg: str) -> tuple[str, str | None]:
    """Turn a command-line playlist argument into (playlist id, url or None).

    `arg` is a name from segue.local.toml, a playlist URL, or the id/name of a
    playlist already under data/playlists/.
    """
    url = config.load().get("playlists", {}).get(arg, arg)
    if "://" in url:
        listed = parse_qs(urlparse(url).query).get("list")
        if not listed:
            raise SystemExit(f"segue: no playlist id (list=...) in {url}")
        return listed[0], url
    return arg, None


def load_playlist(playlist_id: str) -> dict:
    path = playlist_file(playlist_id)
    if not path.exists():
        raise SystemExit(f"segue: playlist {playlist_id} is not ingested yet; run `segue ingest` first")
    return read_json(path)


def load_track(video_id: str) -> dict | None:
    """The stored record for a track, measured or not; None if absent or unreadable."""
    path = track_file(video_id)
    if not path.exists():
        return None
    try:
        data = read_json(path)
    except ValueError:  # covers bad JSON and bad UTF-8
        return None
    return data if isinstance(data, dict) else None


def track_name(video_id: str, listed: str | None = None) -> str:
    """How every stage shows a track: "Artist - Title" from its record, else the listing title, else the id."""
    record = load_track(video_id) or {}
    if record.get("artist") and record.get("title"):
        return f"{record['artist']} - {record['title']}"
    return listed or video_id


def track_names(tracks: list[dict]) -> dict[str, str]:
    """{video id: track_name} for a playlist's listed tracks, in their order."""
    names: dict[str, str] = {}
    for track in tracks:
        if track["video_id"] not in names:
            names[track["video_id"]] = track_name(track["video_id"], track.get("title"))
    return names


def load_measurement(video_id: str) -> dict | None:
    """The track record if it holds measurements, else None."""
    record = load_track(video_id)
    if record is None or not (record.keys() - _NOT_MEASUREMENT):
        return None
    return record


def update_track(video_id: str, fields: dict) -> dict:
    """Merge `fields` into the track record and save it. Returns the new record.

    Keys not named in `fields` are kept, so stages do not erase each other's work.
    """
    record = load_track(video_id) or {}
    record.update(fields)
    record["video_id"] = video_id
    write_json(track_file(video_id), record)
    return record
