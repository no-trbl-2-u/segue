"""`segue suggest`: search YouTube for candidate tracks, rank them by fit, record verdicts.

Nothing joins a playlist without `--accept`. State lives in
data/playlists/<id>/candidates.json:

    {"candidates": [{"video_id", "title", "channel", "duration_s", "query",
                     "target", "fit", "nearest": [ids], "status", "found_at"}]}

`status` is "pending", "accepted" or "rejected". A candidate is never offered twice.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

from segue import config, store
from segue.stages import ingest

MIN_SECONDS = 30
NEAREST = 3


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--query", action="append", metavar="TEXT", help="search YouTube (repeatable)")
    parser.add_argument("--per-query", type=int, default=8, metavar="N", help="results per search (default 8)")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--chapter", metavar="CH", help="rank by fit to this chapter")
    target.add_argument("--like", action="extend", nargs="+", metavar="ID",
                        help="rank by fit to these tracks (write an id starting with - as --like=ID)")
    parser.add_argument("--accept", action="extend", nargs="+", metavar="ID",
                        help="add candidates to the playlist (--accept=ID if it starts with -)")
    parser.add_argument("--reject", action="extend", nargs="+", metavar="ID",
                        help="never offer these again (--reject=ID if it starts with -)")
    parser.add_argument("--list", action="store_true", help="show the pending candidates")


def _ascii(text: str) -> str:
    return text.encode("ascii", "replace").decode()


def _candidates_file(playlist_id: str) -> Path:
    return store.playlist_dir(playlist_id) / "candidates.json"


def _read_candidates(playlist_id: str) -> list[dict]:
    path = _candidates_file(playlist_id)
    return store.read_json(path)["candidates"] if path.exists() else []


def _fingerprint(video_id: str) -> list[float] | None:
    return (store.load_measurement(video_id) or {}).get("fingerprint")


def _target(playlist: dict, args: argparse.Namespace) -> tuple[str, dict[str, list[float]]]:
    """What candidates are compared with: a label and {video id: fingerprint}."""
    if args.like:
        missing = [v for v in args.like if _fingerprint(v) is None]
        if missing:
            raise SystemExit(f"segue: no fingerprint for {' '.join(missing)}; run `segue measure` first.")
        label, ids = "like:" + ",".join(args.like), args.like
    elif args.chapter:
        path = store.playlist_dir(playlist["playlist_id"]) / "chapters.json"
        chapters = store.read_json(path)["chapters"] if path.exists() else []
        found = next((c for c in chapters if c["id"] == args.chapter), None)
        if found is None:
            raise SystemExit(f"segue: there is no chapter {args.chapter}; run `segue chapters` to see them.")
        label, ids = f"chapter:{args.chapter}", found["tracks"]
    else:
        label, ids = "playlist", [t["video_id"] for t in playlist["tracks"]]
    prints = {v: fp for v in ids if (fp := _fingerprint(v)) is not None}
    if not prints:
        raise SystemExit("segue: no target track has a fingerprint; run `segue measure` first.")
    return label, prints


def fit_to(fingerprint: list[float], targets: dict[str, list[float]]) -> tuple[float, list[str]]:
    """Similarity to the targets' mean direction, and the closest target tracks."""
    import numpy as np

    ids = sorted(targets)
    rows = np.asarray([targets[v] for v in ids], dtype=float)
    vector = np.asarray(fingerprint, dtype=float)
    mean = rows.mean(axis=0)
    norm = np.linalg.norm(mean)
    fit = float(vector @ (mean / norm)) if norm > 0 else 0.0
    closest = np.argsort(-(rows @ vector), kind="stable")[:NEAREST]
    return round(fit, 4), [ids[i] for i in closest]


def _search(queries: list[str], per_query: int, known: set[str], max_seconds: float) -> list[dict]:
    """New, suitably long search results as {video_id, title, channel, duration_s, query}."""
    found: list[dict] = []
    seen = set(known)
    errors = 0
    for query in queries:
        info, reason = ingest._info(f"ytsearch{per_query}:{query}", "--flat-playlist")
        if info is None:
            errors += 1
            print(_ascii(f"search failed for {query!r}: {reason}"))
            continue
        for entry in info.get("entries") or []:
            video_id = (entry or {}).get("id")
            if not video_id or video_id in seen:
                continue
            duration = entry.get("duration")
            if not duration or not MIN_SECONDS <= duration <= max_seconds:
                continue
            seen.add(video_id)
            track = ingest._track(video_id, entry, 0)
            del track["position"]
            found.append({**track, "query": query})
    if errors == len(queries):
        raise SystemExit("segue: every search failed; try again later.")
    return found


