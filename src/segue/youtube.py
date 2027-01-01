"""Write-back to YouTube: move planning, snapshots and a thin API client.

The client has five calls for writing back (list_items, move_item, delete_item,
create_playlist, add_item) and two that only ingest uses (playlist_title,
video_details), so tests can swap in a fake. Positions are 0-based; a move is "remove,
then insert at position" (the docs do not say so; seen live). Every write is
followed by a read-back.
"""

from __future__ import annotations

import json
import re
import time
from bisect import bisect_left
from collections import Counter
from collections.abc import Hashable, Sequence
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path

from segue import config, store

SCOPES = ["https://www.googleapis.com/auth/youtube"]
WRITE_UNITS = 50
DEFAULT_MAX_UNITS = 9000
_BEFORE_RESTORE = "-before-restore"


_RETRY_WAITS = (2, 4, 8, 16)  # seconds
_READ_WAITS = (2, 4, 8, 16, 30)  # a read right after a write can be stale


class Stop(Exception):
    """A run that must end; the message is for the owner."""


class YouTubeError(Stop):
    pass


class QuotaExceeded(YouTubeError):
    pass


class VideoUnavailable(YouTubeError):
    """YouTube will not add this video (deleted, private or blocked)."""


class PlaylistNotFound(YouTubeError):
    pass


# Reasons an insert gives for a video that cannot be added. Seen live: HTTP 404
# videoNotFound for a nonexistent id. Private or blocked videos are untested.
_UNAVAILABLE = {"videoNotFound"}


# --- pure logic ---------------------------------------------------------------


def _longest_increasing(values: list[int]) -> set[int]:
    """The values of one longest increasing subsequence."""
    tails: list[int] = []  # index of the smallest tail for each length
    previous: list[int] = []
    for i, value in enumerate(values):
        length = bisect_left(tails, value, key=values.__getitem__)
        previous.append(tails[length - 1] if length else -1)
        tails[length : length + 1] = [i]
    kept: set[int] = set()
    i = tails[-1] if tails else -1
    while i >= 0:
        kept.add(values[i])
        i = previous[i]
    return kept


def plan_moves(current_ids: list[Hashable], target_ids: list[Hashable]) -> list[tuple[Hashable, int]]:
    """Fewest (id, new_position) moves that turn current into target. Ids must be unique."""
    if len(set(current_ids)) != len(current_ids) or Counter(current_ids) != Counter(target_ids):
        raise ValueError("current and target must hold the same unique ids")
    rank = {item: i for i, item in enumerate(target_ids)}
    kept = _longest_increasing([rank[item] for item in current_ids])
    order = list(current_ids)
    moves = []
    for i, item in enumerate(target_ids):
        if i in kept:
            continue
        order.remove(item)
        position = order.index(target_ids[i - 1]) + 1 if i else 0
        order.insert(position, item)
        moves.append((item, position))
    return moves


def label(video_ids: list[str]) -> list[tuple[str, int]]:
    """Make ids unique when a video is in a playlist more than once."""
    seen: Counter[str] = Counter()
    keys = []
    for video_id in video_ids:
        keys.append((video_id, seen[video_id]))
        seen[video_id] += 1
    return keys


def plan_apply(
    items: list[dict], order: list[str], excluded: list[str], added: set[str]
) -> tuple[list[dict], list[str], list[str], list[str]]:
    """(items to remove, videos to insert, final order, videos left after the proposal's tracks).

    Only excluded videos are removed. Extra copies and videos the proposal does
    not mention stay, at the end, in the order they are in now. A proposal track
    that is not on YouTube is inserted only if the owner accepted it as a new
    track (`added`).
    """
    dropped = set(excluded)
    removals = [item for item in items if item["video_id"] in dropped]
    wanted = Counter(order)
    leftovers = []
    for item in items:
        video_id = item["video_id"]
        if video_id in dropped:
            continue
        if wanted[video_id]:
            wanted[video_id] -= 1
        else:
            leftovers.append(video_id)
    missing = list(wanted.elements())
    deleted = [video_id for video_id in missing if video_id not in added]
    if deleted:
        raise Stop(
            "the proposal has videos that are no longer on YouTube; nothing was written. "
            f"Run `segue ingest` again. Missing: {', '.join(deleted)}"
        )
    return removals, [v for v in order if v in set(missing)], order + leftovers, leftovers


