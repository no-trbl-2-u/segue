"""segue restore <playlist>: put a playlist back to a saved snapshot."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from segue import store, youtube


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--snapshot", type=Path, help="snapshot file (default: the order from before the first apply)")
    parser.add_argument("--max-units", type=int, default=youtube.DEFAULT_MAX_UNITS, help="quota ceiling for this run")


def run(args: argparse.Namespace) -> int:
    playlist_id, _ = store.resolve_playlist(args.playlist)
    try:
        path = args.snapshot
        if path is None:
            latest = youtube.latest_snapshot(playlist_id)
            path = youtube.original_snapshot(latest) if latest else None
        if path is None or not path.exists():
            raise youtube.Stop(f"no snapshot found for {playlist_id}.")
        snapshot = store.read_json(path)
        if snapshot["playlist_id"] != playlist_id:
            raise youtube.Stop(f"that snapshot belongs to {snapshot['playlist_id']}, not {playlist_id}.")
        print(f"restoring from {path}")
        client = youtube.connect()
        items = client.list_items(playlist_id)
        additions, target, added, gone = youtube.plan_restore(
            items, [item["video_id"] for item in snapshot["items"]], youtube.removed_since(playlist_id, path)
        )
        if gone:
            print("deleted by you since the snapshot; restore does not add them back:")
            print(youtube.describe(playlist_id, gone))
        if added:
            print("added since the snapshot (by apply or by you); restore does not remove them, they go at the end:")
            print(youtube.describe(playlist_id, added))
        skipped = youtube.reorder(
            client,
            playlist_id,
            items,
            target,
            additions=additions,
            skip_unavailable=True,
            target_name="the snapshot",
            max_units=args.max_units,
            resume=f"segue restore {args.playlist} --snapshot \"{path}\"",
        )
        if skipped:
            print("could NOT be re-added (they may be unavailable now); add them yourself if you can:")
            print(youtube.describe(playlist_id, skipped))
    except youtube.Stop as stop:
        print(f"segue restore: {stop}", file=sys.stderr)
        return 1
    return 0
