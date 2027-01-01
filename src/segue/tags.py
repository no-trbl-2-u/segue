"""Track tags: the pure rules. The vocabulary and thresholds are in tags.toml.

A track's tags depend only on its own record, the vocabulary and the park
length, never on the other tracks. No torch here: the caller passes the text
embeddings in as {prompt: vector}; a tag has several prompts and is compared
by the mean of their directions.
"""

from __future__ import annotations

import hashlib
import json
import math
import tomllib
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from segue import config

VOCABULARY_FILE = config.ROOT / "tags.toml"
# Record keys the tags are computed from.
INPUTS = ("whole", "intro", "outro", "duration_s", "fingerprint", "source_tags")
# The same for the `analysis` section; the rest of it (file details) does not matter here.
ANALYSIS_INPUTS = (
    "root", "root_confidence", "mode", "mode_dependable", "tuning_cents", "tuning_confidence",
    "harmonic_share", "evolution", "onset_rate", "dynamic_range_db", "bass_share", "stereo_width",
    "harmonic_stability", "silence_start_s", "silence_end_s",
)


def load_vocabulary(path: Path | None = None) -> dict:
    """The parsed file, plus "hash": its content hash, whatever the line endings."""
    text = (path or VOCABULARY_FILE).read_text(encoding="utf-8").replace("\r\n", "\n")
    vocabulary = tomllib.loads(text)
    names = [tag for group in vocabulary.get("sound", {}).values() for tag in _entries(group)]
    repeated = sorted(tag for tag, count in Counter(names).items() if count > 1)
    if repeated:
        raise SystemExit(f"segue: tags.toml uses a tag in two groups: {', '.join(repeated)}")
    vocabulary["hash"] = _digest(text)
    return vocabulary


def _entries(group: dict) -> dict[str, list[str]]:
    """Every competitor in a group: the tags and the background entries."""
    return {**group["tags"], **group.get("background", {})}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def stamp(record: dict, vocabulary: dict, park_minutes: float) -> dict:
    """What a tagging was made from; unchanged stamps mean nothing to do."""
    analysis = record.get("analysis") or {}
    inputs = [park_minutes, *(record.get(key) for key in INPUTS),
              *(analysis.get(key) for key in ANALYSIS_INPUTS)]
    return {"vocabulary": vocabulary["hash"], "inputs": _digest(json.dumps(inputs, sort_keys=True))}


def normalise(tag: str) -> str:
    return "-".join(tag.lower().split())


def _number(window: dict, key: str) -> float | None:
    value = window.get(key)
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return None


def key_tag(key: str) -> str:
    """"D# minor" -> "key-d-sharp-minor"."""
    return "key-" + normalise(key.replace("#", "-sharp").replace("b ", "-flat ", 1))


def measured_tags(record: dict, limits: dict, park_minutes: float) -> list[str]:
    whole = record.get("whole") or {}
    tags = []

    pulse = _number(whole, "pulse")
    if pulse is not None:
        steady = pulse >= limits["steady_beat_pulse"]
        tags.append("steady-beat" if steady else "beatless")
        tempo = _number(whole, "tempo_bpm")
        if steady and tempo is not None:
            if tempo < limits["slow_below_bpm"]:
                tags.append("slow")
            elif tempo > limits["fast_above_bpm"]:
                tags.append("fast")

    margin = _number(whole, "key_margin")
    if margin is not None:
        if margin >= limits["clear_key_margin"]:
            tags.append("clear-key")
            if whole.get("key"):
                tags.append(key_tag(whole["key"]))
        else:
            tags.append("no-clear-key")

    loudness = _number(whole, "loudness_db")
    if loudness is not None:
        if loudness < limits["quiet_below_db"]:
            tags.append("quiet")
        elif loudness > limits["loud_above_db"]:
            tags.append("loud")

    brightness = _number(whole, "brightness_hz")
    if brightness is not None:
        if brightness < limits["dark_below_hz"]:
            tags.append("dark")
        elif brightness > limits["bright_above_hz"]:
            tags.append("bright")

    for window, slow_edge, hard_edge in (("intro", "fades-in", "hard-start"),
                                         ("outro", "fades-out", "hard-end")):
        fade = _number(record.get(window) or {}, "fade_s")
        if fade is not None:
            if fade >= limits["fade_min_s"]:
                tags.append(slow_edge)
            elif fade < limits["hard_edge_below_s"]:
                tags.append(hard_edge)

    duration = _number(record, "duration_s")
    if duration is not None:
        if duration > park_minutes * 60:
            tags.append("long")
        elif duration < limits["short_below_s"]:
            tags.append("short")
    tags += _analysis_tags(record.get("analysis") or {}, limits)
    return sorted(tags)


# (analysis key, tag, limit, tag, limit): the first at or below, the second at or above.
_EXTREMES = (
    ("harmonic_share", "noisy", "noisy_harmonic", "tonal", "tonal_harmonic"),
    ("evolution", "static", "static_evolution", "evolving", "evolving_evolution"),
    ("onset_rate", "sparse", "sparse_onsets", "busy", "busy_onsets"),
    ("dynamic_range_db", "flat-dynamics", "flat_dynamics_db", "wide-dynamics", "wide_dynamics_db"),
    ("bass_share", "thin", "thin_bass_share", "bass-heavy", "bass_heavy_share"),
    ("stereo_width", "narrow-stereo", "narrow_stereo", "wide-stereo", "wide_stereo"),
    ("harmonic_stability", "harmony-moving", "moving_stability", "harmony-still", "still_stability"),
    ("silence_start_s", None, None, "silent-start", "silent_start_s"),
    ("silence_end_s", None, None, "long-tail", "long_tail_s"),
)