def plan_restore(
    items: list[dict], snapshot: list[str], removed: set[str]
) -> tuple[list[str], list[str], list[str], list[str]]:
    """(videos to re-insert, final order, videos added since, videos gone and left out).

    Videos the apply removed are re-inserted. Others that have gone since were
    deleted by the owner and stay deleted. Nothing is ever deleted.
    """
    unused = Counter(item["video_id"] for item in items)
    additions, ordered, gone, placed = [], [], [], Counter()
    for video_id in snapshot:
        if unused[video_id]:
            unused[video_id] -= 1
            placed[video_id] += 1
        elif video_id in removed:
            additions.append(video_id)
        else:
            gone.append(video_id)
            continue
        ordered.append(video_id)
    added = []
    for item in items:
        if placed[item["video_id"]]:
            placed[item["video_id"]] -= 1
        else:
            added.append(item["video_id"])
    return additions, ordered + added, added, gone


def describe(playlist_id: str, video_ids: list[str]) -> str:
    """One line per video, with its title when the playlist data has it."""
    path = store.playlist_file(playlist_id)
    tracks = store.read_json(path)["tracks"] if path.exists() else []
    titles = {t["video_id"]: t["title"] for t in tracks}
    lines = (f"  {store.track_name(v, titles.get(v))} [{v}]" for v in video_ids)
    return "\n".join(lines).encode("ascii", "replace").decode()


def _listed_titles(playlist_id: str) -> dict[str, str]:
    path = store.playlist_file(playlist_id)
    tracks = store.read_json(path)["tracks"] if path.exists() else []
    return {t["video_id"]: t.get("title") or "" for t in tracks}


# --- snapshots ----------------------------------------------------------------


def snapshot_dir(playlist_id: str) -> Path:
    return store.playlist_dir(playlist_id) / "snapshots"


def save_snapshot(
    playlist_id: str,
    items: list[dict],
    code: str | None = None,
    original: str | None = None,
    removed: Sequence[str] = (),
) -> Path:
    """Save the current order. Without a proposal code it is restore's safety copy.

    `original` names the first snapshot of an apply that took several runs.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    suffix = "" if code else _BEFORE_RESTORE
    path = snapshot_dir(playlist_id) / f"{stamp}{suffix}.json"
    number = 0
    while path.exists():  # the Windows clock is coarse; never overwrite a snapshot
        number += 1
        path = path.with_name(f"{stamp}_{number:03}{suffix}.json")
    data = {"playlist_id": playlist_id, "code": code, "completed": False, "original": original}
    store.write_json(path, {**data, "removed": list(removed), "items": items})
    return path


def latest_snapshot(playlist_id: str) -> Path | None:
    """Newest snapshot taken by apply. Restore's own safety copies are skipped."""
    paths = [p for p in snapshot_dir(playlist_id).glob("*.json") if not p.stem.endswith(_BEFORE_RESTORE)]
    return max(paths, key=lambda p: p.stem, default=None)


def removed_since(playlist_id: str, path: Path) -> set[str]:
    """Videos removed by the apply that took this snapshot, or by any later one."""
    later = [p for p in snapshot_dir(playlist_id).glob("*.json") if p.stem > path.stem]
    return {video_id for p in [path, *later] for video_id in store.read_json(p).get("removed", [])}


def original_snapshot(path: Path) -> Path:
    """The snapshot holding the order from before the first run of this apply."""
    name = store.read_json(path).get("original")
    return path.with_name(name) if name else path


def unfinished_snapshot(playlist_id: str, code: str | None = None) -> Path | None:
    """The latest apply snapshot, if that apply (of `code`, if given) is still open."""
    path = latest_snapshot(playlist_id)
    if path is None:
        return None
    data = store.read_json(path)
    if data.get("completed") is not False or (code and data.get("code") != code):
        return None
    return path


def close_snapshot(path: Path | None) -> None:
    """End an apply's chain: it finished, or a restore undid it."""
    if path:
        store.write_json(path, {**store.read_json(path), "completed": True})


# --- writing ------------------------------------------------------------------


def check_units(units: int, max_units: int) -> None:
    if units > max_units:
        raise Stop(f"this needs {units} quota units, more than --max-units {max_units}; nothing was written.")


