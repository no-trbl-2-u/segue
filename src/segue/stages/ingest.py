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

from segue import config, naming, store, youtube

_GONE = {"[Private video]", "[Deleted video]", "[Unavailable video]"}
_STOP = "if more than 10% of tracks fail to download, pause and find another way to get audio."
_WATCH = "https://www.youtube.com/watch?v="
_BATCH = 10  # links per yt-dlp process when fetching details
MAX_SOURCE_TAGS = 20
STOP_CODE = 3  # more than 10% of the tracks failed
BOT_CHECK_HELP = (
    "YouTube is rate-limiting this computer after many downloads; this usually clears in some hours.\n"
    "Instead, the owner can let yt-dlp use their browser's YouTube login by setting\n"
    'cookies_from_browser = "<browser>" under [ingest] in segue.local.toml. That ties the downloads\n'
    "to their account, so it is their decision."
)
_SIGN_IN_HELP = (
    "no saved Google sign-in, so the YouTube API cannot be used. To make one (it opens a browser; "
    "see docs/google-setup.md):\n"
    '  uv run python -c "from segue import youtube; youtube.connect()"'
)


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

    command = [sys.executable, "-m", "yt_dlp", "--js-runtimes", "node", "--encoding", "utf-8"]
    browser = config.load().get("ingest", {}).get("cookies_from_browser")
    if browser:
        command += ["--cookies-from-browser", browser]
    command += args
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _reason(stderr: str) -> str:
    """A short explanation taken from yt-dlp's error output."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    text = (errors or lines or ["yt-dlp failed without a message"])[-1]
    return text.removeprefix("ERROR:").strip()[:200]


def _bot_check(reason: str) -> bool:
    return "not a bot" in reason


class _SignedIn:
    """The YouTube API through the saved sign-in, as a second source. Never opens a browser."""

    def __init__(self) -> None:
        self._client = None
        self._off = False

    def client(self):
        if self._client is None and not self._off:
            self._off = True
            if not youtube.token_file().exists():
                print(_SIGN_IN_HELP)
            else:
                try:
                    self._client = youtube.connect(interactive=False)
                    self._off = False
                except youtube.Stop as error:
                    print(_ascii(f"{error}\n{_SIGN_IN_HELP}"))
        return self._client

    def details(self, video_ids: list[str]) -> dict[str, dict]:
        if not video_ids or self.client() is None:
            return {}
        try:
            return self.client().video_details(video_ids)
        except youtube.Stop as error:
            print(_ascii(f"the YouTube API could not describe the videos: {error}"))
            return {}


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


def _list_signed_in(playlist_id: str, client) -> tuple[str, list[dict], dict[str, str]]:
    ids = [item["video_id"] for item in client.list_items(playlist_id)]
    found = client.video_details(list(dict.fromkeys(ids)))
    tracks, gone = [], {}
    for position, video_id in enumerate(ids):
        info = found.get(video_id)
        if info is None:
            info = {"title": "[Unavailable video]"}
            gone[video_id] = "unavailable on YouTube"
        tracks.append(_track(video_id, info, position))
    return client.playlist_title(playlist_id), tracks, gone


def _list_playlist(url: str, playlist_id: str, api: _SignedIn) -> tuple[str, list[dict], dict[str, str]]:
    info, reason = _info(url, "--flat-playlist")
    if info is None:
        error = f"segue: could not list the playlist: {reason}"
        if _bot_check(reason):
            error += "\n" + BOT_CHECK_HELP
        elif "does not exist" not in reason:
            raise SystemExit(error)
        if api.client() is None:
            raise SystemExit(error)
        try:
            listing = _list_signed_in(playlist_id, api.client())
        except youtube.Stop as stop:
            raise SystemExit(f"{error}\nthe signed-in YouTube API could not either: {stop}") from None
        print("listed with the signed-in YouTube API (yt-dlp could not list this playlist).")
        return listing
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


def _links(urls: list[str], api: _SignedIn) -> tuple[list[dict], dict[str, str], dict[str, dict]]:
    """_list_links, asking the API about the links yt-dlp could not look up.

    Returns the tracks, the lookups that still failed, and what the API supplied.
    """
    tracks, failed = _list_links(urls)
    found = api.details(list(failed))
    for track in tracks:
        if track["video_id"] in found:
            track.update(_track(track["video_id"], found[track["video_id"]], track["position"]))
            failed.pop(track["video_id"], None)
    return tracks, failed, found


def _fill(tracks: list[dict], infos: dict[str, dict]) -> None:
    """Fill the listing's blanks from a description just fetched, else from the track record."""
    for track in tracks:
        record = store.load_track(track["video_id"]) or {}
        info = infos.get(track["video_id"]) or {}
        artist, title = record.get("artist"), record.get("title")
        if not track.get("title"):
            saved = f"{artist} - {title}" if artist and title else title
            track["title"] = info.get("title") or saved or ""
        if not track.get("channel"):
            track["channel"] = info.get("channel") or info.get("uploader") or record.get("channel") or ""
        if not track.get("duration_s"):
            track["duration_s"] = int(info.get("duration") or record.get("duration_s") or 0)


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


def _fetch_details(video_ids: list[str]) -> tuple[dict[str, dict], dict[str, str]]:
    """yt-dlp's description of each video that could be fetched, and why the others could not."""
    found: dict[str, dict] = {}
    reasons: dict[str, str] = {}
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
                reason = reasons[video_id] = _reason("\n".join(mine) or result.stderr)
                print(_ascii(f"no details for {video_id}: {reason}"), file=sys.stderr, flush=True)
    return found, reasons


