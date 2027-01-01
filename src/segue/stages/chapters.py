"""`segue chapters`: group a playlist's sequenced tracks into mood chapters (design section 5)."""

from __future__ import annotations

import argparse
import math
from statistics import median
from typing import TYPE_CHECKING

from segue import config, profile, proposal, rulings, store, tags

if TYPE_CHECKING:
    import numpy as np

SINGLE_SCORE = 0.10      # silhouette given to a single group
TIE = 0.01
SPLIT_OVER = 40
SMALLEST = 5
FINGERPRINT_SHARE = 0.8
TOP_TAGS = 5
# tags that name a note or scale say nothing a chapter can be called after
PITCH_TAGS = ("root-", "key-", "mode-")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--regroup", action="store_true", help="group unprotected chapters afresh")
    parser.add_argument("--count", type=int, help="number of chapters (with --regroup or a first run)")
    parser.add_argument("--rename", action="append", metavar="ch03:NAME", help="name a chapter")
    parser.add_argument("--owner", action="store_true", help="with --rename: the owner's name; locks")
    parser.add_argument("--merge", action="append", metavar="ch03,ch05", help="merge into the first")
    parser.add_argument("--move", action="append", metavar="ch03:ID[,ID]", help="the owner's move")
    parser.add_argument("--said", default="", help="the owner's words, stored with --move")
    parser.add_argument("--profile", action="append", metavar="[ch03:|parked:]NAME",
                        help="set the default, a chapter's or the parked section's profile; "
                             "'auto' goes back to picking by tags")
    parser.add_argument("--lock", action="append", metavar="ch03", help="protect from --regroup")
    parser.add_argument("--unlock", action="append", metavar="ch03", help="stop protecting")


def _value(window: dict, key: str, fallback: float) -> float:
    value = window.get(key)
    if value is None or math.isnan(value):
        return fallback
    return float(value)


def features(measurements: list[dict]) -> tuple[str, np.ndarray, np.ndarray]:
    """(mode, X, F). X holds fingerprints (NaN rows where missing, all NaN if unused)."""
    import numpy as np

    n = len(measurements)
    F = np.zeros((n, 3))
    for i, m in enumerate(measurements):
        whole = m.get("whole") or {}
        F[i] = (max(_value(whole, "loudness_db", -60.0), -60.0),
                math.log2(max(_value(whole, "brightness_hz", 50.0), 50.0)),
                math.log1p(max(_value(whole, "pulse", 0.0), 0.0)))
    if n:
        spread = F.std(axis=0)
        flat = spread < 1e-6
        F = np.clip(np.where(flat, 0.0, (F - F.mean(axis=0)) / np.where(flat, 1.0, spread)), -3, 3)

    prints = [m.get("fingerprint") for m in measurements]
    have = [p for p in prints if p is not None]
    if not have or len(have) < FINGERPRINT_SHARE * n:
        return "measurements", np.full((n, 1), np.nan), F
    X = np.full((n, len(have[0])), np.nan)
    for i, p in enumerate(prints):
        if p is not None:
            X[i] = p
    return "fingerprint", X, F


def _has_row(X: np.ndarray, i: int) -> bool:
    import numpy as np

    return bool(np.isfinite(X[i]).all())


def means(X: np.ndarray, F: np.ndarray, groups: list[list[int]]) -> tuple[str, np.ndarray]:
    """One mean row per (non-empty) group, in X if every group has a row there, otherwise in F."""
    import numpy as np

    rows = [[i for i in g if _has_row(X, i)] for g in groups]
    if groups and all(rows):
        return "fingerprint", np.array([X[r].mean(axis=0) for r in rows])
    return "measurements", np.array([F[g].mean(axis=0) for g in groups])


def _closest(row: np.ndarray, centres: np.ndarray) -> int:
    import numpy as np

    return int(np.argmin(np.linalg.norm(centres - row, axis=1)))  # ties: the earlier one


