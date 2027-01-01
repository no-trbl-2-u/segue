"""Draw the proposal as one self-contained page: how the playlist moves from start to end.

Writes progression.html into the playlist's data folder. The page holds the
owner's track names, so it stays under the data directory. It asks nothing of
the network, and every chart is inline SVG that reads with scripts off; the one
script only adds a shared hover readout.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from html import escape
from statistics import median

from segue import proposal as proposals
from segue import store
from segue.analysis import MODES, NOTES
from segue.stages import report

# Vibe grid columns; owner tags on OWNER_MIN or more tracks are added after these.
VIBE = ("beatless", "steady-beat", "quiet", "loud", "dark", "bright", "static", "evolving",
        "sparse", "busy", "tonal", "noisy", "bass-heavy", "thin", "detuned", "organ",
        "synth-pad", "fades-in", "fades-out")
OWNER_MIN = 3
ROOT_MIN = 0.5
TUNING_MIN = 0.3
SHOWN_TAGS = 6
KEY_TAGS = ("clear-key", "no-clear-key")  # the key column already says this
MODE_ORDER = ("lydian", "ionian", "mixolydian", "dorian", "aeolian", "phrygian", "locrian")

W, LEFT, RIGHT = 1160, 76, 12  # one shared x scale for every chart
TOP = 20                       # room for the chapter numbers above each plot


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _minutes(seconds: float) -> str:
    total = int(round(seconds / 60))
    return f"{total // 60} h {total % 60:02d} min" if total >= 60 else f"{total} min"


def _tags(record: dict) -> list[str]:
    """The tags the engine or the owner gave, never the uploader's."""
    sources = record.get("tag_sources") or {}
    own = [t for part in ("owner", "sound", "measured") for t in sources.get(part) or []]
    kept = set(record.get("tags") or [])
    return list(dict.fromkeys(t for t in own if t in kept))


def _gather(proposal: dict, playlist: dict, chapters_data: dict):
    """One dict per position, and one per band (chapter, parked, unmeasured)."""
    listed = {t["video_id"]: t for t in playlist["tracks"]}
    saved = {c["id"]: c for c in chapters_data.get("chapters", [])}
    groups = []
    for n, chapter in enumerate(proposal["chapters"], 1):
        why = saved.get(chapter["id"], {}).get("profile_reason", "")
        groups.append((str(n), chapter["name"], chapter["tracks"], chapter, why))
    parked = proposal["parked"]
    if parked["tracks"]:
        groups.append(("Parked", "Parked long tracks", parked["tracks"], parked,
                       chapters_data.get("parked_profile_reason", "")))
    loose = [u["video_id"] for u in proposal["unmeasured"]]
    if loose:
        groups.append(("Unmeasured", "Unmeasured tracks", loose, {}, ""))

    tracks, bands = [], []
    for mark, name, ids, source, why in groups:
        first = len(tracks)
        for video_id in ids:
            record = store.load_track(video_id) or {}
            title = store.track_name(video_id, listed.get(video_id, {}).get("title"))
            tags = _tags(record)
            tracks.append({
                "id": video_id,
                "name": title,
                "record": record,
                "tags": tags,
                "shown": [t for t in tags if not t.startswith(("key-", "root-", "mode-")) and t not in KEY_TAGS][:SHOWN_TAGS],
                "seconds": record.get("duration_s") or listed.get(video_id, {}).get("duration_s") or 0,
                "band": len(bands),
            })
        bands.append({"mark": mark, "name": name, "first": first, "count": len(ids),
                      "source": source, "why": why,
                      "seconds": sum(t["seconds"] for t in tracks[first:])})
    return tracks, bands


def _key(record: dict) -> str:
    if not record.get("key"):
        return "unknown"
    code = f" ({record['camelot']})" if record.get("camelot") else ""
    return f"{record['key']}{code}" + ("" if record.get("key_dependable") else ", doubtful")


def _tempo(record: dict) -> str:
    if record.get("tempo_dependable") and record.get("tempo_bpm"):
        return f"{record['tempo_bpm']:.0f} bpm"
    return ""


def _mode(record: dict) -> str:
    return record.get("mode") or "" if record.get("mode_dependable") else ""


def _tuning(record: dict) -> float | None:
    if (record.get("tuning_confidence") or 0) >= TUNING_MIN:
        return record.get("tuning_cents")
    return None


# ---------------------------------------------------------------- charts

class Axis:
    def __init__(self, count: int):
        self.count = count
        self.step = (W - LEFT - RIGHT) / max(count, 1)

    def left(self, i: float) -> float:
        return LEFT + i * self.step

    def mid(self, i: int) -> float:
        return LEFT + (i + 0.5) * self.step