def reorder(
    client,
    playlist_id: str,
    items: list[dict],
    target: list[str],
    *,
    additions: Sequence[str] = (),
    removals: Sequence[dict] = (),
    code: str | None = None,
    skip_unavailable: bool = False,
    target_name: str,
    max_units: int,
    resume: str,
    dry_run: bool = False,
) -> list[str]:
    """Insert, move, read back, and only then delete and read back again.

    `target` is the final order; `code` is the proposal code when applying, None
    when restoring. Returns the additions skipped as unavailable.
    """
    going = [item["video_id"] for item in removals]
    # Until the deletions, the videos to be removed sit after everything else.
    moves = plan_moves(label([i["video_id"] for i in items] + list(additions)), label(target + going))
    changes = len(additions) + len(moves) + len(removals)
    units = changes * WRITE_UNITS
    planned = f"{len(removals)} removals, {len(additions)} additions and {len(moves)} moves planned"
    print(f"{planned}, {units} quota units.")
    if additions:
        print("to be added to the playlist:")
        print(describe(playlist_id, list(additions)))
    if removals:
        print("to be removed from the playlist:")
        print(describe(playlist_id, going))
    if dry_run:
        titles = _listed_titles(playlist_id)
        for (video_id, _), position in moves:
            name = store.track_name(video_id, titles.get(video_id))
            print(f"  move {name} [{video_id}] to position {position + 1}".encode("ascii", "replace").decode())
        print("dry run: nothing was written.")
        return []
    check_units(units, max_units)
    if not changes:
        close_snapshot(unfinished_snapshot(playlist_id, code))
        print("the playlist is already in this order; nothing to write.")
        return []

    previous = unfinished_snapshot(playlist_id, code) if code else None
    first = original_snapshot(previous) if previous else None
    snapshot = save_snapshot(playlist_id, items, code, first.name if first else None, going)
    print(f"snapshot of the order before writing: {snapshot}")
    undo = f"segue restore {playlist_id} --snapshot \"{snapshot}\""
    if first:
        undo = (
            f"To undo this run: {undo}\n"
            f"To undo everything: segue restore {playlist_id} --snapshot \"{first}\""
        )
    else:
        undo = f"To undo: {undo}"
    print(undo)

    def verify(expected: list[str]) -> None:
        after = read_back(client, playlist_id, expected)
        if after != expected:
            wrong = sum(a != b for a, b in zip(after, expected)) + abs(len(after) - len(expected))
            raise Stop(f"MISMATCH: after writing, {wrong} positions on YouTube differ from {target_name}.\n{undo}")

    done = 0
    skipped: list[str] = []
    try:
        everything = list(items)
        for video_id in additions:
            try:
                item_id = client.add_item(playlist_id, video_id)
            except VideoUnavailable as error:
                if not skip_unavailable:
                    raise YouTubeError(f"cannot add {video_id}: {error}") from None
                skipped.append(video_id)
                continue
            everything.append({"item_id": item_id, "video_id": video_id})
            done += 1
        target = list(target)
        for video_id in skipped:
            del target[len(target) - 1 - target[::-1].index(video_id)]
        keys = label([item["video_id"] for item in everything])
        by_key = dict(zip(keys, everything))
        for key, position in plan_moves(keys, label(target + going)):
            item = by_key[key]
            client.move_item(playlist_id, item["item_id"], item["video_id"], position)
            done += 1
        verify(target + going)
        if removals:
            for item in removals:
                client.delete_item(item["item_id"])
                done += 1
            verify(target)
    except YouTubeError as error:
        when = " tomorrow" if isinstance(error, QuotaExceeded) else ""
        raise Stop(
            f"stopped after {done} of {changes} changes ({done * WRITE_UNITS} quota units used): {error}\n"
            f"Run `{resume}` again{when} to continue.\n{undo}"
        ) from None

    close_snapshot(snapshot if code else unfinished_snapshot(playlist_id))
    print(f"used {done * WRITE_UNITS} quota units.")
    print(f"done: read the playlist back and it matches {target_name}.")
    return skipped


def read_back(client, playlist_id: str, expected: list[str]) -> list[str]:
    """The videos in the playlist, re-read until they match `expected` or we give up.

    YouTube can answer with the old contents for a few seconds after a write.
    """
    for wait in (*_READ_WAITS, None):
        after = [item["video_id"] for item in client.list_items(playlist_id)]
        if after == expected or wait is None:
            break
        time.sleep(wait)
    return after


# --- API client ---------------------------------------------------------------


def _translate(error) -> YouTubeError:
    """Turn a googleapiclient HttpError into a message for the owner."""
    try:
        reason = json.loads(error.content)["error"]["errors"][0]["reason"]
    except (ValueError, KeyError, IndexError, TypeError):
        reason = ""
    if error.resp.status == 403 and reason == "quotaExceeded":
        return QuotaExceeded("YouTube's daily allowance is used up.")
    if reason == "manualSortRequired":
        return YouTubeError(
            "YouTube only lets segue reorder a playlist that is sorted manually. "
            "Set the playlist's sort order to Manual on YouTube, then rerun."
        )
    message = f"YouTube refused the request (HTTP {error.resp.status} {reason})"
    if reason == "playlistNotFound":
        return PlaylistNotFound(message)
    if reason in _UNAVAILABLE:
        return VideoUnavailable(message)
    return YouTubeError(message)


