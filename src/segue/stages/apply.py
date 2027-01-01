"""segue apply <playlist> <code>: write an approved proposal to YouTube."""

from __future__ import annotations

import argparse
import sys

from segue import proposal, store, youtube


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("code", help="code of the proposal the owner approved")
    parser.add_argument("--new", metavar="TITLE", help="create a new private playlist instead of reordering")
    parser.add_argument("--dry-run", action="store_true", help="show the plan and write nothing")
    parser.add_argument("--max-units", type=int, default=youtube.DEFAULT_MAX_UNITS, help="quota ceiling for this run")


def _approved(playlist_id: str, code: str) -> dict:
    """The proposal, if it is exactly the one approved and still current."""
    p = proposal.load(playlist_id)
    if p.get("draft") or not p.get("code"):
        raise youtube.Stop("the proposal is a draft and cannot be applied; nothing was written.")
    actual = proposal.code_for(playlist_id, p["order"], p["excluded"])
    if p["playlist_id"] != playlist_id or not actual == p["code"] == code:
        raise youtube.Stop(
            f"code {code} does not match the current proposal. The owner must approve this exact "
            "proposal; nothing was written."
        )
    changed = proposal.is_stale(p)
    if changed:
        raise youtube.Stop(
            f"the proposal is out of date; changed since it was made: {', '.join(changed)}. "
            "Run `segue order` and `segue report` again; nothing was written."
        )
    if not p["order"]:
        raise youtube.Stop("the proposal has an empty order.")
    return p


def _create(
    source_id: str, code: str, title: str, order: list[str], max_units: int, dry_run: bool
) -> None:
    """Build a new playlist. The state file lets a rerun continue a stopped one."""
    if dry_run:
        units = (len(order) + 1) * youtube.WRITE_UNITS
        print(f"new private playlist {title!r} with {len(order)} tracks, {units} quota units.")
        names = store.track_names(store.load_playlist(source_id)["tracks"])
        for number, video_id in enumerate(order, 1):
            name = names.get(video_id) or store.track_name(video_id)
            print(f"  {number}. {name} [{video_id}]".encode("ascii", "replace").decode())
        print("dry run: nothing was written.")
        return

    state_file = store.playlist_dir(source_id) / "new_playlist.json"
    state = store.read_json(state_file) if state_file.exists() else None
    if state and (state["code"], state["title"], state["done"]) != (code, title, False):
        state = None
    client = youtube.connect()
    present: set[str] = set()
    if state:
        try:
            present = {item["video_id"] for item in client.list_items(state["new_id"])}
        except youtube.PlaylistNotFound:
            state = None
    skipped: list[str] = state["skipped"] if state else []
    todo = [v for v in order if v not in present and v not in skipped]
    units = (len(todo) + (0 if state else 1)) * youtube.WRITE_UNITS
    print(f"new private playlist {title!r}: {len(todo)} tracks to add, {units} quota units.")
    youtube.check_units(units, max_units)
    if not state:
        new_id = client.create_playlist(title)
        state = {"code": code, "title": title, "new_id": new_id, "skipped": skipped, "done": False}
        store.write_json(state_file, state)
    url = f"https://www.youtube.com/playlist?list={state['new_id']}"
    print(f"adding to {url}")

    created = units // youtube.WRITE_UNITS - len(todo)  # 1 if this run made the playlist
    done = 0
    try:
        for video_id in todo:
            try:
                client.add_item(state["new_id"], video_id)
                done += 1
            except youtube.VideoUnavailable:
                skipped.append(video_id)
                store.write_json(state_file, state)
        expected = [v for v in order if v not in skipped]
        after = youtube.read_back(client, state["new_id"], expected)
    except youtube.YouTubeError as error:
        raise youtube.Stop(
            f"stopped after adding {done} of {len(todo)} tracks "
            f"({(done + created) * youtube.WRITE_UNITS} quota units used): {error}\n"
            f"The new playlist's id is {state['new_id']}. Run the same command again to continue into it."
        ) from None
    store.write_json(state_file, {**state, "done": True})
    print(f"used {(done + created) * youtube.WRITE_UNITS} quota units.")
    if skipped:
        print("skipped because YouTube will not add them (unavailable, private or deleted):")
        print(youtube.describe(source_id, skipped))
    if after != expected:
        raise youtube.Stop(f"MISMATCH: the new playlist does not match the proposal; check {url}")
    print("done: read the new playlist back and it matches the proposal.")


def _clear_added(playlist_id: str, order: list[str]) -> None:
    """Once on YouTube, an accepted track is an ordinary one: deleting it must stick."""
    playlist = store.load_playlist(playlist_id)
    flagged = [t for t in playlist["tracks"] if t.get("added") and t["video_id"] in set(order)]
    for track in flagged:
        del track["added"]
    if flagged:
        store.write_json(store.playlist_file(playlist_id), playlist)


def run(args: argparse.Namespace) -> int:
    playlist_id, _ = store.resolve_playlist(args.playlist)
    try:
        p = _approved(playlist_id, args.code)
        if args.new:
            _create(playlist_id, args.code, args.new, p["order"], args.max_units, args.dry_run)
        else:
            client = youtube.connect()
            items = client.list_items(playlist_id)
            tracks = store.load_playlist(playlist_id)["tracks"]
            added = {t["video_id"] for t in tracks if t.get("added") is True}
            removals, additions, target, leftovers = youtube.plan_apply(items, p["order"], p["excluded"], added)
            if leftovers:
                print("extra copies and videos not in the proposal, kept at the end:")
                print(youtube.describe(playlist_id, leftovers))
            youtube.reorder(
                client,
                playlist_id,
                items,
                target,
                removals=removals,
                additions=additions,
                code=args.code,
                target_name="the proposal",
                max_units=args.max_units,
                resume=f"segue apply {args.playlist} {args.code}",
                dry_run=args.dry_run,
            )
            if not args.dry_run:
                _clear_added(playlist_id, p["order"])
    except youtube.Stop as stop:
        print(f"segue apply: {stop}", file=sys.stderr)
        return 1
    return 0