def _fetch_and_measure(playlist_id: str, found: list[dict]) -> None:
    """Download and measure through the public commands, using a helper playlist."""
    from segue import cli

    helper = f"{playlist_id}--candidates"
    urls = [ingest._WATCH + c["video_id"] for c in found]
    # A nonzero result means some tracks failed; the others are still usable.
    cli.main(["ingest", helper, "--tracks", *urls])
    cli.main(["measure", helper])


def _print_pending(playlist: dict, candidates: list[dict]) -> None:
    pending = sorted((c for c in candidates if c["status"] == "pending"),
                     key=lambda c: (c["fit"] is None, -(c["fit"] or 0), c["video_id"]))
    if not pending:
        print("no pending candidates.")
        return
    titles = {c["video_id"]: c["title"] for c in candidates}
    titles.update({t["video_id"]: t.get("title") or "" for t in playlist["tracks"]})
    print(f"{len(pending)} pending candidates (fit: 1.00 is the closest):")
    print(f"{'fit':>5}  {'id':<11}  {'len':>5}  {'title':<50}  nearest track")
    for c in pending:
        fit = "-" if c["fit"] is None else f"{c['fit']:.2f}"
        length = f"{c['duration_s'] // 60}:{c['duration_s'] % 60:02d}"
        nearest = titles.get(c["nearest"][0]) or c["nearest"][0] if c["nearest"] else "-"
        print(_ascii(f"{fit:>5}  {c['video_id']:<11}  {length:>5}  {c['title'][:50]:<50}  {nearest[:40]}"))


def _verdicts(playlist: dict, accept: list[str], reject: list[str]) -> int:
    playlist_id = playlist["playlist_id"]
    candidates = _read_candidates(playlist_id)
    by_id = {c["video_id"]: c for c in candidates}
    unknown = [v for v in [*accept, *reject] if v not in by_id]
    if unknown:
        raise SystemExit(f"segue: not a candidate: {' '.join(unknown)}; nothing was changed.")
    both = sorted(set(accept) & set(reject))
    if both:
        raise SystemExit(f"segue: both accepted and rejected: {' '.join(both)}; nothing was changed.")

    # Rejecting an earlier acceptance takes the added track out again.
    tracks = [t for t in playlist["tracks"] if not (t.get("added") and t["video_id"] in reject)]
    present = {t["video_id"] for t in tracks}
    for video_id in reject:
        by_id[video_id]["status"] = "rejected"
    for video_id in accept:
        candidate = by_id[video_id]
        candidate["status"] = "accepted"
        if video_id in present:
            continue
        present.add(video_id)
        tracks.append({
            **{key: candidate[key] for key in ("video_id", "title", "channel", "duration_s")},
            "position": max((t["position"] for t in tracks), default=-1) + 1,
            "added": True,
        })
    if tracks != playlist["tracks"]:
        store.write_json(store.playlist_file(playlist_id), {**playlist, "tracks": tracks})
    store.write_json(_candidates_file(playlist_id), {"candidates": candidates})
    print(f"accepted {len(set(accept))}, rejected {len(set(reject))}.")
    return 0


def run(args: argparse.Namespace) -> int:
    playlist_id, _ = store.resolve_playlist(args.playlist)
    playlist = store.load_playlist(playlist_id)
    verdict = bool(args.accept or args.reject)
    if sum((bool(args.query), verdict, args.list)) != 1:
        raise SystemExit("segue: give one of --query, --accept/--reject or --list.")
    if verdict:
        return _verdicts(playlist, args.accept or [], args.reject or [])
    if args.list:
        _print_pending(playlist, _read_candidates(playlist_id))
        return 0

    if args.per_query < 1:
        raise SystemExit("segue: --per-query must be at least 1.")
    label, targets = _target(playlist, args)  # fail before searching if there is nothing to compare with
    known = {t["video_id"] for t in playlist["tracks"]}
    known |= {c["video_id"] for c in _read_candidates(playlist_id)}
    max_seconds = config.load()["order"]["park_over_minutes"] * 60
    found = _search(args.query, args.per_query, known, max_seconds)

    new: list[dict] = []
    if found:
        _fetch_and_measure(playlist_id, found)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for track in found:
            video_id = track["video_id"]
            if store.audio_path(video_id) is None:
                print(f"could not download {video_id}; a later search may offer it again.")
                continue
            fingerprint = _fingerprint(video_id)
            fit, nearest = (None, []) if fingerprint is None else fit_to(fingerprint, targets)
            new.append({**track, "target": label, "fit": fit, "nearest": nearest,
                        "status": "pending", "found_at": now})
    # Read again: verdicts may have been given while this run was downloading.
    candidates = _read_candidates(playlist_id)
    recorded = {c["video_id"] for c in candidates}
    candidates += [c for c in new if c["video_id"] not in recorded]
    store.write_json(_candidates_file(playlist_id), {"candidates": candidates})
    print(f"{len(new)} new candidates.")
    _print_pending(playlist, candidates)
    return 0