def _text(x, y, body, cls="tick", anchor="start") -> str:
    return (f'<text class="{cls}" x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}">'
            f'{escape(str(body))}</text>')


def _line(x1, y1, x2, y2, cls="grid") -> str:
    return f'<line class="{cls}" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"/>'


def _bands(axis: Axis, bands: list[dict], height: float, labels: bool = True) -> str:
    out = []
    for i, band in enumerate(bands):
        x, width = axis.left(band["first"]), axis.step * band["count"]
        cls = "band parked" if not band["mark"].isdigit() else "band odd" if i % 2 == 0 else "band"
        out.append(f'<rect class="{cls}" x="{x:.1f}" y="0" width="{width:.1f}" height="{height:.1f}"/>')
        if labels:
            mark = band["mark"] if width >= 7 * len(band["mark"]) else band["mark"][0]
            out.append(_text(x + width / 2, 13, mark, "mark", "middle"))
    return "".join(out)


def _svg(axis, bands, height, label, body, labels=True) -> str:
    return (f'<svg viewBox="0 0 {W} {height}" role="img" aria-label="{escape(label)}" '
            f'data-n="{axis.count}">{_bands(axis, bands, height, labels)}{body}'
            f'<line class="cross" x1="-9" x2="-9" y1="0" y2="{height}"/></svg>')


def _figure(title: str, caption: str, svg: str, legend: str = "") -> str:
    return (f'<figure><figcaption><h3>{escape(title)}</h3><p>{escape(caption)}</p>{legend}'
            f'</figcaption><div class="scroll"><div class="plot">{svg}</div></div></figure>')


def _ribbon(axis, bands) -> str:
    row = 22
    height = TOP + row * len(bands) + 4
    body = []
    for i, band in enumerate(bands):
        x, width = axis.left(band["first"]), axis.step * band["count"]
        y = TOP + i * row
        cls = "block parked" if not band["mark"].isdigit() else "block"
        body.append(f'<rect class="{cls}" x="{x + 1:.1f}" y="{y}" width="{max(width - 2, 2):.1f}" '
                    f'height="16" rx="3"/>')
        number = f"{band['mark']}. " if band["mark"].isdigit() else ""
        words = (f"{number}{band['name']}: {_plural(band['count'], 'track')}, "
                 f"{_minutes(band['seconds'])}")
        fits_right = x + width + 8 + 7.0 * len(words) <= W
        body.append(_text(x + width + 6 if fits_right else x - 6, y + 12.5, words, "label",
                          "start" if fits_right else "end"))
    return _figure("Chapters", "Each block is one chapter, as wide as its number of tracks. "
                               "The numbers carry down into every chart below.",
                   _svg(axis, bands, height, "Chapters in play order", "".join(body), labels=False))


def _frame(axis, ticks, y_of, unit: str) -> list[str]:
    out = []
    for value, words in ticks:
        out.append(_line(LEFT, y_of(value), W - RIGHT, y_of(value)))
        out.append(_text(LEFT - 7, y_of(value) + 4, words, "tick", "end"))
    if unit:
        out.append(_text(4, 13, unit))
    return out


def _key_chart(axis, bands, tracks) -> str:
    row, height = 15, TOP + 15 * 12 + 8

    def y_of(number):
        return TOP + (12 - number) * row + row / 2

    body = _frame(axis, [(n, str(n)) for n in range(1, 13)], y_of, "Camelot")
    for i, track in enumerate(tracks):
        record = track["record"]
        code = str(record.get("camelot") or "")
        if not code[:-1].isdigit():
            continue
        x, y = axis.mid(i), y_of(int(code[:-1]))
        kind = "major" if code.endswith("B") else "minor"
        sure = "" if record.get("key_dependable") else " doubt"
        if kind == "major":
            body.append(f'<circle class="key {kind}{sure}" cx="{x:.1f}" cy="{y:.1f}" r="3.2"/>')
        else:
            body.append(f'<path class="key {kind}{sure}" d="M{x:.1f} {y - 4:.1f}l4 4l-4 4l-4 -4z"/>')
    legend = ('<p class="legend"><span><i class="dot major"></i>major</span>'
              '<span><i class="diamond minor"></i>minor</span>'
              '<span><i class="dot hollow"></i>hollow and faint: doubtful</span></p>')
    return _figure("Key", "The number of each track's key on the Camelot wheel. The scale is a "
                          "circle: 12 sits next to 1, so a jump from top to bottom is a small step.",
                   _svg(axis, bands, height, "Key number by position", "".join(body)), legend)


