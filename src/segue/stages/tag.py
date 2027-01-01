"""`segue tag`: describe each track by tags (rules in segue.tags, vocabulary in tags.toml)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone

from segue import config, store, tags


def add_arguments(parser: argparse.ArgumentParser) -> None:
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--add", nargs="+", metavar=("VIDEO_ID", "TAG"),
                      help="the owner's tags for a track; quote an id that starts with - as \" -id\"")
    what.add_argument("--drop", nargs="+", metavar=("VIDEO_ID", "TAG"),
                      help="tags the owner does not want on a track")
    what.add_argument("--list", action="store_true", help="print each track's tags and the counts")
    parser.add_argument("--force", action="store_true", help="tag again even if nothing changed")
    parser.add_argument("--all", action="store_true", help="with --list: also show the uploader's tags")


def _ascii(text: str) -> str:
    return text.encode("ascii", "replace").decode()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _embed(vocabulary: dict) -> dict:
    """{prompt: embedding}; loads the model."""
    from segue import fingerprint

    return {prompt: fingerprint.embed_text(prompt) for prompt in tags.prompts(vocabulary)}


def _edit(titles: dict[str, str], values: list[str], adding: bool) -> int:
    flag = "--add" if adding else "--drop"
    video_id, names = values[0].strip(), values[1:]
    if not names:
        raise SystemExit(f"segue: write {flag} VIDEO_ID TAG [TAG ...]")
    if video_id not in titles:
        raise SystemExit(f"segue: {video_id} is not a track of this playlist")
    record = store.load_track(video_id)
    if record is None and store.track_file(video_id).exists():
        raise SystemExit(f"segue: cannot read {store.track_file(video_id)}")
    fields = tags.edit(record or {}, **{"add" if adding else "drop": names})
    store.update_track(video_id, fields)
    print(_ascii(f"{titles[video_id]}: {', '.join(fields['tags']) or 'no tags'}"))
    return 0


def _list(titles: dict[str, str], everything: bool) -> int:
    records = []
    for video_id, title in titles.items():
        record = store.load_track(video_id) or {}
        records.append(record)
        shown = (record.get("tags") or []) if everything else tags._own(record)
        print(_ascii(f"{video_id}  {title}: {', '.join(shown) or '-'}"))
    print()
    for tag, count in tags.counts(records, uploader_tags=everything):
        print(_ascii(f"{count:4d}  {tag}"))
    if not everything:
        print("the uploader's own tags are hidden; --all shows them.")
    return 0


def run(args: argparse.Namespace) -> int:
    playlist = store.load_playlist(store.resolve_playlist(args.playlist)[0])
    titles = store.track_names(playlist["tracks"])
    if args.add or args.drop:
        return _edit(titles, args.add or args.drop, adding=bool(args.add))
    if args.list:
        return _list(titles, args.all)

    vocabulary = tags.load_vocabulary()
    park_minutes = config.load()["order"]["park_over_minutes"]
    todo, unmeasured, unchanged = [], 0, 0
    for video_id in titles:
        record = store.load_measurement(video_id)
        if record is None:
            unmeasured += 1
            continue
        stamp = tags.stamp(record, vocabulary, park_minutes)
        sources = record.get("tag_sources") or {}
        if not args.force and record.get("tagged_at") and stamp.items() <= sources.items():
            unchanged += 1
            continue
        todo.append(video_id)

    embeddings: dict = {}
    if any((store.load_measurement(i) or {}).get("fingerprint") for i in todo):
        embeddings = _embed(vocabulary)
    for video_id in todo:
        record = store.load_measurement(video_id)  # read after the model has loaded
        fields = tags.tag_record(record, vocabulary, embeddings, park_minutes)
        # The same result keeps its date, so a forced run does not touch the file.
        if not record.get("tagged_at") or any(record.get(k) != v for k, v in fields.items()):
            store.update_track(video_id, {**fields, "tagged_at": _now()})
    print(f"tagged {len(todo)}, unchanged {unchanged}, not measured {unmeasured}")
    return 0
