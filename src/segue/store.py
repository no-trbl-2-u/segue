"""Where things live on disk, and small JSON helpers shared by every stage.

Layout (all under the data directory unless noted):

    cache/audio/<video id>.<ext>            downloaded audio (cache directory)
    data/tracks/<video id>.json             one Measurement per track, shared by all playlists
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

Tests point SEGUE_CACHE_DIR and SEGUE_DATA_DIR at temporary folders.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from segue import config

_NOT_AUDIO = {".part", ".ytdl", ".json", ".tmp"}


def cache_dir() -> Path:
    return Path(os.environ.get("SEGUE_CACHE_DIR") or config.CACHE_DIR)


def data_dir() -> Path:
    return Path(os.environ.get("SEGUE_DATA_DIR") or config.DATA_DIR)


def audio_dir() -> Path:
    return cache_dir() / "audio"


def audio_path(video_id: str) -> Path | None:
    """The cached audio file for a track, or None if it is not downloaded."""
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


def load_measurement(video_id: str) -> dict | None:
    """The stored measurement, or None if there is none or the file is unreadable JSON."""
    path = track_file(video_id)
    if not path.exists():
        return None
    try:
        data = read_json(path)
    except ValueError:  # covers bad JSON and bad UTF-8
        return None
    return data if isinstance(data, dict) else None