def _root_mode_chart(axis, bands, tracks) -> str:
    row = 11
    notes = list(reversed(NOTES))
    roots_top = TOP
    modes_top = roots_top + row * 12 + 20
    height = modes_top + row * len(MODE_ORDER) + 4
    body = [_text(4, 13, "Root note"), _text(4, modes_top - 7, "Mode")]
    for r, note in enumerate(notes):
        y = roots_top + r * row + row / 2
        body.append(_line(LEFT, y, W - RIGHT, y))
        body.append(_text(LEFT - 7, y + 4, note, "tick", "end"))
    for r, mode in enumerate(MODE_ORDER):
        y = modes_top + r * row + row / 2
        body.append(_line(LEFT, y, W - RIGHT, y))
        body.append(_text(LEFT - 7, y + 4, mode, "tick", "end"))
    width = max(min(axis.step - 1, 9), 2.5)
    for i, track in enumerate(tracks):
        record, x = track["record"], axis.mid(i) - width / 2
        if record.get("root") in notes and (record.get("root_confidence") or 0) >= ROOT_MIN:
            y = roots_top + notes.index(record["root"]) * row + 2
            body.append(f'<rect class="plain root" x="{x:.1f}" y="{y}" width="{width:.1f}" height="7" rx="1.5"/>')
        if _mode(record) in MODES:
            y = modes_top + MODE_ORDER.index(_mode(record)) * row + 2
            body.append(f'<rect class="plain mode" x="{x:.1f}" y="{y}" width="{width:.1f}" height="7" rx="1.5"/>')
    return _figure("Root note and mode",
                   "The root is the note a track rests on. The mode is the set of notes around it, "
                   "listed from the brightest sounding (lydian) to the darkest (locrian). A blank "
                   "column means the measurement was too doubtful to show.",
                   _svg(axis, bands, height, "Root note and mode by position", "".join(body)))


def _step_path(axis, values, y_of) -> str:
    parts, drawing = [], False
    for i, value in enumerate(values):
        if value is None:
            drawing = False
            continue
        y = y_of(value)
        parts.append(f"{'L' if drawing else 'M'}{axis.left(i):.1f} {y:.1f}H{axis.left(i + 1):.1f}")
        drawing = True
    return "".join(parts)


def _loudness_chart(axis, bands, tracks) -> str:
    values = [t["record"].get("loudness_db") for t in tracks]
    found = [v for v in values if v is not None] or [-20.0]
    low, high = 6 * math.floor(min(found) / 6), 6 * math.ceil(max(found) / 6)
    high = max(high, low + 6)
    height = 170

    def y_of(v):
        return TOP + (high - v) / (high - low) * (height - TOP - 8)

    step = 6 if high - low <= 36 else 12
    body = _frame(axis, [(v, str(v)) for v in range(low, high + 1, step)], y_of, "dB")
    body.append(f'<path class="trace" d="{_step_path(axis, values, y_of)}"/>')
    return _figure("Loudness", "Average level of each track, in decibels below the loudest a file "
                               "can hold. Higher on the chart is louder.",
                   _svg(axis, bands, height, "Loudness by position", "".join(body)))


def _brightness_chart(axis, bands, tracks) -> str:
    values = [t["record"].get("brightness_hz") or None for t in tracks]
    found = [v for v in values if v] or [1000.0]
    low, high = math.log2(min(found) / 1.1), math.log2(max(found) * 1.1)
    height = 170

    def y_of(v):
        return TOP + (high - math.log2(v)) / (high - low) * (height - TOP - 8)

    ticks = [(v, f"{v}") for v in (63, 125, 250, 500, 1000, 2000, 4000, 8000)
             if low <= math.log2(v) <= high]
    body = _frame(axis, ticks, y_of, "Hz")
    body.append(f'<path class="trace" d="{_step_path(axis, values, y_of)}"/>')
    return _figure("Brightness", "Where the weight of each track's sound sits, from dark (low) to "
                                 "bright (high). Each gridline is double the one below it.",
                   _svg(axis, bands, height, "Brightness by position", "".join(body)))