def _nearest(i: int, X: np.ndarray, F: np.ndarray, groups: list[list[int]]) -> int:
    space, centres = means(X, F, groups)
    if space == "fingerprint" and _has_row(X, i):
        return _closest(X[i], centres)
    if space == "fingerprint":
        import numpy as np

        centres = np.array([F[g].mean(axis=0) for g in groups])
    return _closest(F[i], centres)


def _ward(data: np.ndarray, rows: list[int], k: int) -> list[list[int]]:
    """Split `rows` of `data` into k groups, ordered by their first row."""
    if k <= 1:
        return [list(rows)]
    from sklearn.cluster import AgglomerativeClustering

    labels = AgglomerativeClustering(n_clusters=k, linkage="ward").fit_predict(data[rows])
    out: dict[int, list[int]] = {}
    for row, label in zip(rows, labels):
        out.setdefault(int(label), []).append(row)
    return list(out.values())


def _dissolve(data: np.ndarray, groups: list[list[int]]) -> list[list[int]]:
    import numpy as np

    groups = [list(g) for g in groups]
    while len(groups) > 1:
        smallest = min(range(len(groups)), key=lambda g: len(groups[g]))
        if len(groups[smallest]) >= SMALLEST:
            break
        moved = groups.pop(smallest)
        centres = np.array([data[g].mean(axis=0) for g in groups])
        for row in moved:
            groups[_closest(data[row], centres)].append(row)
    return sorted((sorted(g) for g in groups), key=lambda g: g[0])


def _score(data: np.ndarray, rows: list[int], groups: list[list[int]]) -> float:
    if len(groups) < 2:
        return SINGLE_SCORE
    if len(groups) >= len(rows):
        return 0.0
    from sklearn.metrics import silhouette_score

    label = {row: g for g, members in enumerate(groups) for row in members}
    return float(silhouette_score(data[rows], [label[row] for row in rows]))