def _named(track: dict, record: dict, info: dict | None = None) -> dict:
    """The name keys for a track: kept if already recorded, else derived."""
    keys = ("artist", "title", "name_source")
    source = record.get("name_source")
    if source == "owner" or (source and info is None and record.get("title")):
        return {key: record.get(key) or "" for key in keys}
    title = track.get("title") or (info or {}).get("title") or ""
    channel = record.get("channel") or track.get("channel") or ""
    if title in _GONE:
        title, channel = "", ""
    return dict(zip(keys, naming.artist_and_title(title, channel, info)))


def _describe_tracks(tracks: dict[str, dict], skip: dict[str, str], fetch: bool, api: _SignedIn,
                     known: dict[str, dict]) -> tuple[dict[str, dict], dict[str, str], set[str]]:
    """Write each track's details, name and current file name to its record.

    yt-dlp is asked first, as only it gives artist, track and album; the API
    (`known` holds what it has already said) is the second source. Returns every
    description used, why tracks are still without one, and the API's ids.
    """
    records = {v: store.load_track(v) or {} for v in tracks if v not in skip}
    wanted = [v for v, r in records.items() if not r.get("details_at")]
    found, reasons = _fetch_details(wanted) if fetch else ({}, {})
    spare = {v: known[v] for v in wanted if v in known and v not in found}
    spare |= api.details([v for v in reasons if v not in spare])
    for video_id, record in records.items():
        track, info = tracks[video_id], found.get(video_id)
        second = spare.get(video_id)
        fields: dict = {}
        if info is not None:
            channel = info.get("channel") or info.get("uploader") or track.get("channel") or ""
            fields = {**_details(info, video_id), "channel": channel}
        elif second is not None:
            # no details_at: a later run still asks yt-dlp for artist and album
            fields = {"channel": second.get("channel") or record.get("channel") or "",
                      "source_tags": _details(second, video_id)["source_tags"]}
        elif not record.get("channel"):
            fields = {"channel": track.get("channel") or ""}
        fields.setdefault("url", record.get("url") or _WATCH + video_id)
        fields |= _named(track, {**record, **fields}, info or second)
        path = store.audio_path(video_id)
        if path is not None:
            fields["audio_file"] = path.name
        if any(key not in record or record[key] != value for key, value in fields.items()):
            store.update_track(video_id, fields)
    reasons = {v: r for v, r in reasons.items() if v not in spare}
    return {**spare, **found}, reasons, set(spare)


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
    api = _SignedIn()
    lookups: dict[str, str] = {}  # tracks yt-dlp (and the API) could not look up
    supplied: dict[str, dict] = {}  # what the API said about the links

    if args.sources:
        if url or previous.get("url"):
            raise SystemExit("segue: --from builds a local playlist; give it a new name")
        sources = [store.load_playlist(store.resolve_playlist(n)[0])["tracks"] for n in args.sources]
        title = previous.get("title") or playlist_id
        linked, failed, supplied = _links(args.tracks or [], api)
        lookups = dict(failed)
        tracks = _merge(previous.get("tracks", []), *sources, linked)
    elif args.tracks:
        if url:
            raise SystemExit("segue: --tracks builds a local playlist; give it a name, not a playlist URL")
        title = previous.get("title") or playlist_id
        tracks, failed, supplied = _links(args.tracks, api)
        lookups = dict(failed)
        tracks = _keep_added(tracks, previous.get("tracks", []))
    else:
        url = url or previous.get("url")
        if url:
            title, tracks, failed = _list_playlist(url, playlist_id, api)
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

    _fill(tracks, supplied)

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
            listed = next(t["title"] for t in tracks if t["video_id"] == video_id)
            name = store.track_name(video_id, listed)
            print(_ascii(f"downloading {number}/{len(missing)}: {name} [{video_id}]"), flush=True)
            reason = _download(video_id)
            if reason is None:
                downloaded += 1
            else:
                failed[video_id] = reason
                save()  # keep the reason even if the run is stopped

    by_id: dict[str, dict] = {}
    for track in tracks:
        by_id.setdefault(track["video_id"], track)
    infos, reasons, spare = _describe_tracks(by_id, failed, not args.no_details, api, supplied)
    _fill(tracks, infos)
    save()
    if spare or supplied:
        print(f"details for {len(spare | set(supplied))} tracks came from the signed-in YouTube API "
              "(yt-dlp could not fetch them).")
    unknown = {v: r for v, r in {**lookups, **reasons}.items() if v not in infos}

    still_missing = sum(store.audio_path(v) is None for v in ids)
    broke = f" ({len(failed)} failed)" if failed else ""
    print(
        f"{len(ids)} tracks listed, {len(cached)} already cached, {downloaded} downloaded now, "
        f"{still_missing} audio missing{broke}, {len(unknown)} details unavailable."
    )
    names = store.track_names(tracks)
    for video_id, reason in failed.items():
        print(_ascii(f"  failed {names.get(video_id, video_id)} [{video_id}]: {reason}"))
    for video_id, reason in unknown.items():
        if video_id not in failed:
            print(_ascii(f"  details unavailable for {names.get(video_id, video_id)} [{video_id}]: {reason}"))
    if any(_bot_check(r) for r in [*failed.values(), *unknown.values()]):
        print(BOT_CHECK_HELP)

    if len(failed) * 10 > len(ids):
        print(f"STOP: {len(failed)} of {len(ids)} tracks failed. PLAN.md stop condition: \"{_STOP}\"")
        return STOP_CODE
    return 0