def _tempo_chart(axis, bands, tracks) -> str:
    values = [t["record"].get("tempo_bpm") if _tempo(t["record"]) else None for t in tracks]
    found = [v for v in values if v] or [100.0]
    low, high = 20 * math.floor(min(found) / 20), 20 * math.ceil(max(found) / 20)
    high = max(high, low + 20)
    height = 150

    def y_of(v):
        return TOP + (high - v) / (high - low) * (height - TOP - 8)

    step = 20 if high - low <= 100 else 40
    body = _frame(axis, [(v, str(v)) for v in range(low, high + 1, step)], y_of, "bpm")
    body += [f'<circle class="plain tempo" cx="{axis.mid(i):.1f}" cy="{y_of(v):.1f}" r="3"/>'
             for i, v in enumerate(values) if v]
    have = sum(v is not None for v in values)
    return _figure("Tempo", f"Beats per minute, shown only for the {have} of {len(tracks)} tracks "
                            "with a beat that can be trusted. Tracks without a beat, or with a "
                            "doubtful one, have no mark.",
                   _svg(axis, bands, height, "Tempo by position", "".join(body)))


def _tuning_chart(axis, bands, tracks) -> str:
    height = 150

    def y_of(v):
        return TOP + (50 - v) / 100 * (height - TOP - 8)

    body = _frame(axis, [(v, f"+{v}" if v > 0 else str(v)) for v in (-50, -25, 0, 25, 50)], y_of, "cents")
    body.append(_line(LEFT, y_of(0), W - RIGHT, y_of(0), "axis"))
    for i, track in enumerate(tracks):
        value = _tuning(track["record"])
        if value is None:
            continue
        x = axis.mid(i)
        body.append(_line(x, y_of(0), x, y_of(value), "stem"))
        body.append(f'<circle class="plain tuning" cx="{x:.1f}" cy="{y_of(value):.1f}" r="2.8"/>')
    return _figure("Tuning", "How far each track sits from standard tuning, in cents (hundredths of "
                             "a semitone). Above the line is sharp, below is flat. Doubtful "
                             "readings are left out.",
                   _svg(axis, bands, height, "Tuning offset by position", "".join(body)))


def _seam_chart(axis, bands, seams, weak: float) -> str:
    top = max([0.8] + [math.ceil(s["cost"] * 5) / 5 for s in seams.values()])
    height = 180

    def y_of(v):
        return TOP + (top - v) / top * (height - TOP - 8)

    ticks = [(n / 5, f"{n / 5:.1f}") for n in range(int(round(top * 5)) + 1)]
    body = _frame(axis, ticks, y_of, "Cost")
    width = max(axis.step - 2, 2)
    for i, seam in seams.items():
        x = axis.left(i + 1) - width / 2  # a seam sits on the line between two tracks
        cost = 0 if seam["unjudged"] else seam["cost"]
        cls = "seam weak" if not seam["unjudged"] and round(cost, 4) >= weak else "seam"
        body.append(f'<rect class="{cls}" data-i="{i}" x="{x:.1f}" y="{y_of(cost):.1f}" width="{width:.1f}" '
                    f'height="{max(y_of(0) - y_of(cost), 1):.1f}"><title>{escape(seam["words"])}</title></rect>')
    for band in bands[1:]:
        x = axis.left(band["first"])
        body.append(_line(x, TOP - 4, x, height, "join"))
    body.append(_line(LEFT, y_of(weak), W - RIGHT, y_of(weak), "limit"))
    legend = (f'<p class="legend"><span><i class="swatch weak"></i>weak seam ({weak:.2f} or more, at or above the dashed line)</span>'
              '<span><i class="swatch"></i>smoother</span>'
              '<span><i class="rule"></i>chapter boundary</span></p>')
    return _figure("Seam cost", "How rough the change is from one track into the next: 0 is "
                                "seamless, 1 is the roughest possible. Lower bars are better.",
                   _svg(axis, bands, height, "Seam cost between neighbouring tracks", "".join(body)), legend)


# ---------------------------------------------------------------- text sections

def _vibe_columns(tracks) -> list[str]:
    owned = Counter(tag for t in tracks for tag in set((t["record"].get("tag_sources") or {}).get("owner") or [])
                    if tag in t["tags"])
    return list(VIBE) + sorted(tag for tag, n in owned.items() if n >= OWNER_MIN and tag not in VIBE)


