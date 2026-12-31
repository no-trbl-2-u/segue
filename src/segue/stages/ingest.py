"""Ingest: list a playlist and download the audio that is not cached yet (PLAN.md phase 1)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from segue import store

_GONE = {"[Private video]", "[Deleted video]", "[Unavailable video]"}
_STOP = "if more than 10% of tracks fail to download, pause and find another way to get audio."
_WATCH = "https://www.youtube.com/watch?v="


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-download", action="store_true", help="only list the tracks")
    parser.add_argument("--limit", type=int, metavar="N", help="download at most N missing tracks")
    parser.add_argument("--tracks", nargs="+", metavar="URL", help="video links that make up a local playlist")
    parser.add_argument("--from", nargs="+", dest="sources", metavar="NAME",
                        help="merge ingested playlists into a local playlist")


def _yt_dlp(*args: str):
    """Run the project's own yt-dlp and return the finished process."""
    import subprocess

    command = [sys.executable, "-m", "yt_dlp", "--js-runtimes", "node", "--encoding", "utf-8", *args]
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _reason(stderr: str) -> str:
    """A short explanation taken from yt-dlp's error output."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    text = (errors or lines or ["yt-dlp failed without a message"])[-1]
    return text.removeprefix("ERROR:").strip()[:200]


def _info(url: str, *flags: str) -> tuple[dict | None, str]:
    """yt-dlp's JSON description of a link, or None and the reason."""
    result = _yt_dlp("-J", *flags, url)
    try:
        info = json.loads(result.stdout)
    except json.JSONDecodeError:
        info = None
    if isinstance(info, dict):
        return info, ""
    return None, _reason(result.stderr)


def _track(video_id: str, info: dict, position: int) -> dict:
    return {
        "video_id": video_id,
        "title": info.get("title") or "",
        "channel": info.get("channel") or info.get("uploader") or "",
        "duration_s": int(info.get("duration") or 0),
        "position": position,
    }


def _list_playlist(url: str) -> tuple[str, list[dict], dict[str, str]]:
    info, reason = _info(url, "--flat-playlist")
    if info is None:
        raise SystemExit(f"segue: could not list the playlist: {reason}")
    tracks, gone = [], {}
    for position, entry in enumerate(e for e in info.get("entries") or [] if e and e.get("id")):
        tracks.append(_track(entry["id"], entry, position))
        if entry.get("title") in _GONE:
            gone[entry["id"]] = f"unavailable on YouTube: {entry['title'].strip('[]').lower()}"
    return info.get("title") or "", tracks, gone


def _list_links(urls: list[str]) -> tuple[list[dict], dict[str, str]]:
    tracks, gone = [], {}
    for position, url in enumerate(urls):
        info, reason = _info(url, "--no-playlist")
        if info is None:
            parsed = urlparse(url)
            video_id = parse_qs(parsed.query).get("v", [parsed.path.rstrip("/").split("/")[-1]])[0]
            gone[video_id] = reason
        else:
            video_id = info["id"]
        tracks.append(_track(video_id, info or {}, position))
    return tracks, gone


def _merge(*lists: list[dict]) -> list[dict]:
    """The lists joined, first copy of each video kept, positions renumbered."""
    merged: dict[str, dict] = {}
    for track in (t for tracks in lists for t in tracks):
        merged.setdefault(track["video_id"], track)
    return [{**track, "position": position} for position, track in enumerate(merged.values())]


def _keep_added(tracks: list[dict], previous: list[dict]) -> list[dict]:
    """Append accepted suggestions that the fresh listing does not contain."""
    listed = {track["video_id"] for track in tracks}
    kept = [t for t in previous if t.get("added") and t["video_id"] not in listed]
    return tracks + [{**t, "position": len(tracks) + i} for i, t in enumerate(kept)]


def _download(video_id: str) -> str | None:
    """Download one track's audio. Returns why it failed, or None."""
    folder = str(store.audio_dir()).replace("%", "%%")  # % is special in yt-dlp templates
    result = _yt_dlp("--no-playlist", "-f", "bestaudio", "-o", f"{folder}/%(id)s.%(ext)s", _WATCH + video_id)
    if result.returncode != 0:
        return _reason(result.stderr)
    if store.audio_path(video_id) is None:
        return "yt-dlp finished but no audio file appeared"
    return None


def run(args: argparse.Namespace) -> int:
    playlist_id, url = store.resolve_playlist(args.playlist)
    path = store.playlist_file(playlist_id)
    previous = store.read_json(path) if path.exists() else {}

    if args.sources:
        if url or previous.get("url"):
            raise SystemExit("segue: --from builds a local playlist; give it a new name")
        sources = [store.load_playlist(store.resolve_playlist(n)[0])["tracks"] for n in args.sources]
        title = previous.get("title") or playlist_id
        linked, failed = _list_links(args.tracks or [])
        tracks = _merge(previous.get("tracks", []), *sources, linked)
    elif args.tracks:
        if url:
            raise SystemExit("segue: --tracks builds a local playlist; give it a name, not a playlist URL")
        title = previous.get("title") or playlist_id
        tracks, failed = _list_links(args.tracks)
        tracks = _keep_added(tracks, previous.get("tracks", []))
    else:
        url = url or previous.get("url")
        if url:
            title, tracks, failed = _list_playlist(url)
            tracks = _keep_added(tracks, previous.get("tracks", []))
        else:  # a local playlist: fetch whatever is still missing
            playlist = store.load_playlist(playlist_id)
            title, tracks = playlist["title"], playlist["tracks"]
            failed = {}

    ids = list(dict.fromkeys(track["video_id"] for track in tracks))
    cached = {video_id for video_id in ids if store.audio_path(video_id)}
    failed = {video_id: reason for video_id, reason in failed.items() if video_id not in cached}
    playlist = {
        "playlist_id": playlist_id,
        "title": title,
        "url": url,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tracks": tracks,
    }

    def save() -> None:
        entries = [{"video_id": v, "reason": r} for v, r in failed.items()]
        store.write_json(path, {**playlist, "failed": entries})

    save()

    downloaded = 0
    if not args.no_download:
        missing = [v for v in ids if v not in cached and v not in failed][: args.limit]
        if missing:
            store.audio_dir().mkdir(parents=True, exist_ok=True)
        for number, video_id in enumerate(missing, 1):
            print(f"downloading {number}/{len(missing)}: {video_id}", flush=True)
            reason = _download(video_id)
            if reason is None:
                downloaded += 1
            else:
                failed[video_id] = reason
                save()  # keep the reason even if the run is stopped

    still_missing = sum(store.audio_path(v) is None for v in ids)
    print(
        f"{len(ids)} tracks listed, {len(cached)} already cached, {downloaded} downloaded now, "
        f"{len(failed)} failed, {still_missing} still missing."
    )
    for video_id, reason in failed.items():
        print(f"  failed {video_id}: {reason}".encode("ascii", "replace").decode())

    if len(failed) * 10 > len(ids):
        print(f"STOP: {len(failed)} of {len(ids)} tracks failed. PLAN.md stop condition: \"{_STOP}\"")
        return 3
    return 0
