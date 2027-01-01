"""Write the proposal as a report a non-musician can review (design section 8)."""

from __future__ import annotations

from collections import Counter

from segue import profile as profiles
from segue import proposal as proposals
from segue import rulings, store
from segue.seam import NAMES, camelot


def add_arguments(parser) -> None:
    parser.add_argument("--weakest", type=int, default=10, help="how many weak seams to explain")


def reason(seam: dict, a: str = "A", b: str = "B") -> str:
    """Why a seam costs what it does; `a` and `b` name the first and second track."""
    if seam.get("unjudged"):
        return "Nothing could be compared here."
    counted = [(name, seam["terms"][name]) for name in NAMES
               if "d" in seam["terms"].get(name, {})]
    if not counted:
        return "Nothing could be compared here."
    counted.sort(key=lambda item: -item[1].get("share", 0))
    chosen = [item for item in counted if item[1]["d"] >= 0.25][:2] or counted[:1]
    return "; ".join(_phrase(name, term, a, b) for name, term in chosen)


def _phrase(name: str, term: dict, a: str, b: str) -> str:
    much = "somewhat" if term["d"] < 0.5 else "much"
    before, after = term.get("a"), term.get("b")
    if name == "loudness":
        first, second = ("quiet", "louder") if after > before else ("loud", "quieter")
        return f"{a} ends {first} and {b} starts {much} {second} ({abs(after - before):.0f} dB)"
    if name == "brightness":
        first, second = ("dark", "brighter") if after > before else ("bright", "darker")
        return f"{a} ends {first} and {b} opens {much} {second}"
    if name == "edges":
        if before > after:
            return f"{a} fades away slowly but {b} starts abruptly"
        return f"{a} stops abruptly but {b} takes a while to build"
    if name == "key":
        keys = f"({before.rsplit(' (', 1)[0]} into {after.rsplit(' (', 1)[0]})"
        clash = "are only loosely related" if term["d"] < 0.5 else "clash"
        return f"their keys {clash} {keys}"
    if name == "root":
        if not term["semitones"]:
            return f"they sit on the same root note ({before})"
        gap = {1: "a semitone", 2: "a whole tone"}.get(term["semitones"],
                                                       f"{term['semitones']} semitones")
        return f"both are held tones {gap} apart ({before} into {after})"
    if name == "tuning":
        return (f"{b} is tuned about {term['cents']:.0f} cents (hundredths of a semitone) away "
                f"from {a}")
    if name == "tempo":
        return f"the speed changes ({before:.0f} to {after:.0f} beats per minute)"
    return "they have a different overall texture and mood"


def _cell(text) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _length(seconds) -> str:
    if not seconds:
        return "?"
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes}:{rest:02d}"


def _label(record: dict | None) -> str:
    if record is None:
        return ""
    if record["unjudged"]:
        return "not judged"
    cost = record["cost"]
    return "smooth" if cost < 0.20 else "fine" if cost < 0.40 else "rough"


def _table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
    return lines + [""]


def _summary(proposal: dict) -> list[str]:
    stats = proposal["stats"]
    parked = len(proposal["parked"]["tracks"])
    in_chapters = sum(len(c["tracks"]) for c in proposal["chapters"])
    lines = [
        f"- Title: {_cell(proposal.get('title', ''))}",
        f"- Tracks in chapters: {in_chapters}; parked: {parked}; unmeasured: "
        f"{len(proposal['unmeasured'])}; excluded: {len(proposal['excluded'])}",
    ]
    if stats["mean_cost"] is not None:
        lines.append(f"- Average seam cost: {stats['mean_cost']:.2f}, was "
                     f"{stats['original_mean_cost']:.2f} (0 is seamless, 1 is the roughest possible)")
    lines.append(f"- Weak seams: {stats['weak_seams']}")
    return lines