def _vibe(tracks, bands) -> str:
    columns = _vibe_columns(tracks)
    head = "".join(f'<th scope="col"><span>{escape(c)}</span></th>' for c in columns)
    rows = []
    for band in bands:
        mine = tracks[band["first"]: band["first"] + band["count"]]
        cells = []
        for column in columns:
            share = round(100 * sum(column in t["tags"] for t in mine) / len(mine))
            level = 0 if share == 0 else min(5, 1 + (share - 1) // 20)
            cells.append(f'<td class="h{level}">{share}</td>')
        number = f"{band['mark']}. " if band["mark"].isdigit() else ""
        rows.append(f'<tr><th scope="row">{escape(number + band["name"])}</th>{"".join(cells)}</tr>')
    return ('<section><h2>Vibe by chapter</h2><p>Each number is the percentage of the chapter\'s '
            'tracks that carry the tag. Darker cells in light mode, and lighter cells in dark mode, '
            'mean a larger share. Rows run in play order.</p><div class="scroll"><table class="vibe">'
            f'<thead><tr><th></th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>')


def _common(values, limit=3) -> str:
    counted = Counter(values).most_common(limit)
    return ", ".join(f"{name} ({n})" for name, n in counted)


def _cost_words(cost) -> str:
    return "not judged" if cost is None else f"{cost:.2f}"


def _cards(tracks, bands, seams) -> str:
    out = []
    for band in bands:
        first, count = band["first"], band["count"]
        mine = [t["record"] for t in tracks[first: first + count]]
        source = band["source"]
        keys = _common([f"{r['key']}, {r.get('camelot')}" if r.get("camelot") else r["key"]
                        for r in mine if r.get("key_dependable") and r.get("key")])
        keys = keys.replace("), ", "); ")
        modes = _common([_mode(r) for r in mine if _mode(r)], 7)
        loud = [r["loudness_db"] for r in mine if r.get("loudness_db") is not None]
        bright = [r["brightness_hz"] for r in mine if r.get("brightness_hz")]
        inside = [seams[i]["cost"] for i in range(first, first + count - 1)
                  if i in seams and not seams[i]["unjudged"]]
        facts = []
        if source.get("profile"):
            why = f". Picked because {band['why']}" if band["why"] else ""
            facts.append(("Sound profile", f"{source['profile']}{why}"))
        if source.get("distinctive_tags"):
            facts.append(("Stands out for", ", ".join(source["distinctive_tags"])))
        facts.append(("Common keys", keys or "none dependable"))
        facts.append(("Modes", modes or "none dependable"))
        facts.append(("Typical loudness", f"{median(loud):.0f} dB" if loud else "unknown"))
        facts.append(("Typical brightness", f"{median(bright):.0f} Hz" if bright else "unknown"))
        facts.append(("Average seam inside",
                      f"{sum(inside) / len(inside):.2f}" if inside else "no seams"))
        lead = seams.get(first - 1)
        if lead:
            cost = None if lead["unjudged"] else lead["cost"]
            facts.append(("Seam leading in", _cost_words(cost)))
        number = f"{band['mark']}. " if band["mark"].isdigit() else ""
        items = "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in facts)
        out.append(f'<article><h3>{escape(number + band["name"])}</h3>'
                   f'<p class="size">{_plural(count, "track")}, {_minutes(band["seconds"])}</p>'
                   f"<dl>{items}</dl></article>")
    return f'<section><h2>The chapters</h2>{"".join(out)}</section>'


def _order_table(tracks, bands, seams, weak: float) -> str:
    rows = []
    for i, track in enumerate(tracks):
        band = bands[track["band"]]
        if band["first"] == i:
            number = f"{band['mark']}. " if band["mark"].isdigit() else ""
            rows.append(f'<tr class="chapter"><th colspan="9">{escape(number + band["name"])}</th></tr>')
        record = track["record"]
        tuned = _tuning(record)
        seam = seams.get(i)
        after = ""
        if seam:
            after = report._label(seam)
            if not seam["unjudged"] and round(seam["cost"], 4) >= weak:
                after = f"<b>rough</b>: {escape(report.reason(seam, 'this one', 'the next'))}"
        cells = [
            str(i + 1), escape(track["name"]), report._length(track["seconds"]), escape(_key(record)),
            escape(_mode(record)), escape(_tempo(record)),
            "" if tuned is None else f"{tuned:+.0f}", escape(", ".join(track["shown"])), after,
        ]
        rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    head = "".join(f'<th scope="col">{h}</th>' for h in
                   ("#", "Track", "Length", "Key", "Mode", "Tempo", "Tuning (cents)", "Tags",
                    "Into the next track"))
    return ('<section><h2>Full order</h2><p>A blank cell means the value was too doubtful to show, '
            'or there is none.</p><div class="scroll"><table class="order">'
            f'<thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>')


HOW = """<section class="how"><h2>How to read this</h2>
<p>Seam cost scores the change from the end of one track to the start of the next, from 0
(you hardly notice it) to 1 (the roughest possible); it compares loudness, brightness, how the
sound fades, key, tempo, tuning and overall texture.</p>
<p>A Camelot code is a short name for a key: a number from 1 to 12 and a letter, A for minor and
B for major, arranged so that keys with neighbouring numbers sound good one after another.</p>
<p>A value is called dependable when the measurement stands clearly above the other
possibilities; anything else is marked doubtful or left out.</p>
<p>A mode is the pattern of notes a track uses around its root note, which is why two tracks on
the same root can feel brighter or darker.</p>
<p>The tuning offset is how many cents (hundredths of a semitone) a track sits above or below
standard tuning, and two tracks far apart in tuning can sound sour side by side.</p>
</section>"""

STYLE = """
:root{color-scheme:light dark;--page:#f9f9f9;--surface:#ffffff;--ink:#191919;--ink2:#5c5c5c;
--grid:#e7e7e7;--axis:#a8a8a8;--band:rgba(40,60,90,.055);--parked:rgba(40,60,90,.11);
--blue:#257de0;--orange:#d95a14;--weak:#c52f30;--calm:#9a9a9a;
--h1:#cce3fd;--t1:#191919;--h2:#9dc8f7;--t2:#191919;--h3:#6aabf1;--t3:#0b0b0b;
--h4:#2370cd;--t4:#ffffff;--h5:#0f4a96;--t5:#ffffff}
@media (prefers-color-scheme:dark){:root{--page:#0f1012;--surface:#191919;--ink:#efefef;
--ink2:#a6a6a6;--grid:#2e2e2e;--axis:#6a6a6a;--band:rgba(170,195,235,.07);
--parked:rgba(170,195,235,.14);--blue:#338ced;--orange:#e76624;--weak:#eb6263;--calm:#707070;
--h1:#0e3d7e;--t1:#ffffff;--h2:#1757ac;--t2:#ffffff;--h3:#2370cd;--t3:#ffffff;
--h4:#519ced;--t4:#0b0b0b;--h5:#9dc8f7;--t5:#0b0b0b}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);
font:15px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif}
main{max-width:1240px;margin:0 auto;padding:28px 20px 60px}
h1,h2{font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;font-weight:600;
line-height:1.2;overflow-wrap:anywhere}
h1{font-size:34px;margin:0 0 8px}h2{font-size:23px;margin:44px 0 8px}
h3{font-size:16px;margin:0}
p{max-width:78ch;margin:4px 0 8px}
.facts{display:flex;flex-wrap:wrap;gap:10px 34px;margin:18px 0 0;padding:14px 0;
border-top:2px solid var(--ink);border-bottom:1px solid var(--grid)}
.facts div{display:flex;flex-direction:column-reverse}
.facts dd{margin:0;font-size:22px;font-weight:600}.facts dt{color:var(--ink2);font-size:13px}
dt{color:var(--ink2)}
figure{margin:18px 0 0;padding:14px 14px 8px;background:var(--surface);border:1px solid var(--grid);
border-radius:4px}
figcaption p{color:var(--ink2);font-size:13.5px}
.scroll{overflow-x:auto}.plot{min-width:940px}
svg{display:block;width:100%;height:auto;touch-action:pan-x pan-y}
svg text{fill:var(--ink2);font-size:11.5px;font-variant-numeric:tabular-nums}
svg .mark{font-weight:600}svg .label{fill:var(--ink);font-size:12px}
.band{fill:transparent}.band.odd{fill:var(--band)}.band.parked{fill:var(--parked)}
.block{fill:var(--blue)}.block.parked{fill:var(--calm)}
.grid{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--axis);stroke-width:1}
.join{stroke:var(--ink2);stroke-width:1;stroke-dasharray:2 3}
.limit{stroke:var(--weak);stroke-width:1;stroke-dasharray:6 4}
.cross{stroke:var(--ink);stroke-width:1;opacity:.5;pointer-events:none}
.key.major{fill:var(--blue);stroke:var(--blue)}.key.minor{fill:var(--orange);stroke:var(--orange)}
.key.doubt{fill:var(--surface);stroke-width:1.2;opacity:.6}
.plain{fill:var(--blue)}.stem{stroke:var(--blue);stroke-width:1.4;opacity:.6}
.trace{fill:none;stroke:var(--blue);stroke-width:1.8;stroke-linejoin:round}
.seam{fill:var(--calm)}.seam.weak{fill:var(--weak)}
.legend{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:13px}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend i{display:inline-block;width:9px;height:9px}
.dot{border-radius:50%}.dot.major{background:var(--blue)}.diamond.minor{background:var(--orange);
transform:rotate(45deg) scale(.85)}.dot.hollow{border:1.5px solid var(--ink2)}
.swatch{background:var(--calm)}.swatch.weak{background:var(--weak)}
.legend .rule{width:0;height:13px;border-left:2px dotted var(--ink2)}
table{border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
.vibe th[scope=col]{vertical-align:bottom;font-weight:400;padding:4px 0}
.vibe th span{writing-mode:vertical-rl;transform:rotate(180deg);white-space:nowrap}
.vibe th[scope=row]{text-align:left;font-weight:600;padding:2px 10px 2px 0;min-width:170px}
.vibe td{min-width:36px;height:28px;text-align:center;border:2px solid var(--page);
background:var(--surface);color:var(--ink2);font-size:12px}
.vibe td.h1{background:var(--h1);color:var(--t1)}.vibe td.h2{background:var(--h2);color:var(--t2)}
.vibe td.h3{background:var(--h3);color:var(--t3)}.vibe td.h4{background:var(--h4);color:var(--t4)}
.vibe td.h5{background:var(--h5);color:var(--t5)}
article{display:grid;grid-template-columns:minmax(200px,280px) 1fr;grid-template-rows:auto 1fr;
column-gap:28px;padding:16px 0;border-top:1px solid var(--grid)}
article .size{grid-column:1;color:var(--ink2)}
article dl{grid-column:2;grid-row:1/span 2;display:grid;
grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:8px 22px;margin:0}
article dt{font-size:12.5px}article dd{margin:0}
.order{width:100%;min-width:1040px;background:var(--surface)}
.order th,.order td{text-align:left;vertical-align:top;padding:5px 8px;border-bottom:1px solid var(--grid)}
.order thead th{border-bottom:2px solid var(--ink)}
.order td:nth-child(2){min-width:220px}.order td:nth-child(9){min-width:190px}
.order .chapter th{background:var(--parked);font-size:14px;padding-top:9px}
.how p{margin-bottom:12px}
#tip{position:fixed;z-index:5;max-width:320px;padding:8px 10px;background:var(--surface);
color:var(--ink);border:1px solid var(--axis);border-radius:4px;font-size:13px;line-height:1.4;
pointer-events:none;white-space:pre-line;overflow-wrap:anywhere}
#tip[hidden]{display:none}
@media (max-width:700px){main{padding:18px 12px 40px}h1{font-size:27px}
article{display:block}article dl{margin-top:8px}}
"""

SCRIPT = """
(function () {
  var data = JSON.parse(document.getElementById('data').textContent);
  var tip = document.getElementById('tip');
  var crosses = document.querySelectorAll('.cross');
  var svgs = document.querySelectorAll('svg[data-n]');
  var n = data.tracks.length, left = %d, step = %f;
  document.querySelectorAll('.seam title').forEach(function (t) { t.remove(); });
  function hide() {
    tip.hidden = true;
    crosses.forEach(function (c) { c.setAttribute('x1', -9); c.setAttribute('x2', -9); });
  }
  function show(e) {
    var svg = e.currentTarget, box = svg.getBoundingClientRect();
    var x = (e.clientX - box.left) * %d / box.width;
    var i = Math.floor((x - left) / step);
    if (i < 0 || i >= n) { hide(); return; }
    var text = data.tracks[i];
    if (e.target.classList.contains('seam')) text = data.seams[e.target.dataset.i];
    var at = left + (i + 0.5) * step;
    if (e.target.classList.contains('seam')) at = left + (Number(e.target.dataset.i) + 1) * step;
    crosses.forEach(function (c) { c.setAttribute('x1', at); c.setAttribute('x2', at); });
    tip.textContent = text;
    tip.hidden = false;
    var tx = e.clientX + 14, ty = e.clientY + 14;
    if (tx + tip.offsetWidth > innerWidth - 8) tx = Math.max(8, e.clientX - tip.offsetWidth - 14);
    if (ty + tip.offsetHeight > innerHeight - 8) ty = Math.max(8, e.clientY - tip.offsetHeight - 14);
    tip.style.left = tx + 'px';
    tip.style.top = ty + 'px';
  }
  svgs.forEach(function (s) {
    s.addEventListener('pointermove', show);
    s.addEventListener('pointerdown', show);
    s.addEventListener('pointerleave', hide);
  });
  addEventListener('scroll', hide, { passive: true });
  // keep the charts lined up when one is scrolled sideways
  var panes = document.querySelectorAll('figure .scroll');
  panes.forEach(function (p) {
    p.addEventListener('scroll', function () {
      panes.forEach(function (q) { if (q !== p) q.scrollLeft = p.scrollLeft; });
      hide();
    });
  });
})();
"""


def render(proposal: dict, playlist: dict, chapters_data: dict, weak: float) -> str:
    tracks, bands = _gather(proposal, playlist, chapters_data)
    position = {t["id"]: i for i, t in enumerate(tracks)}
    axis = Axis(len(tracks))
    seams = {}
    for seam in proposal["seams"]:
        i = position[seam["from"]]
        a, b = tracks[i]["name"], tracks[position[seam["to"]]]["name"]
        cost = "not judged" if seam["unjudged"] else f"cost {seam['cost']:.2f}, {report._label(seam)}"
        words = f"{i + 1}. {a}\ninto {i + 2}. {b}\n{cost}\n{report.reason(seam, a, b)}"
        seams[i] = {**seam, "words": words}

    stats = proposal["stats"]
    title = proposal.get("title") or proposal["playlist_id"]
    facts = [("Tracks", str(len(tracks))),
             ("Total time", _minutes(sum(t["seconds"] for t in tracks))),
             ("Chapters", str(len(proposal["chapters"])))]
    if stats["mean_cost"] is not None:
        facts.append(("Average seam cost, proposed order", f"{stats['mean_cost']:.2f}"))
        facts.append(("Average seam cost, original order", f"{stats['original_mean_cost']:.2f}"))
    facts.append(("Weak seams", str(stats["weak_seams"])))
    facts.append(("Proposal code", "none (draft)" if proposal["draft"] else proposal["code"]))

    charts = "".join([
        _ribbon(axis, bands),
        _key_chart(axis, bands, tracks),
        _root_mode_chart(axis, bands, tracks),
        _loudness_chart(axis, bands, tracks),
        _brightness_chart(axis, bands, tracks),
        _tempo_chart(axis, bands, tracks),
        _tuning_chart(axis, bands, tracks),
        _seam_chart(axis, bands, seams, weak),
    ])

    hover = []
    for i, track in enumerate(tracks):
        record = track["record"]
        lines = [f"{i + 1}. {track['name']}", f"Key: {_key(record)}",
                 f"Tempo: {_tempo(record) or 'no dependable beat'}"]
        if track["shown"]:
            lines.append("Tags: " + ", ".join(track["shown"]))
        hover.append("\n".join(lines))
    payload = json.dumps({"tracks": hover, "seams": {str(i): s["words"] for i, s in seams.items()}},
                         ensure_ascii=False).replace("<", "\\u003c")

    return "".join([
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{escape(title)}: progression</title><style>{STYLE}</style></head><body><main>",
        f"<header><h1>{escape(title)}</h1>",
        "<p>This page shows how the proposed order moves from the first track to the last: its "
        "chapters, keys, loudness, brightness, tempo, tuning, the joins between tracks and the "
        "mood of each chapter.</p>",
        '<dl class="facts">',
        "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in facts),
        "</dl></header>",
        "<section><h2>Start to finish</h2><p>Every chart reads left to right by position in the "
        "proposed order, so you can look straight down from one chart to the next. Shaded stripes "
        "are chapters. Point at a chart to see the track there. On a narrow screen, scroll a "
        "chart sideways; the others follow.</p>",
        charts, "</section>",
        _vibe(tracks, bands),
        _cards(tracks, bands, seams),
        _order_table(tracks, bands, seams, weak),
        HOW,
        '</main><div id="tip" hidden></div>',
        f'<script type="application/json" id="data">{payload}</script>',
        f"<script>{SCRIPT % (LEFT, axis.step, W)}</script></body></html>\n",
    ])


def run(args) -> int:
    from segue.stages.order import WEAK

    playlist_id = store.resolve_playlist(args.playlist)[0]
    proposal = proposals.load(playlist_id)
    changed = proposals.is_stale(proposal)
    if changed:
        raise SystemExit(f"segue: {', '.join(changed)} changed since this proposal; run `segue order` again.")
    playlist = store.load_playlist(playlist_id)
    chapters_path = store.playlist_dir(playlist_id) / "chapters.json"
    chapters_data = store.read_json(chapters_path) if chapters_path.exists() else {}
    page = render(proposal, playlist, chapters_data, WEAK)
    path = store.playlist_dir(playlist_id) / "progression.html"
    with open(path, "w", encoding="utf-8", errors="replace", newline="\n") as handle:
        handle.write(page)
    print(str(path).encode("ascii", "replace").decode())
    return 0
