"""The owner's rulings: stored per playlist, resolved and placed (design sections 4 and 9)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from segue import store

# type -> fewest tracks
TYPES = {"before": 2, "apart": 2, "together": 2, "chapter": 1, "exclude": 1}


@dataclass
class Resolved:
    excluded: set[str]
    chains: list[list[str]]              # length >= 2, not inside a set
    sets: list[list[list[str]]]          # each set is a list of chains, singles included
    apart: dict[tuple[str, str], str]    # sorted pair -> ruling id
    placed: dict[str, str]               # video id -> chapter id or "parked", from chapter rulings


def _path(playlist_id: str) -> Path:
    return store.playlist_dir(playlist_id) / "rulings.json"


def load(playlist_id: str) -> dict:
    path = _path(playlist_id)
    return store.read_json(path) if path.exists() else {"next_id": 1, "rulings": []}


def save(playlist_id: str, data: dict) -> None:
    store.write_json(_path(playlist_id), data)


def add(data: dict, type: str, tracks: list[str], said: str, chapter: str | None = None) -> dict:
    """Append a ruling to `data` (changed in place) and return `data`."""
    if type not in TYPES:
        raise SystemExit(f"segue: unknown ruling type {type!r}; use one of {', '.join(TYPES)}")
    if len(set(tracks)) != len(tracks) or len(tracks) < TYPES[type]:
        raise SystemExit(f"segue: a {type} ruling needs at least {TYPES[type]} different track ids")
    if (type == "chapter") != bool(chapter):
        raise SystemExit("segue: name a chapter for a chapter ruling, and only for that type")
    ruling = {"id": f"r{data['next_id']}", "type": type, "tracks": list(tracks)}
    if chapter:
        ruling["chapter"] = chapter
    ruling["said"] = said
    ruling["added"] = datetime.now(timezone.utc).date().isoformat()
    data["rulings"].append(ruling)
    data["next_id"] += 1
    return data


def remove(data: dict, ruling_id: str) -> dict:
    """Lift a ruling from `data` (changed in place) and return `data`."""
    kept = [r for r in data["rulings"] if r["id"] != ruling_id]
    if len(kept) == len(data["rulings"]):
        raise SystemExit(f"segue: there is no ruling {ruling_id}; check the list of rulings")
    data["rulings"] = kept
    return data


def _cite(*rulings: dict) -> str:
    return " and ".join(f'{r["id"]} ("{r.get("said", "")}")' for r in rulings)


def _chains(rulings: list[dict], excluded: set[str]) -> list[list[str]]:
    after: dict[str, tuple[str, dict]] = {}
    prior: dict[str, tuple[str, dict]] = {}
    for r in rulings:
        if r["type"] != "before":
            continue
        for a, b in zip(r["tracks"], r["tracks"][1:]):
            if a in excluded or b in excluded:
                continue
            for links, key, other, what in ((after, a, b, "after"), (prior, b, a, "before")):
                if key in links and links[key][0] != other:
                    raise SystemExit(
                        f"segue: {_cite(r, links[key][1])} put two different tracks right {what} "
                        f"{key}; lift one of them"
                    )
            after[a] = (b, r)
            prior[b] = (a, r)
    chains = []
    for head in sorted(set(after) - set(prior)):
        chain = [head]
        while chain[-1] in after:
            chain.append(after[chain[-1]][0])
        chains.append(chain)
    looped = set(after) - {t for chain in chains for t in chain}
    if looped:
        ruling = after[min(looped)][1]
        raise SystemExit(f"segue: {_cite(ruling)} is part of a circle of before rules; lift one of them")
    return chains


def resolve(data: dict, playlist_ids: set[str], unmeasured: set[str]) -> Resolved:
    rulings = data["rulings"]
    excluded = {t for r in rulings if r["type"] == "exclude" for t in r["tracks"]}
    for r in rulings:
        if r["type"] == "exclude":
            continue
        for t in r["tracks"]:
            if t in excluded:
                continue
            if t not in playlist_ids:
                raise SystemExit(f"segue: {_cite(r)} names {t}, which is not in the playlist; lift it")
            if t in unmeasured:
                raise SystemExit(
                    f"segue: {_cite(r)} names {t}, which is not measured; measure it or lift the ruling"
                )

    chains = _chains(rulings, excluded)

    # One group per chain; each together set merges every group it touches.
    group_of = {t: chain for chain in chains for t in chain}
    groups: list[list[list[str]]] = []
    for r in rulings:
        if r["type"] != "together":
            continue
        present = [t for t in r["tracks"] if t not in excluded]
        if len(present) < 2:
            continue
        merged: list[list[str]] = []
        for t in present:
            chain = group_of.get(t, [t])
            old = next((g for g in groups if chain in g), None)
            if old is not None:
                groups.remove(old)
                merged += old
            elif chain not in merged:
                merged.append(chain)
        groups.append(merged)
    sets = sorted(sorted(g) for g in groups)
    free = [c for c in chains if not any(c in g for g in sets)]

    apart: dict[tuple[str, str], str] = {}
    placed: dict[str, str] = {}
    placed_by: dict[str, dict] = {}
    for r in rulings:
        present = [t for t in r["tracks"] if t not in excluded]
        if r["type"] == "apart":
            for i, a in enumerate(present):
                for b in present[i + 1:]:
                    if a != b:
                        apart.setdefault(tuple(sorted((a, b))), r["id"])
        elif r["type"] == "chapter":
            for t in present:
                if t in placed and placed[t] != r["chapter"]:
                    raise SystemExit(
                        f"segue: {_cite(placed_by[t], r)} put {t} in different chapters; lift one of them"
                    )
                placed[t] = r["chapter"]
                placed_by[t] = r
    return Resolved(excluded, free, sets, apart, placed)


def sections(
    data: dict, resolved: Resolved, chapter_order: list[str], member: dict[str, str]
) -> dict[str, str]:
    """Return `member` after chapter rulings and bundle placement; the argument is not changed."""
    result = dict(member)
    bundles = [list(c) for c in resolved.chains]
    bundles += [[t for chain in s for t in chain] for s in resolved.sets]
    bundled = {t for b in bundles for t in b}
    bundles += [[t] for t in sorted(resolved.placed) if t not in bundled]

    def naming(tracks: list[str], *types: str) -> list[dict]:
        return [r for r in data["rulings"] if r["type"] in types and set(r["tracks"]) & set(tracks)]

    for bundle in bundles:
        named = {resolved.placed[t] for t in bundle if t in resolved.placed}
        parked = [member.get(t) == "parked" for t in bundle]
        if named:
            cited = _cite(*naming(bundle, "chapter"))
            if len(named) > 1:
                raise SystemExit(
                    f"segue: {cited} put tracks that must stay together in different chapters; "
                    "lift one of them"
                )
            target = named.pop()
            if target != "parked" and target not in chapter_order:
                raise SystemExit(f"segue: {cited} names chapter {target}, which does not exist; lift it")
        elif all(parked):
            target = "parked"
        elif any(parked):
            raise SystemExit(
                f"segue: {_cite(*naming(bundle, 'before', 'together'))} joins parked and unparked tracks; "
                "add a chapter ruling to say where they go"
            )
        else:
            counts = Counter(member[t] for t in bundle if member.get(t) in chapter_order)
            if not counts:
                raise SystemExit(
                    f"segue: {_cite(*naming(bundle, 'before', 'together'))} has tracks with no chapter; "
                    "run `segue chapters`"
                )
            target = min(counts, key=lambda c: (-counts[c], chapter_order.index(c)))
        for t in bundle:
            result[t] = target
    return result