def _analysis_tags(analysis: dict, limits: dict) -> list[str]:
    tags = []
    root_confidence = _number(analysis, "root_confidence")
    if analysis.get("root") and root_confidence is not None and root_confidence >= limits["root_confidence_min"]:
        tags.append("root-" + normalise(analysis["root"].replace("#", "-sharp")))
    if analysis.get("mode") and analysis.get("mode_dependable"):
        tags.append("mode-" + normalise(analysis["mode"]))

    cents, sure = _number(analysis, "tuning_cents"), _number(analysis, "tuning_confidence")
    if (cents is not None and sure is not None and abs(cents) >= limits["detuned_cents"]
            and sure >= limits["detuned_confidence_min"]):
        tags.append("detuned")

    for key, low_tag, low, high_tag, high in _EXTREMES:
        value = _number(analysis, key)
        if value is None:
            continue
        if low_tag and value <= limits[low]:
            tags.append(low_tag)
        elif value >= limits[high]:
            tags.append(high_tag)
    return tags


def prompts(vocabulary: dict) -> list[str]:
    return [prompt for group in vocabulary.get("sound", {}).values()
            for listed in _entries(group).values() for prompt in listed]


def _cosine(a: list[float], b: list[float]) -> float:
    norm = math.sqrt(math.fsum(x * x for x in a) * math.fsum(x * x for x in b))
    return math.fsum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(math.fsum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector


def _ensemble(listed: list[str], embeddings: Mapping[str, object]) -> list[float]:
    """The mean direction of a tag's prompts."""
    vectors = [_unit([float(x) for x in embeddings[prompt]]) for prompt in listed]
    return _unit([math.fsum(column) / len(vectors) for column in zip(*vectors, strict=True)])


def sound_tags(fingerprint: list[float], vocabulary: dict,
               embeddings: Mapping[str, object]) -> tuple[list[str], dict[str, float]]:
    """(tags picked, {tag: share of its group} for every sound tag).

    Background entries take their share of the softmax but are neither picked nor reported.
    """
    scale = vocabulary.get("scale", 30.0)
    picked: list[str] = []
    scores: dict[str, float] = {}
    for group in vocabulary.get("sound", {}).values():
        logits = {tag: scale * _cosine(fingerprint, _ensemble(listed, embeddings))
                  for tag, listed in _entries(group).items()}
        top = max(logits.values())
        weights = {tag: math.exp(value - top) for tag, value in logits.items()}
        total = math.fsum(weights.values())
        shares = {tag: weight / total for tag, weight in weights.items()}
        ranked = sorted(shares, key=lambda tag: (-shares[tag], tag))[: group["pick"]]
        picked += [tag for tag in ranked if tag in group["tags"] and shares[tag] >= group["min_share"]]
        scores.update({tag: round(share, 3) for tag, share in shares.items() if tag in group["tags"]})
    return sorted(picked), scores


def merge(sources: dict) -> list[str]:
    """The record's `tags`: every source together, less what the owner removed."""
    found = {tag for name in ("measured", "sound", "source", "owner") for tag in sources.get(name, [])}
    return sorted(found - set(sources.get("owner_removed", [])))


def tag_record(record: dict, vocabulary: dict, embeddings: Mapping[str, object],
               park_minutes: float) -> dict:
    """The keys the tag stage owns (without tagged_at); the record is not changed."""
    old = record.get("tag_sources") or {}
    fingerprint = record.get("fingerprint")
    sound, scores = sound_tags(fingerprint, vocabulary, embeddings) if fingerprint else ([], {})
    sources = {
        "measured": measured_tags(record, vocabulary["measured"], park_minutes),
        "sound": sound,
        "source": sorted(set(record.get("source_tags") or [])),
        "owner": sorted(old.get("owner", [])),
        "owner_removed": sorted(old.get("owner_removed", [])),
        **stamp(record, vocabulary, park_minutes),
    }
    return {"tags": merge(sources), "tag_sources": sources, "tag_scores": scores}


def edit(record: dict, add: list[str] = (), drop: list[str] = ()) -> dict:
    """The keys to update after the owner adds or drops tags by hand."""
    sources = dict(record.get("tag_sources") or {})
    added = {normalise(t) for t in add} - {""}
    dropped = {normalise(t) for t in drop} - {""}
    sources["owner"] = sorted((set(sources.get("owner", [])) | added) - dropped)
    sources["owner_removed"] = sorted((set(sources.get("owner_removed", [])) | dropped) - added)
    return {"tags": merge(sources), "tag_sources": sources}


def _own(record: dict) -> list[str]:
    """A record's tags without those that only the uploader supplied."""
    sources = record.get("tag_sources") or {}
    ours = {t for name in ("measured", "sound", "owner") for t in sources.get(name) or []}
    return [t for t in record.get("tags") or [] if t in ours or not sources]


def counts(records: list[dict], uploader_tags: bool = True) -> list[tuple[str, int]]:
    """(tag, how many records have it), most common first, then by name.

    With `uploader_tags` false, tags that came only from the uploader are left
    out: words like "music" sit on most tracks and say nothing about the sound.
    """
    total = Counter(tag for record in records
                    for tag in (record.get("tags") or [] if uploader_tags else _own(record)))
    return sorted(total.items(), key=lambda item: (-item[1], item[0]))
