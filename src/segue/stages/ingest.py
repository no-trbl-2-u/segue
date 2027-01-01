"""Ingest: list a playlist, download the audio that is not cached yet (PLAN.md phase 1),
describe each track, and give the cached files readable names."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from segue import naming, store

_GONE = {"[Private video]", "[Deleted video]", "[Unavailable video]"}
_STOP = "if more than 10% of tracks fail to download, pause and find another way to get audio."
_WATCH = "https://www.youtube.com/watch?v="
_BATCH = 10  # links per yt-dlp process when fetching details
MAX_SOURCE_TAGS = 20


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-download", action="store_true", help="only list the tracks")
    parser.add_argument("--limit", type=int, metavar="N", help="download at most N missing tracks")
    parser.add_argument("--tracks", nargs="+", metavar="URL", help="video links that make up a local playlist")
    parser.add_argument("--from", nargs="+", dest="sources", metavar="NAME",
                        help="merge ingested playlists into a local playlist")
    parser.add_argument("--no-details", action="store_true",
                        help="do not fetch track details; name from the listing only")
    renaming = parser.add_mutually_exclusive_group()
    renaming.add_argument("--rename", action="store_true",
                          help="only rename cached audio to <artist>--<title>")
    renaming.add_argument("--name", nargs=3, metavar=("VIDEO_ID", "ARTIST", "TITLE"),
                          help="only correct one track's name; write an id starting with - as id:-abc")
    parser.add_argument("--dry-run", action="store_true", help="with --rename, print the changes only")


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


def _ascii(text: str) -> str:
    return text.encode("ascii", "replace").decode()


def _details(info: dict, video_id: str) -> dict:
    """The record keys taken from yt-dlp's description of one video."""
    years = [int(str(y)[:4]) for y in (info.get("release_year"), info.get("release_date")) if y]
    tags = (naming.slug(str(t)) for t in [*(info.get("tags") or []), *(info.get("categories") or [])])
    return {
        "url": info.get("webpage_url") or _WATCH + video_id,
        "album": info.get("album"),
        "year": min(years, default=None),  # a remaster's year is later than the release date
        "source_tags": list(dict.fromkeys(t for t in tags if t))[:MAX_SOURCE_TAGS],
        "details_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _fetch_details(video_ids: list[str]) -> dict[str, dict]:
    """yt-dlp's description of each video that could be fetched."""
    found: dict[str, dict] = {}
    for start in range(0, len(video_ids), _BATCH):
        batch = video_ids[start:start + _BATCH]
        print(f"fetching details {start + 1}-{start + len(batch)} of {len(video_ids)}", flush=True)
        result = _yt_dlp("--no-playlist", "--skip-download", "--dump-json", *(_WATCH + v for v in batch))
        for line in result.stdout.splitlines():
            try:
                info = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(info, dict) and info.get("id") in batch:
                found[info["id"]] = info
        errors = result.stderr.splitlines()
        for video_id in batch:
            if video_id not in found:
                mine = [e for e in errors if e.startswith("ERROR:") and video_id in e]
                reason = _reason("\n".join(mine) or result.stderr)
                print(_ascii(f"no details for {video_id}: {reason}"), file=sys.stderr, flush=True)
    return found


def _named(track: dict, record: dict, info: dict | None = None) -> dict:
    """The name keys for a track: kept if already recorded, else derived."""
    keys = ("artist", "title", "name_source")
    source = record.get("name_source")
    if source == "owner" or (source and info is None):
        return {key: record.get(key) or "" for key in keys}
    title = track.get("title") or (info or {}).get("title") or ""
    channel = record.get("channel") or track.get("channel") or ""
    if title in _GONE:
        title, channel = "", ""
    return dict(zip(keys, naming.artist_and_title(title, channel, info)))


def _describe_tracks(tracks: dict[str, dict], skip: dict[str, str], fetch: bool) -> None:
    """Write each track's details, name and current file name to its record."""
    records = {v: store.load_track(v) or {} for v in tracks if v not in skip}
    found = _fetch_details([v for v, r in records.items() if not r.get("details_at")]) if fetch else {}
    for video_id, record in records.items():
        track, info = tracks[video_id], found.get(video_id)
        fields: dict = {}
        if info is not None:
            channel = info.get("channel") or info.get("uploader") or track.get("channel") or ""
            fields = {**_details(info, video_id), "channel": channel}
        elif not record.get("channel"):
            fields = {"channel": track.get("channel") or ""}
        fields.setdefault("url", record.get("url") or _WATCH + video_id)
        fields |= _named(track, {**record, **fields}, info)
        path = store.audio_path(video_id)
        if path is not None:
            fields["audio_file"] = path.name
        if any(key not in record or record[key] != value for key, value in fields.items()):
            store.update_track(video_id, fields)


def _index() -> dict[str, str]:
    """The audio index, refusing to continue over one that cannot be read."""
    path = store.audio_index_file()
    if not path.exists():
        return {}
    index = store.audio_index()
    if not index and path.read_text(encoding="utf-8", errors="replace").strip() != "{}":
        raise SystemExit(f"segue: {path} is damaged; repair or move it before renaming.")
    return index


def _move(video_id: str, path: Path, name: str, index: dict[str, str]) -> None:
    """Rename one audio file so that audio_path finds it at every step, even after a crash."""
    plain = path.with_name(video_id + path.suffix)
    target = path.with_name(name)
    if path != plain:
        if plain.exists():
            raise OSError(f"{plain.name} already exists")
        os.rename(path, plain)
    if target != plain:
        if target.exists():
            raise OSError(f"{name} already exists")
        index[video_id] = name  # points nowhere until the rename, so <video id>.* is used
        store.write_json(store.audio_index_file(), index)
        os.rename(plain, target)
    elif index.pop(video_id, None) is not None:
        store.write_json(store.audio_index_file(), index)


def _rename(tracks: dict[str, dict], dry_run: bool) -> int:
    """Give every cached file of these tracks its readable name, in playlist order."""
    index = _index()
    folder = store.audio_dir()
    taken = {p.name.casefold() for p in folder.glob("*")} | {n.casefold() for n in index.values()}
    renamed = failed = unchanged = undetailed = 0
    for video_id, track in tracks.items():
        path = store.audio_path(video_id)
        if path is None:
            continue
        record = store.load_track(video_id) or {}
        undetailed += not record.get("details_at")
        fields = _named(track, record)
        taken.discard(path.name.casefold())
        name = naming.file_name(fields["artist"], fields["title"], video_id, path.suffix, taken)
        if name != path.name:
            print(_ascii(f"{path.name} -> {name}"), flush=True)
        if not dry_run:
            try:
                if name != path.name:
                    _move(video_id, path, name, index)
                    renamed += 1
                else:
                    unchanged += 1
                    if name != video_id + path.suffix and index.get(video_id) != name:
                        index[video_id] = name
                        store.write_json(store.audio_index_file(), index)
                store.update_track(video_id, {**fields, "audio_file": name})
            except OSError as error:
                failed += 1
                current = store.audio_path(video_id)
                name = current.name if current else path.name
                print(_ascii(f"could not rename {path.name}: {error}"), file=sys.stderr)
        elif name != path.name:
            renamed += 1
        else:
            unchanged += 1
        taken.add(name.casefold())
    verb = "would be renamed" if dry_run else "renamed"
    print(f"{renamed} {verb}, {unchanged} already named, {failed} failed.")
    if undetailed:
        print(f"note: {undetailed} tracks have no details yet; `segue ingest` without --rename fetches them.")
    return 1 if failed else 0


def _correct(tracks: dict[str, dict], video_id: str, artist: str, title: str) -> int:
    """Store the owner's name for one track and rename its file."""
    video_id = video_id.removeprefix("id:")
    if video_id not in tracks:
        raise SystemExit(f"segue: {video_id} is not in this playlist.")
    _index()  # fail before recording anything if the index is damaged
    store.update_track(video_id, {"artist": artist, "title": title, "name_source": "owner"})
    if store.audio_path(video_id) is None:
        print("name saved; there is no audio file to rename.")
        return 0
    return _rename({video_id: tracks[video_id]}, dry_run=False)


def run(args: argparse.Namespace) -> int:
    playlist_id, url = store.resolve_playlist(args.playlist)
    if args.dry_run and not args.rename:
        raise SystemExit("segue: --dry-run only goes with --rename.")
    if args.rename or args.name:
        tracks = {}
        for track in store.load_playlist(playlist_id)["tracks"]:
            tracks.setdefault(track["video_id"], track)
        return _correct(tracks, *args.name) if args.name else _rename(tracks, args.dry_run)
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

    by_id: dict[str, dict] = {}
    for track in tracks:
        by_id.setdefault(track["video_id"], track)
    _describe_tracks(by_id, failed, fetch=not args.no_details)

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