class YouTubeClient:
    def __init__(self, service) -> None:
        self._service = service

    def _execute(self, request):
        import httplib2
        from google.auth.exceptions import GoogleAuthError
        from googleapiclient.errors import HttpError

        try:
            for wait in (*_RETRY_WAITS, None):
                try:
                    return request.execute()
                except HttpError as error:
                    # 409: the write was aborted, e.g. just after a playlist is created.
                    if error.resp.status != 409 or wait is None:
                        raise _translate(error) from error
                    time.sleep(wait)
        except (OSError, HTTPException, httplib2.HttpLib2Error, GoogleAuthError) as error:
            raise YouTubeError(f"could not reach YouTube ({type(error).__name__}: {error})") from error

    def list_items(self, playlist_id: str) -> list[dict]:
        items: list[dict] = []
        token = None
        while True:
            page = self._execute(
                self._service.playlistItems().list(
                    part="snippet,contentDetails,status",
                    playlistId=playlist_id,
                    maxResults=50,
                    pageToken=token,
                )
            )
            items += [
                {"item_id": item["id"], "video_id": item["contentDetails"]["videoId"]}
                for item in page.get("items", [])
            ]
            token = page.get("nextPageToken")
            if not token:
                return items

    def playlist_title(self, playlist_id: str) -> str:
        page = self._execute(self._service.playlists().list(part="snippet", id=playlist_id))
        return next((item["snippet"]["title"] for item in page.get("items", [])), "")

    def video_details(self, video_ids: list[str]) -> dict[str, dict]:
        """{video id: {title, channel, duration, tags}}; videos YouTube will not show are left out.

        The keys are the ones yt-dlp uses. One call (1 quota unit) per 50 ids.
        """
        found: dict[str, dict] = {}
        for start in range(0, len(video_ids), 50):
            batch = video_ids[start:start + 50]
            page = self._execute(self._service.videos().list(part="snippet,contentDetails", id=",".join(batch)))
            for item in page.get("items", []):
                snippet = item.get("snippet", {})
                found[item["id"]] = {
                    "title": snippet.get("title") or "",
                    "channel": snippet.get("channelTitle") or "",
                    "duration": _seconds(item.get("contentDetails", {}).get("duration") or ""),
                    "tags": snippet.get("tags") or [],
                }
        return found

    def move_item(self, playlist_id: str, item_id: str, video_id: str, position: int) -> None:
        snippet = {**_snippet(playlist_id, video_id), "position": position}
        self._execute(
            self._service.playlistItems().update(part="snippet", body={"id": item_id, "snippet": snippet})
        )

    def delete_item(self, item_id: str) -> None:
        self._execute(self._service.playlistItems().delete(id=item_id))

    def create_playlist(self, title: str) -> str:
        body = {"snippet": {"title": title}, "status": {"privacyStatus": "private"}}
        return self._execute(self._service.playlists().insert(part="snippet,status", body=body))["id"]

    def add_item(self, playlist_id: str, video_id: str) -> str:
        """Append a video; returns the new playlist-item id."""
        body = {"snippet": _snippet(playlist_id, video_id)}
        return self._execute(self._service.playlistItems().insert(part="snippet", body=body))["id"]


def _seconds(duration: str) -> int:
    """An ISO 8601 duration such as PT1H2M3S in seconds; 0 if it cannot be read."""
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", duration)
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups()) if match else (0, 0, 0, 0)
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def _snippet(playlist_id: str, video_id: str) -> dict:
    return {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}


def token_file() -> Path:
    """Where the saved sign-in is kept."""
    return config.ROOT / "secrets" / "token.json"


def _credentials(interactive: bool = True):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    client_secret, token = config.ROOT / "secrets" / "client_secret.json", token_file()
    creds = Credentials.from_authorized_user_file(str(token), SCOPES) if token.exists() else None
    if creds and creds.valid:
        return creds
    if creds and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            if not interactive:
                raise Stop("the saved Google sign-in no longer works (it expires after 7 days).") from None
            print("the saved Google sign-in no longer works (it expires after 7 days); signing in again.")
            creds = None
    if not creds or not creds.valid:
        if not interactive:
            raise Stop("there is no usable saved Google sign-in.")
        if not client_secret.exists():
            raise Stop(f"{client_secret} is missing; follow docs/google-setup.md.")
        print("opening your browser to sign in to Google...")
        creds = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPES).run_local_server(port=0)
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(creds.to_json(), encoding="utf-8")
    return creds


def connect(interactive: bool = True) -> YouTubeClient:
    """A signed-in client. With `interactive` false, raise Stop rather than open a browser."""
    from google.auth.exceptions import GoogleAuthError
    from googleapiclient.discovery import build

    try:
        return YouTubeClient(build("youtube", "v3", credentials=_credentials(interactive)))
    except (OSError, GoogleAuthError) as error:
        raise YouTubeError(f"could not sign in to Google ({type(error).__name__}: {error})") from error
