"""`segue describe`: a plain-language summary of a playlist's measurements."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from statistics import median

from segue import config, store, tags

# A key or tempo counts as dependable at or above these values. Chosen on
# 2026-12-31 from cached tracks of the liminal playlist, without listening.
# Key margin, 35 tracks: 10th percentile 0.037, median 0.11, 90th 0.26. Below
# 0.05 the best two keys are nearly tied; 30 of 35 pass.
# Pulse (beat regularity, 0 to 1), 62 tracks: 0.14 to 0.93, median 0.55; 24 pass.
# Synthetic drones, noise and lone hits score under 0.25, click tracks over 0.9.
# From 0.6 up, the tempo of three 30 s stretches matched the whole track's more
# often (about three in four) than below it (about three in five).
KEY_MARGIN_DEPENDABLE = 0.05
PULSE_DEPENDABLE = 0.6
TEMPO_BIN = 20  # bpm
TOP_TAGS = 15
WHOLE_FIELDS = {"key", "key_margin", "tempo_bpm", "pulse", "loudness_db", "brightness_hz"}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")


def _spread(values: list[float]) -> dict | None:
    if not values:
        return None
    return {"min": round(min(values), 1), "median": round(median(values), 1), "max": round(max(values), 1)}


def _complete(measurement: dict | None) -> bool:
    whole = (measurement or {}).get("whole")
    return isinstance(whole, dict) and WHOLE_FIELDS <= whole.keys()


def summarise(playlist: dict, park_minutes: float) -> dict:
    tracks = {t["video_id"]: t for t in playlist["tracks"]}
    measured = {i: m for i in tracks if _complete(m := store.load_measurement(i))}
    durations = [
        seconds for i, t in tracks.items()
        if (seconds := measured.get(i, {}).get("duration_s") or t.get("duration_s"))
    ]
    tagged = [r for i in tracks if (r := store.load_track(i) or {}).get("tagged_at")]
    whole = [m["whole"] for m in measured.values()]
    keyed = [w["key"] for w in whole if w["key_margin"] >= KEY_MARGIN_DEPENDABLE]
    tempos = [w["tempo_bpm"] for w in whole if w["pulse"] >= PULSE_DEPENDABLE]
    bins = Counter(int(tempo // TEMPO_BIN) * TEMPO_BIN for tempo in tempos)
    return {
        "playlist_id": playlist.get("playlist_id"),
        "title": playlist.get("title"),
        "tracks": len(tracks),
        "measured": len(measured),
        "missing": len(tracks) - len(measured),
        "park_over_minutes": park_minutes,
        "over_park_threshold": sum(d > park_minutes * 60 for d in durations),
        "key_margin_threshold": KEY_MARGIN_DEPENDABLE,
        "dependable_key": len(keyed),
        "common_keys": dict(Counter(keyed).most_common(5)),
        "pulse_threshold": PULSE_DEPENDABLE,
        "dependable_tempo": len(tempos),
        "tempo_bpm": _spread(tempos),
        "tempo_bins": {f"{low}-{low + TEMPO_BIN}": bins[low] for low in sorted(bins)},
        "loudness_db": _spread([w["loudness_db"] for w in whole]),
        "brightness_hz": _spread([w["brightness_hz"] for w in whole]),
        "duration_minutes": _spread([d / 60 for d in durations]),
        "tagged": len(tagged),
        "common_tags": dict(tags.counts(tagged, uploader_tags=False)[:TOP_TAGS]),
    }


def _text(s: dict) -> str:
    def share(count: int) -> str:
        return f"{count} of {s['measured']} ({100 * count / s['measured']:.0f}%)"

    def spread(key: str, unit: str) -> str:
        v = s[key]
        return f"min {v['min']:g}, median {v['median']:g}, max {v['max']:g} {unit}" if v else "none"

    lines = [
        f"{s['title'] or s['playlist_id']}: {s['tracks']} tracks, "
        f"{s['measured']} measured, {s['missing']} not measured.",
        f"{s['over_park_threshold']} run over {s['park_over_minutes']:g} minutes and would be parked at the end.",
        f"Track length: {spread('duration_minutes', 'minutes')}.",
    ]
    if not s["measured"]:
        lines.append("Nothing is measured yet; run `segue measure`.")
        return "\n".join(lines)
    keys = ", ".join(f"{k} ({n})" for k, n in s["common_keys"].items()) or "none"
    bins = ", ".join(f"{k} bpm: {n}" for k, n in s["tempo_bins"].items()) or "none"
    lines += [
        f"Dependable key (margin at least {s['key_margin_threshold']}): {share(s['dependable_key'])}.",
        f"  Most common: {keys}.",
        f"Dependable tempo (pulse at least {s['pulse_threshold']}): {share(s['dependable_tempo'])}.",
        f"  Tempo: {spread('tempo_bpm', 'bpm')}.",
        f"  Spread: {bins}.",
        f"Loudness: {spread('loudness_db', 'dB')} (closer to 0 is louder).",
        f"Brightness: {spread('brightness_hz', 'Hz')} (higher is brighter).",
    ]
    if s["tagged"]:
        common = ", ".join(f"{t} ({n})" for t, n in s["common_tags"].items())
        lines += [f"Tagged: {s['tagged']} of {s['tracks']} tracks.", f"  Most common tags: {common}."]
    else:
        lines.append("Tagged: none yet; run `segue tag`.")
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    playlist = store.load_playlist(store.resolve_playlist(args.playlist)[0])
    summary = summarise(playlist, config.load()["order"]["park_over_minutes"])
    if args.json:
        print(json.dumps(summary, indent=2))  # non-ASCII is escaped, so nothing is lost
    else:
        print(_text(summary).encode("ascii", "replace").decode())
    return 0