def render(proposal: dict, playlist: dict, measurements: dict, rulings_data: dict,
           weakest: int) -> str:
    tracks = {t["video_id"]: t for t in playlist["tracks"]}

    def title(video_id: str) -> str:
        return store.track_name(video_id, tracks.get(video_id, {}).get("title"))

    def seconds(video_id: str) -> float:
        return (measurements.get(video_id, {}).get("duration_s")
                or tracks.get(video_id, {}).get("duration_s") or 0)

    position = {video_id: n for n, video_id in enumerate(proposal["order"], 1)}
    after = {s["from"]: s for s in proposal["seams"]}
    sections = [(c["name"], c["profile"], c["tracks"]) for c in proposal["chapters"]]
    standout = [", ".join(c.get("distinctive_tags") or []) for c in proposal["chapters"]]
    parked = proposal["parked"]
    in_use = [p for _, p, _ in sections] + ([parked["profile"]] if parked["tracks"] else [])
    loaded = {name: profiles.load(name) for name in sorted(set(in_use))}

    lines = [f"# {_cell(proposal.get('title') or proposal['playlist_id'])}: proposed order", ""]
    if proposal["draft"]:
        unapproved = [n for n, p in loaded.items() if not p.approved]
        lines += [f"**Draft. It cannot be applied until these profiles are approved: "
                  f"{', '.join(unapproved)}.**", ""]
    lines += ["## Summary", ""] + _summary(proposal) + [""]

    lines += ["## Chapters", ""]
    lines += _table(
        ["#", "Name", "Tracks", "Minutes", "First track", "Last track", "Profile", "Stands out for"],
        [[n, name, len(ids), round(sum(seconds(i) for i in ids) / 60),
          title(ids[0]), title(ids[-1]), prof, standout[n - 1]]
         for n, (name, prof, ids) in enumerate(sections, 1)])

    def rows(ids: list[str]) -> list[list]:
        return [[position[i], title(i), tracks.get(i, {}).get("channel", ""), _length(seconds(i)),
                 _label(after.get(i))] for i in ids]

    header = ["Position", "Title", "Channel", "Length", "Into the next track"]
    lines += ["## The order", ""]
    for name, _, ids in sections:
        lines += [f"### {_cell(name)}", ""] + _table(header, rows(ids))
    if parked["tracks"]:
        lines += ["### Parked (long tracks, kept at the end)", ""] + _table(header, rows(parked["tracks"]))
    if proposal["unmeasured"]:
        lines += ["### Unmeasured (kept in their original order)", ""]
        lines += _table(header, rows([u["video_id"] for u in proposal["unmeasured"]]))

    lines += ["## Weakest seams", ""]
    worst = sorted(proposal["seams"], key=lambda s: -s["cost"])[:max(weakest, 0)]
    lines += _table(
        ["Positions", "From", "To", "Cost", "Why"],
        [[f"{position[s['from']]} to {position[s['to']]}", title(s["from"]), title(s["to"]),
          f"{s['cost']:.2f}", reason(s, title(s["from"]), title(s["to"]))] for s in worst],
    ) if worst else ["There are no seams.", ""]

    lines += ["## What could not be measured", ""]
    no_key = no_beat = 0
    unprinted = []
    for profile_name, ids in [(p, i) for _, p, i in sections] + [(parked["profile"], parked["tracks"])]:
        for video_id in ids:
            limits = loaded[profile_name]
            whole = measurements.get(video_id, {}).get("whole") or {}
            if ((whole.get("key_margin") or 0) < limits.key_margin_min
                    or camelot(whole.get("key")) is None):
                no_key += 1
            if (whole.get("pulse") or 0) < limits.pulse_min or not (whole.get("tempo_bpm") or 0) > 0:
                no_beat += 1
            if measurements.get(video_id, {}).get("fingerprint") is None:
                unprinted.append(video_id)
    lines += [f"{no_key} tracks have no dependable key and {no_beat} have no dependable beat; those "
              "comparisons were skipped and the rest counted for more.", ""]
    by_root = sum("d" in s["terms"].get("root", {}) for s in proposal["seams"])
    if by_root:
        lines += [f"At {by_root} seams the root notes (the note each passage rests on) were "
                  "compared in place of keys.", ""]
    if unprinted:
        lines += ["Tracks without a fingerprint (a numeric summary of overall sound):", ""]
        lines += [f"- {_cell(title(i))}" for i in unprinted] + [""]
    if proposal["unmeasured"]:
        lines += ["Unmeasured tracks:", ""]
        lines += [f"- {_cell(title(u['video_id']))}: {_cell(u['reason'])}"
                  for u in proposal["unmeasured"]] + [""]
    failures = [f for f in playlist.get("failed", []) if f["video_id"] not in tracks]
    if failures:
        lines += ["Failed and not in the playlist:", ""]
        lines += [f"- {_cell(title(f['video_id']))}: {_cell(f['reason'])}" for f in failures] + [""]

    lines += ["## Your rulings", ""]
    if not rulings_data["rulings"]:
        lines += ["No rulings yet.", ""]
    else:
        for r in rulings_data["rulings"]:
            kind = f"{r['type']} {r['chapter']}" if r.get("chapter") else r["type"]
            lines.append(f"- {r['id']} ({kind}): \"{_cell(r.get('said', ''))}\" - "
                         f"{'; '.join(_cell(title(t)) for t in r['tracks'])}")
        lines.append("")
    copies = Counter(t["video_id"] for t in playlist["tracks"])
    changes = [f"- {_cell(title(i))}: {f'all {copies[i]} copies ' if copies[i] > 1 else ''}"
               "will be removed from the playlist"
               for i in proposal["excluded"]]
    added = {t["video_id"] for t in playlist["tracks"] if t.get("added") is True}
    changes += [f"- {_cell(title(i))}: will be added to the playlist"
                for i in proposal["order"] if i in added]
    changes += [f"- {_cell(title(i))}: extra copy, left at the end" for i in proposal["duplicates"]]
    if changes:
        lines += changes + [""]

    lines += ["## Proposal code", ""]
    if proposal["draft"]:
        lines += ["No code: a draft cannot be applied."]
    else:
        lines += [f"`{proposal['code']}`", "",
                  "Approving this report approves exactly this order, these additions and these removals."]
    return "\n".join(lines) + "\n"


def run(args) -> int:
    playlist_id = store.resolve_playlist(args.playlist)[0]
    proposal = proposals.load(playlist_id)
    changed = proposals.is_stale(proposal)
    if changed:
        raise SystemExit(f"segue: {', '.join(changed)} changed since this proposal; run `segue order` again.")
    playlist = store.load_playlist(playlist_id)
    measurements = {}
    for track in playlist["tracks"]:
        measurement = store.load_measurement(track["video_id"])
        if measurement is not None:
            measurements[track["video_id"]] = measurement
    text = render(proposal, playlist, measurements, rulings.load(playlist_id), args.weakest)
    path = store.playlist_dir(playlist_id) / "report.md"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    code = "none (draft)" if proposal["draft"] else proposal["code"]
    for line in [str(path), *_summary(proposal), f"Proposal code: {code}"]:
        print(line.encode("ascii", "replace").decode())
    return 0