def group(X: np.ndarray, F: np.ndarray, mode: str, count: int | None = None) -> list[list[int]]:
    """Cluster all tracks (rows sorted by video id) into groups of row indices."""
    total = len(F)
    if not total:
        return []
    data = X if mode == "fingerprint" else F
    rows = [i for i in range(total) if mode != "fingerprint" or _has_row(X, i)]
    n = len(rows)

    if count is not None:
        candidates = [min(max(count, 1), max(1, n // 5))]
    elif n < 16:
        candidates = [1]
    else:
        k_max = min(12, n // 8)
        candidates = list(range(min(k_max, math.ceil(n / 25)), k_max + 1))
    tried = [_dissolve(data, _ward(data, rows, k)) for k in candidates]
    if len(tried) == 1:
        groups = tried[0]
    else:
        scores = [_score(data, rows, g) for g in tried]
        best = max(scores)
        groups = next(g for g, s in zip(tried, scores) if s >= best - TIE)

    # tracks without a fingerprint join by their measurements
    loose = [i for i in range(total) if i not in set(rows)]
    if loose:
        import numpy as np

        centres = np.array([F[g].mean(axis=0) for g in groups])
        for i in loose:
            groups[_closest(F[i], centres)].append(i)
        groups = [sorted(g) for g in groups]

    if count is None:
        waiting, done = list(groups), []
        while waiting:
            members = waiting.pop(0)
            if len(members) <= SPLIT_OVER:
                done.append(members)
                continue
            space = X if mode == "fingerprint" and all(_has_row(X, i) for i in members) else F
            halves = _ward(space, members, 2)
            if len(halves) < 2 or min(map(len, halves)) < SMALLEST:
                done.append(members)
            else:
                waiting += halves
        groups = done
    return sorted(groups, key=lambda g: g[0])


class _Tracks:
    """Measurements and feature rows for a set of video ids, sorted by id."""

    def __init__(self, ids: list[str]) -> None:
        self.ids = sorted(ids)
        self.row = {video_id: i for i, video_id in enumerate(self.ids)}
        self.measurements = [store.load_measurement(i) for i in self.ids]
        self.mode, self.X, self.F = features(self.measurements)

    def rows(self, ids: list[str]) -> list[int]:
        return sorted(self.row[i] for i in ids)


def _new_chapter(doc: dict, tracks: list[str], taken: set[str]) -> dict:
    """Add a chapter under the first free number; `taken` are ids that rulings name."""
    used = taken | {c["id"] for c in doc["chapters"]}
    number = doc["next_chapter"]
    while f"ch{number:02d}" in used:
        number += 1
    doc["next_chapter"] = number + 1
    chapter = {"id": f"ch{number:02d}", "name": f"Chapter {number}", "name_by": "engine",
               "locked": False, "profile": None, "tracks": tracks}
    doc["chapters"].append(chapter)
    return chapter


def _join_nearest(data: _Tracks, chapters: list[dict], new: list[str]) -> None:
    filled = [c for c in chapters if c["tracks"]]
    groups = [data.rows(c["tracks"]) for c in filled]
    for video_id in new:  # means are those of the members before anything joins
        filled[_nearest(data.row[video_id], data.X, data.F, groups)]["tracks"].append(video_id)


def _group_new(doc: dict, ids: list[str], position: dict[str, int], count: int | None,
               taken: set[str]) -> None:
    data = _Tracks(ids)
    found = [[data.ids[i] for i in g] for g in group(data.X, data.F, data.mode, count)]
    for tracks in sorted(found, key=lambda g: min(position[i] for i in g)):
        _new_chapter(doc, tracks, taken)


def _membership(doc: dict, ruled: dict, resolved: rulings.Resolved, split: dict,
                position: dict[str, int], regroup: bool, count: int | None) -> None:
    """Bring the chapters' tracks up to date, before rulings are applied."""
    sequenced = set(split["sequenced"])
    for chapter in doc["chapters"]:
        chapter["tracks"] = [i for i in chapter["tracks"] if i in sequenced]
    named = {r["chapter"] for r in ruled["rulings"] if r["type"] == "chapter"}
    if regroup:
        # chapters that stay keep their ids; the new ones are numbered from ch01 around them
        doc["next_chapter"] = 1
        doc["chapters"] = [c for c in doc["chapters"]
                           if c["locked"] or c["id"] in named or c.get("profile_by") == "owner"]
    have = {i for c in doc["chapters"] for i in c["tracks"]}
    new = sorted((i for i in sequenced - have if i not in resolved.placed), key=position.get)
    if not new:
        return
    kept = any(c["tracks"] for c in doc["chapters"])
    if kept and (not regroup or len(new) < SMALLEST):
        _join_nearest(_Tracks(list(sequenced)), doc["chapters"], new)
    else:
        _group_new(doc, new, position, count, named)
        doc["chapters"].sort(key=lambda c: c["id"])


def _apply_rulings(doc: dict, ruled: dict, resolved: rulings.Resolved, split: dict) -> None:
    member = {i: "parked" for i in split["parked"]}
    for chapter in doc["chapters"]:
        member.update({i: chapter["id"] for i in chapter["tracks"] if i in split["sequenced"]})
    placed = rulings.sections(ruled, resolved, [c["id"] for c in doc["chapters"]], member)
    for chapter in doc["chapters"]:
        chapter["tracks"] = [i for i, where in placed.items() if where == chapter["id"]]


def _find(doc: dict, chapter_id: str) -> dict:
    for chapter in doc["chapters"]:
        if chapter["id"] == chapter_id:
            return chapter
    raise SystemExit(f"segue: there is no chapter {chapter_id}; run `segue chapters` to list them")


def _pair(value: str, flag: str) -> tuple[str, str]:
    head, colon, tail = value.partition(":")
    if not colon or not head or not tail.strip():
        raise SystemExit(f"segue: write {flag} as ch03:VALUE, not {value}")
    return head, tail.strip()


def _merge(doc: dict, ruled: dict, value: str) -> bool:
    """Merge chapters into the first one listed; True if a ruling was rewritten."""
    ids = list(dict.fromkeys(part.strip() for part in value.split(",") if part.strip()))
    if len(ids) < 2:
        raise SystemExit(f"segue: write --merge as ch03,ch05 with two different chapters, not {value}")
    first, *rest = [_find(doc, i) for i in ids]
    for other in rest:
        first["tracks"] += other["tracks"]
        doc["chapters"].remove(other)
    first["locked"] = True
    chosen = next((c for c in (first, *rest) if c.get("profile_by") == "owner"), None)
    if chosen:
        first.update(profile=chosen["profile"], profile_by="owner")
    changed = False
    for r in ruled["rulings"]:
        if r["type"] == "chapter" and r["chapter"] in ids[1:]:
            r["chapter"] = first["id"]
            changed = True
    return changed


def _move(doc: dict, ruled: dict, value: str, said: str, parked: set[str],
          titles: dict[str, str]) -> bool:
    """Record the owner's move; True if any track actually changes place."""
    target, listed = _pair(value, "--move")
    if target == "parked":
        there, where = parked, "parked"
    else:
        chapter = _find(doc, target)
        there, where = set(chapter["tracks"]), f"in {target} ({chapter['name']})"
    ids = list(dict.fromkeys(part.strip() for part in listed.split(",") if part.strip()))
    for video_id in [i for i in ids if i in there]:
        name = titles.get(video_id, video_id)
        print(f"{name} is already {where}; nothing changes.".encode("ascii", "replace").decode())
    ids = [i for i in ids if i not in there]
    for video_id in ids:
        for r in list(ruled["rulings"]):
            if r["type"] == "chapter" and video_id in r["tracks"]:
                r["tracks"] = [t for t in r["tracks"] if t != video_id]
                if not r["tracks"]:
                    ruled["rulings"].remove(r)
        rulings.add(ruled, "chapter", [video_id], said, chapter=target)
    return bool(ids)


def _migrate(doc: dict) -> None:
    """Mark the choices an older chapters.json holds, and follow renamed profiles."""
    def renamed(name: str | None) -> str | None:
        new = profile.RENAMED.get(name)
        return new if new and not (profile.profiles_dir() / f"{name}.md").is_file() else None

    old = doc.get("default_profile")
    if renamed(old):
        # the old playlist-wide setting was a guess by name; tags decide now
        doc["default_profile"] = "default"
        doc.pop("default_profile_by", None)
        print(f"Profile {old} is now {renamed(old)} and is picked by tags; to use it everywhere, "
              f"run with --profile {renamed(old)}.")
    elif old and old != "default":
        doc.setdefault("default_profile_by", "owner")
    for chapter in doc["chapters"]:
        if chapter.get("profile") and "profile_by" not in chapter:
            chapter["profile_by"] = "owner"
        chapter["profile"] = renamed(chapter.get("profile")) or chapter.get("profile")
    if doc.get("parked_profile"):
        doc.setdefault("parked_profile_by", "owner")
        doc["parked_profile"] = renamed(doc["parked_profile"]) or doc["parked_profile"]


def _set_profile(doc: dict, value: str) -> None:
    """Record the owner's `--profile` choice; "auto" lifts it."""
    target, colon, name = value.rpartition(":")
    chapter = _find(doc, target) if colon and target != "parked" else None
    auto = name == "auto"
    if not auto:
        profile.load(name)
    if not colon:
        doc["default_profile"] = "default" if auto else name
        doc["default_profile_by"] = "auto" if auto else "owner"
    elif chapter is None:
        doc["parked_profile"] = None if auto else name
        doc["parked_profile_by"] = "auto" if auto else "owner"
    else:
        chapter["profile"] = None if auto else name
        chapter["profile_by"] = "auto" if auto else "owner"


def _choose(doc: dict, current: str | None, by: str | None, records: list[dict],
            tagged: bool) -> tuple[str, str, str]:
    """(profile, who chose it, reason): the owner's choice, else the best fit by tags."""
    if by == "owner" and current:
        return current, "owner", "set by hand"
    if doc.get("default_profile_by") == "owner":
        return doc["default_profile"], "playlist", "set for the whole playlist"
    if not tagged:
        return "default", "auto", "tracks have no tags yet"
    name, reason = profile.pick(records)
    return name, "auto", reason


def _own_tags(records: list[dict]) -> dict[str, int]:
    return {tag: n for tag, n in tags.counts(records, uploader_tags=False)
            if not tag.startswith(PITCH_TAGS)}


def distinctive(members: list[dict], everyone: list[dict]) -> list[str]:
    """The tags most over-represented among `members` compared with the whole playlist."""
    inside, overall = _own_tags(members), _own_tags(everyone)
    excess = {tag: n / len(members) - overall.get(tag, 0) / len(everyone)
              for tag, n in inside.items() if n >= 2}
    ranked = sorted((tag for tag in excess if excess[tag] > 1e-9),
                    key=lambda tag: (-round(excess[tag], 9), tag))
    return ranked[:TOP_TAGS]


def _summary(chapter: dict, data: _Tracks, limits: profile.Profile,
             position: dict[str, int]) -> dict:
    import numpy as np

    rows = data.rows(chapter["tracks"])
    wholes = [data.measurements[i].get("whole") or {} for i in rows]

    def middle(key: str) -> float | None:
        values = [w[key] for w in wholes if w.get(key) is not None and math.isfinite(w[key])]
        return round(float(median(values)), 4) if values else None

    typical: list[str] = []
    if rows:
        with_row = [i for i in rows if _has_row(data.X, i)]
        space, pool = data.F, rows
        if len(with_row) >= min(3, len(rows)):
            space, pool = data.X, with_row
        distance = np.linalg.norm(space[pool] - space[pool].mean(axis=0), axis=1)
        ranked = sorted(zip(distance.round(9).tolist(), pool),
                        key=lambda pair: (pair[0], position[data.ids[pair[1]]]))
        typical = [data.ids[i] for _, i in ranked[:3]]
    return {
        "tracks": len(rows),
        "loudness_db": middle("loudness_db"),
        "brightness_hz": middle("brightness_hz"),
        "clear_key": sum(_value(w, "key_margin", -1.0) >= limits.key_margin_min for w in wholes),
        "clear_beat": sum(_value(w, "pulse", -1.0) >= limits.pulse_min for w in wholes),
        "typical": typical,
    }


def _line(chapter: dict, titles: dict[str, str]) -> str:
    s = chapter["summary"]
    loud = "?" if s["loudness_db"] is None else f"{s['loudness_db']:.1f}"
    bright = "?" if s["brightness_hz"] is None else f"{s['brightness_hz']:.0f}"
    typical = "; ".join(titles[i] for i in s["typical"])
    text = (f"{chapter['id']}  {chapter['name']}  {s['tracks']} tracks  {loud} dB, {bright} Hz, "
            f"clear key {s['clear_key']}, clear beat {s['clear_beat']}  typical: {typical}")
    if chapter.get("distinctive_tags"):
        text += f"  stands out for: {', '.join(chapter['distinctive_tags'])}"
    text += f"  profile: {chapter['profile']} ({chapter['profile_reason']})"
    return text.encode("ascii", "replace").decode()


def run(args: argparse.Namespace) -> int:
    playlist_id = store.resolve_playlist(args.playlist)[0]
    playlist = store.load_playlist(playlist_id)
    path = store.playlist_dir(playlist_id) / "chapters.json"
    exists = path.exists()
    if args.count is not None and exists and not args.regroup:
        raise SystemExit("segue: --count only works with --regroup once chapters exist")
    if args.owner and not args.rename:
        raise SystemExit("segue: --owner only goes with --rename")

    doc = store.read_json(path) if exists else {
        "playlist_id": playlist_id, "features": "measurements", "default_profile": "default",
        "parked_profile": None, "next_chapter": 1, "chapters": [],
    }
    _migrate(doc)
    ruled = rulings.load(playlist_id)
    titles: dict[str, str] = {}
    position: dict[str, int] = {}
    titles = store.track_names(sorted(playlist["tracks"], key=lambda t: t["position"]))
    for track in sorted(playlist["tracks"], key=lambda t: t["position"]):
        position.setdefault(track["video_id"], track["position"])
    unmeasured = {i for i in titles if store.load_measurement(i) is None}
    park_minutes = config.load()["order"]["park_over_minutes"]

    def place() -> tuple[rulings.Resolved, dict]:
        resolved = rulings.resolve(ruled, set(titles), unmeasured)
        return resolved, proposal.split(playlist, resolved.excluded, resolved.placed, park_minutes)

    # regroup (or the default update), then rulings
    resolved, split = place()
    _membership(doc, ruled, resolved, split, position, args.regroup, args.count)
    _apply_rulings(doc, ruled, resolved, split)

    rewritten = False
    for value in args.merge or []:
        rewritten = _merge(doc, ruled, value) or rewritten
    moved = False
    for value in args.move or []:
        if _move(doc, ruled, value, args.said, set(split["parked"]), titles):
            moved = True
            resolved, split = place()
            _apply_rulings(doc, ruled, resolved, split)
    if args.merge:
        resolved, split = place()
        _apply_rulings(doc, ruled, resolved, split)

    for value in args.rename or []:
        chapter_id, name = _pair(value, "--rename")
        chapter = _find(doc, chapter_id)
        if args.owner:
            chapter.update(name=name, name_by="owner", locked=True)
        elif chapter["name_by"] == "owner":
            raise SystemExit(f"segue: the owner named {chapter_id}; use --owner only if they ask")
        else:
            chapter.update(name=name, name_by="agent")
    for locked, values in ((True, args.lock), (False, args.unlock)):
        for chapter_id in values or []:
            _find(doc, chapter_id)["locked"] = locked
    for value in args.profile or []:
        _set_profile(doc, value)

    doc["chapters"] = [c for c in doc["chapters"] if c["tracks"] or c["locked"]]
    members = {i for c in doc["chapters"] for i in c["tracks"]}
    everyone = sorted(members | set(split["sequenced"]) | set(split["parked"]))
    data = _Tracks(everyone)
    doc["features"] = _Tracks(split["sequenced"]).mode
    tagged = any(m.get("tags") for m in data.measurements)
    if everyone and not tagged:
        print("No track has tags yet; run `segue tag` first so profiles can be picked by sound.")

    def records(ids) -> list[dict]:
        return [data.measurements[i] for i in data.rows(ids)]

    for chapter in doc["chapters"]:
        chapter["tracks"] = sorted(chapter["tracks"], key=position.get)
        own = records(chapter["tracks"])
        name, by, why = _choose(doc, chapter.get("profile"), chapter.get("profile_by"), own, tagged)
        chapter.update(profile=name, profile_by=by, profile_reason=why)
        chapter["summary"] = _summary(chapter, data, profile.load(name), position)
        chapter.pop("top_tags", None)
        chapter["distinctive_tags"] = distinctive(own, data.measurements) if own else []
    parked = [i for i in everyone if i not in members]
    name, by, why = _choose(doc, doc.get("parked_profile"), doc.get("parked_profile_by"),
                            records(parked), tagged)
    profile.load(name)
    doc.update(parked_profile=name, parked_profile_by=by, parked_profile_reason=why)

    if rewritten or moved:
        rulings.save(playlist_id, ruled)
    store.write_json(path, doc)
    for chapter in doc["chapters"]:
        print(_line(chapter, titles))
    if parked:
        print(f"parked  {len(parked)} tracks  profile: {name} ({why})")
    return 0
