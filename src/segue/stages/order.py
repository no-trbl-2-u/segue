"""Order tracks inside chapters by seam cost and park long tracks (design sections 6 and 7)."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache

from segue import config, proposal, rulings, store
from segue import profile as profiles
from segue import seam as seams

PENALTY = 1000.0
WEAK = 0.40
EPS = 1e-9
MAX_PASSES = 50
_CHUNK = 512  # candidate moves costed at once


def add_arguments(parser) -> None:
    parser.add_argument("--rule", action="append", default=[], metavar="TYPE:ID,ID",
                        help="add a ruling; for chapter use chapter:ch03:ID,ID (repeatable)")
    parser.add_argument("--said", default="", help="the owner's words for the rules being added")
    parser.add_argument("--unrule", action="append", default=[], metavar="rN",
                        help="lift a ruling (repeatable)")
    parser.add_argument("--rules", action="store_true", help="print the rulings and exit")
    parser.add_argument("--draft", action="store_true",
                        help="allow unapproved profiles; the result cannot be applied")


# ---------------------------------------------------------------- path solver

@lru_cache(maxsize=16)
def _moves(n: int):
    """Every 2-opt and or-opt move on n units, one permutation of positions per row."""
    import numpy as np

    base = np.arange(n, dtype=np.int16)
    rows = []
    for i in range(n - 1):
        for j in range(i + 1, n):
            row = base.copy()
            row[i:j + 1] = row[i:j + 1][::-1]
            rows.append(row)
    for length in (1, 2, 3):
        for i in range(n - length + 1):
            run = base[i:i + length]
            rest = np.concatenate((base[:i], base[i + length:]))
            for q in range(len(rest) + 1):
                if q != i:
                    rows.append(np.concatenate((rest[:q], run, rest[q:])))
    return np.array(rows, dtype=np.int16).reshape(len(rows), n)


def solve(units: list[list[int]], cost, head, tail) -> list[list[int]]:
    """Order `units` (never reversed inside) to make head + seams + tail cheap."""
    import numpy as np

    n = len(units)
    if n < 2:
        return list(units)
    firsts = [u[0] for u in units]
    lasts = [u[-1] for u in units]
    between = np.asarray(cost, dtype=float)[np.ix_(lasts, firsts)]
    h = np.asarray(head, dtype=float)[firsts]
    t = np.asarray(tail, dtype=float)[lasts]

    def path_cost(p) -> float:
        return float(h[p[0]] + between[p[:-1], p[1:]].sum() + t[p[-1]])

    starts: dict[tuple[int, ...], float] = {}
    for start in range(n):
        path = [start]
        free = np.ones(n, dtype=bool)
        free[start] = False
        for _ in range(n - 1):
            left = np.flatnonzero(free)
            path.append(int(left[np.argmin(between[path[-1], left])]))
            free[path[-1]] = False
        starts.setdefault(tuple(path), path_cost(np.array(path)))

    moves = _moves(n)
    best_path, best = None, float("inf")
    for path, _ in sorted(starts.items(), key=lambda item: item[1])[:3]:
        p = np.array(path)
        current = path_cost(p)
        for _ in range(MAX_PASSES):
            changed = False
            at = 0
            while at < len(moves):
                candidates = p[moves[at:at + _CHUNK].astype(np.intp)]
                totals = (h[candidates[:, 0]] + between[candidates[:, :-1], candidates[:, 1:]].sum(axis=1)
                          + t[candidates[:, -1]])
                better = np.flatnonzero(totals < current - EPS)
                if better.size:  # take the first, then carry on from the next move
                    first = int(better[0])
                    p, current, changed = candidates[first].copy(), float(totals[first]), True
                    at += first + 1
                else:
                    at += len(candidates)
            if not changed:
                break
        if current < best - EPS:
            best_path, best = p, current
    return [units[int(i)] for i in best_path]


# ---------------------------------------------------------------- chapter means

def _chapter_means(measurements: list[dict], groups: list[list[int]]):
    """One mean row per group, in fingerprint space if every group has one there."""
    from segue.stages import chapters

    _, x, f = chapters.features(measurements)
    return chapters.means(x, f, groups)[1]


def _chapter_sequence(ids: list[str], members: list[list[str]], measurements: dict) -> list[int]:
    """Indices into `ids` in playing order; `ids` are non-empty chapters."""
    import numpy as np

    if len(ids) < 2:
        return list(range(len(ids)))
    tracks = sorted(t for group in members for t in group)
    row = {t: i for i, t in enumerate(tracks)}
    means = np.asarray(_chapter_means([measurements[t] for t in tracks],
                                      [[row[t] for t in group] for group in members]))
    distance = np.linalg.norm(means[:, None, :] - means[None, :, :], axis=2)
    zero = np.zeros(len(ids))
    sequence = [u[0] for u in solve([[i] for i in range(len(ids))], distance, zero, zero)]
    if ids[sequence[-1]] < ids[sequence[0]]:
        sequence.reverse()
    return sequence


# ---------------------------------------------------------------- rulings

def _cite(data: dict, ruling_id: str) -> str:
    said = next((r.get("said", "") for r in data["rulings"] if r["id"] == ruling_id), "")
    return f'{ruling_id} ("{said}")'


def _applied(data: dict, excluded: set[str], playlist_ids: set[str]) -> list[str]:
    """Ids of the rulings that still had something to do."""
    applied = []
    for r in data["rulings"]:
        present = [t for t in r["tracks"] if t not in excluded]
        if r["type"] == "exclude":
            useful = bool(set(r["tracks"]) & playlist_ids)
        elif r["type"] == "before":
            useful = any(a in present and b in present for a, b in zip(r["tracks"], r["tracks"][1:]))
        else:
            useful = len(present) >= rulings.TYPES[r["type"]]
        if useful:
            applied.append(r["id"])
    return applied


# ---------------------------------------------------------------- build

def build(playlist_id: str, rulings_data: dict, draft: bool) -> dict:
    """The proposal, not yet written and without `inputs` (run adds them after saving rulings)."""
    import numpy as np

    playlist = store.load_playlist(playlist_id)
    chapters_path = store.playlist_dir(playlist_id) / "chapters.json"
    if not chapters_path.exists():
        raise SystemExit("segue: there are no chapters yet; run `segue chapters` first.")
    chapters = store.read_json(chapters_path)
    park_minutes = config.load()["order"]["park_over_minutes"]

    tracks = sorted(playlist["tracks"], key=lambda t: t["position"])
    playlist_ids = {t["video_id"] for t in tracks}
    measured = {}
    for video_id in sorted(playlist_ids):
        measurement = store.load_measurement(video_id)
        if measurement is not None:
            measured[video_id] = measurement

    # Step 1: rulings, then sections.
    resolved = rulings.resolve(rulings_data, playlist_ids, playlist_ids - set(measured))
    by_length = proposal.split(playlist, resolved.excluded, {}, park_minutes)
    member = {t: c["id"] for c in chapters["chapters"] for t in c["tracks"]}
    member = {t: member[t] for t in by_length["sequenced"] if t in member}
    member.update({t: "parked" for t in by_length["parked"]})
    chapter_order = [c["id"] for c in chapters["chapters"]]
    placement = rulings.sections(rulings_data, resolved, chapter_order, member)
    split = proposal.split(playlist, resolved.excluded, placement, park_minutes)
    in_play = split["sequenced"] + split["parked"]
    if any(t not in placement or (placement[t] != "parked" and placement[t] not in chapter_order)
           for t in in_play):
        raise SystemExit("segue: some tracks have no chapter; run `segue chapters`.")

    ids = sorted(in_play)
    index = {t: i for i, t in enumerate(ids)}
    names: dict[str, str] = {}  # section id -> profile name
    info = {c["id"]: c for c in chapters["chapters"]}
    used = {placement[t] for t in in_play}
    for chapter in chapters["chapters"]:
        names[chapter["id"]] = chapter.get("profile") or chapters.get("default_profile") or "default"
    names["parked"] = chapters.get("parked_profile") or chapters.get("default_profile") or "default"
    loaded = {n: profiles.load(n) for n in sorted({names[s] for s in used})}
    unapproved = [n for n, p in loaded.items() if not p.approved]
    if unapproved and not draft:
        raise SystemExit(f"segue: profile {', '.join(unapproved)} is not approved; get the owner's "
                         "approval or add --draft.")

    measurements = [measured[t] for t in ids]
    fp_full = seams.fingerprint_full(measurements)
    raw = {n: seams.matrix(measurements, p, fp_full) for n, p in loaded.items()}
    search = {}
    for name, costs in raw.items():
        search[name] = costs.copy()
        for a, b in resolved.apart:
            if a in index and b in index:
                search[name][index[a], index[b]] += PENALTY
                search[name][index[b], index[a]] += PENALTY

    # Units: together sets (solved as small paths), chains, single tracks.
    units: dict[str, list[list[int]]] = {}
    zero = np.zeros(len(ids))
    bundled: set[str] = set()
    for group in resolved.sets:
        section = placement[group[0][0]]
        inner = solve(sorted([index[t] for t in chain] for chain in group),
                      search[names[section]], zero, zero)
        units.setdefault(section, []).append([i for unit in inner for i in unit])
        bundled.update(t for chain in group for t in chain)
    for chain in resolved.chains:
        units.setdefault(placement[chain[0]], []).append([index[t] for t in chain])
        bundled.update(chain)
    for t in ids:
        if t not in bundled:
            units.setdefault(placement[t], []).append([index[t]])
    for section in units:
        units[section].sort(key=min)

    # Step 2: chapter sequence, parked last.
    chapter_ids = [c for c in chapter_order if c in units]
    members = [[ids[i] for unit in units[c] for i in unit] for c in chapter_ids]
    sections = [chapter_ids[i] for i in _chapter_sequence(chapter_ids, members, measured)]
    if "parked" in units:
        sections.append("parked")
    cost = [search[names[s]] for s in sections]

    def flat(k: int) -> list[int]:
        return [i for unit in units[sections[k]] for i in unit]

    def total() -> float:
        path = [(k, i) for k in range(len(sections)) for i in flat(k)]
        return float(sum(cost[k][a, b] for (_, a), (k, b) in zip(path, path[1:])))

    # Step 3: forward pass.
    for k in range(len(sections)):
        head = cost[k][flat(k - 1)[-1]] if k else zero
        if k + 1 < len(sections):
            following = [i for unit in units[sections[k + 1]] for i in unit]
            tail = cost[k + 1][:, following].min(axis=1)
        else:
            tail = zero
        units[sections[k]] = solve(units[sections[k]], cost[k], head, tail)

    # Step 4: two sweeps with the real neighbours fixed.
    for _ in range(2):
        for k in range(len(sections)):
            head = cost[k][flat(k - 1)[-1]] if k else zero
            tail = cost[k + 1][:, flat(k + 1)[0]] if k + 1 < len(sections) else zero
            kept, before = units[sections[k]], total()
            units[sections[k]] = solve(kept, cost[k], head, tail)
            if not total() < before - EPS:
                units[sections[k]] = kept

    # Step 5: check the rulings, then describe the result.
    path = [ids[i] for k in range(len(sections)) for i in flat(k)]
    for a, b in zip(path, path[1:]):
        ruling_id = resolved.apart.get(tuple(sorted((a, b))))
        if ruling_id:
            raise SystemExit(f"segue: could not satisfy {_cite(rulings_data, ruling_id)}; lift or "
                             "change one of the rulings.")

    section_of = {t: placement[t] for t in path}

    def scored(a: str, b: str) -> dict:
        name = names[section_of[b]]
        result = seams.seam(measured[a], measured[b], loaded[name], fp_full)
        return {"from": a, "to": b, "profile": name, **result}

    chosen = []
    for a, b in zip(path, path[1:]):
        record = scored(a, b)
        if section_of[a] == section_of[b]:
            kind = "inside"
        else:
            kind = "parked_join" if section_of[b] == "parked" else "chapter_join"
        chosen.append({"from": a, "to": b, "kind": kind, "profile": record["profile"],
                       "cost": record["cost"], "unjudged": record["unjudged"],
                       "terms": record["terms"]})

    def mean(values: list[float]) -> float | None:
        return sum(values) / len(values) if values else None

    def mean_cost(section: str) -> float | None:
        return mean([s["cost"] for s in chosen
                     if s["kind"] == "inside" and section_of[s["from"]] == section])

    original = [t["video_id"] for t in tracks]
    original = list(dict.fromkeys(t for t in original if t in section_of))
    order = path + [u["video_id"] for u in split["unmeasured"]]
    return {
        "schema": 1,
        "playlist_id": playlist_id,
        "code": "" if unapproved else proposal.code_for(playlist_id, order, split["excluded"]),
        "order": order,
        "draft": bool(unapproved),
        "title": playlist.get("title", ""),
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "chapters": [{"id": s, "name": info[s]["name"], "profile": names[s],
                      "distinctive_tags": info[s].get("distinctive_tags", []),
                      "tracks": [ids[i] for i in flat(k)], "mean_cost": mean_cost(s)}
                     for k, s in enumerate(sections) if s != "parked"],
        "parked": {"profile": names["parked"], "tracks": [t for t in path if section_of[t] == "parked"],
                   "mean_cost": mean_cost("parked")},
        "unmeasured": split["unmeasured"],
        "excluded": split["excluded"],
        "duplicates": split["duplicates"],
        "seams": chosen,
        "stats": {"mean_cost": mean([s["cost"] for s in chosen]),
                  "original_mean_cost": mean([scored(a, b)["cost"]
                                              for a, b in zip(original, original[1:])]),
                  "weak_seams": sum(round(s["cost"], 4) >= WEAK for s in chosen)},
        "scales": {"fingerprint_full": fp_full},
        "rulings_applied": _applied(rulings_data, resolved.excluded, playlist_ids),
    }


# ---------------------------------------------------------------- command

def _rounded(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    return value


def _ascii(text: str) -> str:
    return text.encode("ascii", "replace").decode()


def _print_rulings(data: dict, names: dict[str, str]) -> None:
    if not data["rulings"]:
        print("No rulings.")
    for r in data["rulings"]:
        chapter = f" {r['chapter']}" if r.get("chapter") else ""
        print(_ascii(f"{r['id']} {r['type']}{chapter} {','.join(r['tracks'])}  \"{r.get('said', '')}\""))
        for video_id in r["tracks"]:
            print(_ascii(f"    {video_id}  {names.get(video_id) or store.track_name(video_id)}"))


def _add_rule(data: dict, text: str, said: str) -> None:
    kind, _, rest = text.partition(":")
    chapter = None
    if kind == "chapter":
        chapter, _, rest = rest.partition(":")
    ids = [t.strip() for t in rest.split(",") if t.strip()]
    rulings.add(data, kind, ids, said, chapter or None)


def run(args) -> int:
    playlist_id = store.resolve_playlist(args.playlist)[0]
    playlist = store.load_playlist(playlist_id)
    data = rulings.load(playlist_id)
    if args.rules:
        _print_rulings(data, store.track_names(playlist["tracks"]))
        return 0
    for ruling_id in args.unrule:
        rulings.remove(data, ruling_id)
    for text in args.rule:
        _add_rule(data, text, args.said)

    result = _rounded(build(playlist_id, data, args.draft))
    if args.rule or args.unrule:
        rulings.save(playlist_id, data)
    names = [c["profile"] for c in result["chapters"]]
    if result["parked"]["tracks"]:
        names.append(result["parked"]["profile"])
    result["inputs"] = proposal.inputs(playlist_id, names)
    store.write_json(store.playlist_dir(playlist_id) / "proposal.json", result)

    stats = result["stats"]
    if stats["mean_cost"] is None:
        print("Fewer than two tracks to join; there are no seams.")
    else:
        print(f"Average seam cost {stats['mean_cost']:.2f}, was {stats['original_mean_cost']:.2f} "
              "in the original order (0 is seamless, 1 is the roughest possible).")
    print(f"Weak seams ({WEAK:.2f} or more): {stats['weak_seams']}.")
    if result["draft"]:
        print("Draft: a profile is not approved, so this cannot be applied.")
    else:
        print(f"Proposal code: {result['code']}")
    return 0
