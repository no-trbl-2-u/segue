"""`segue measure`: key, tempo, pulse, loudness, brightness and fades per track.

Also stores segue.analysis (root, mode, timbre, dynamics...) under `analysis`,
and adds it to tracks measured before it existed without touching the rest.

`intro` and `outro` describe the first and last `edge_seconds` of sound, silence
at the ends skipped. `measure_version` says how `whole`, `intro` and `outro` were
measured; a record with another (or no) version is measured again on the next
run, keeping its fingerprint.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from segue import analysis, audio, config, models, store
from segue.seam import camelot
from segue.stages.describe import KEY_MARGIN_DEPENDABLE, PULSE_DEPENDABLE

if TYPE_CHECKING:
    import numpy as np

SR = 22050
HOP = 512  # librosa's default frame step, used by onset strength and RMS
BEAT_BPM = (40, 200)  # beat intervals searched for regularity
# Onset strength that varies less than the first value is numerical ripple (a
# held drone reaches about 0.07; the quietest real track so far is 0.17).
ONSET_FLOOR, ONSET_FULL = 0.07, 0.15
FADE_SMOOTH_SECONDS = 0.5
FADE_WITHIN_DB = 6.0
SILENT_DB = -60.0
SAMPLE_SECONDS = 60
SAMPLE_POINTS = (0.25, 0.50, 0.75)
LONGEST_REACH = 600  # seconds of a parked track's end searched for sound, at most
MEASURE_VERSION = 2  # 2: the edge windows skip silence
STEREO_SECONDS = 10  # stereo width is read from one short stretch at each sample point
ANALYSIS_SUMMARY = ("root", "root_confidence", "mode", "mode_dependable", "tuning_cents",
                    "tuning_confidence")

# Krumhansl-Schmuckler key profiles.
MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=int, metavar="N", help="measure at most N tracks")
    parser.add_argument("--only", nargs="+", action="extend", metavar="ID",
                        help="measure only these video ids, comma- or space-separated; use = for an id "
                             "starting with '-', e.g. --only=-PevdNqT5-w,abc123")
    parser.add_argument("--force", action="store_true", help="measure again even if already measured")


def _key_of(y: np.ndarray) -> tuple[str, float]:
    import librosa
    import numpy as np

    chroma = librosa.feature.chroma_cqt(y=y, sr=SR).mean(axis=1)
    if not chroma.std() > 0:  # silence: no key at all
        return "C major", 0.0
    scores = []
    for tonic, note in enumerate(NOTES):
        for profile, mode in ((MAJOR, "major"), (MINOR, "minor")):
            fit = float(np.corrcoef(np.roll(profile, tonic), chroma)[0, 1])
            scores.append((fit, f"{note} {mode}"))
    scores.sort(reverse=True)
    return scores[0][1], scores[0][0] - scores[1][0]


def _regularity(onset: np.ndarray) -> float:
    """How regular the beat is, 0 to 1: how well onset strength matches itself one beat later."""
    import numpy as np

    weight = min(1.0, max(0.0, (float(onset.std()) - ONSET_FLOOR) / (ONSET_FULL - ONSET_FLOOR)))
    if weight == 0:
        return 0.0
    x = np.convolve(onset, [0.25, 0.5, 0.25], mode="same")  # tolerate beats between frames
    x = x - x.mean()
    fastest, slowest = (60 * SR / HOP / bpm for bpm in reversed(BEAT_BPM))
    scores = []
    # One lag beyond each end, so that only true peaks count, not a smooth slope.
    for lag in range(int(fastest) - 1, min(int(slowest) + 3, len(x) - 1)):
        a, b = x[:-lag], x[lag:]
        norm = float(np.sqrt(np.dot(a, a) * np.dot(b, b)))
        scores.append(float(np.dot(a, b)) / norm if norm > 0 else 0.0)
    peaks = [mid for before, mid, after in zip(scores, scores[1:], scores[2:])
             if mid >= before and mid >= after]
    return weight * min(1.0, max(0.0, max(peaks, default=0.0)))


def _fade_seconds(y: np.ndarray, edge: str) -> float | None:
    """Seconds an intro takes to rise, or an outro to decay, to near its usual loud level."""
    import librosa
    import numpy as np

    power = librosa.feature.rms(y=y, hop_length=HOP)[0] ** 2
    width = round(FADE_SMOOTH_SECONDS * SR / HOP)
    padded = np.pad(power, (width // 2, width - 1 - width // 2), mode="edge")
    smooth = np.convolve(padded, np.ones(width) / width, mode="valid")
    level = 10 * np.log10(np.maximum(smooth, 1e-10))
    reference = float(np.percentile(level, 90))
    if reference <= SILENT_DB:
        return None
    loud = np.flatnonzero(level >= reference - FADE_WITHIN_DB)
    if edge == "intro":
        seconds = loud[0] * HOP / SR
    else:
        seconds = len(y) / SR - loud[-1] * HOP / SR
    return round(float(max(0.0, seconds)), 2)


def window(y: np.ndarray, edge: str | None = None) -> models.Window:
    """Measure one stretch of audio; `edge` is "intro" or "outro" to also time its fade."""
    import librosa
    import numpy as np

    if len(y) == 0:
        raise ValueError("no audio decoded")
    fade = _fade_seconds(y, edge) if edge else None
    if len(y) < SR:  # the analysis frames need about a second
        y = np.pad(y, (0, SR - len(y)))
    key, margin = _key_of(y)
    onset = librosa.onset.onset_strength(y=y, sr=SR)
    tempo = librosa.feature.tempo(onset_envelope=onset, sr=SR)
    return models.Window(
        key=key,
        key_margin=round(margin, 4),
        tempo_bpm=round(float(np.atleast_1d(tempo)[0]), 2),
        pulse=round(_regularity(onset), 4),
        loudness_db=round(float(librosa.amplitude_to_db(librosa.feature.rms(y=y)).mean()), 2),
        brightness_hz=round(float(librosa.feature.spectral_centroid(y=y, sr=SR).mean()), 1),
        fade_s=fade,
    )


def _end_of(path: Path, length: float, edge_seconds: float, edge: str):
    """The start or end of a parked track, long enough to hold an edge window of sound."""
    for reach in (max(edge_seconds, SAMPLE_SECONDS), LONGEST_REACH):
        start = 0.0 if edge == "intro" else max(0.0, length - reach)
        y = audio.decode(path, SR, start=start, duration=reach)
        lead, trail = analysis.silent_edges(y, SR)
        if len(y) - lead - trail >= edge_seconds * SR:
            break
    return y


def _load(path: Path, edge_seconds: float, park_seconds: float):
    """(length, sampled, body, head, tail).

    `body` is the whole track, or samples of a parked one; `head` and `tail` are
    the untrimmed audio the intro and outro windows are cut from.
    """
    import numpy as np

    length = audio.duration_of(path)
    sampled = length > park_seconds
    if sampled:  # never decode a parked track end to end
        head = _end_of(path, length, edge_seconds, "intro")
        tail = _end_of(path, length, edge_seconds, "outro")
        body = np.concatenate([
            audio.decode(path, SR, start=max(0.0, min(length * point, length - SAMPLE_SECONDS)),
                         duration=SAMPLE_SECONDS)
            for point in SAMPLE_POINTS
        ])
    else:
        body = audio.decode(path, SR)
        length = len(body) / SR
        head = tail = body
    return length, sampled, body, head, tail


def _edges(loaded, edge_seconds: float):
    """The (intro, outro) windows of loaded audio."""
    head, tail = loaded[3], loaded[4]
    return (analysis.sound_window(head, SR, edge_seconds, "intro"),
            analysis.sound_window(tail, SR, edge_seconds, "outro"))


def _stereo_width(path: Path, length: float) -> float | None:
    """Side energy over mid plus side, 0 (mono) to 1; None for silence."""
    import numpy as np

    mid = side = 0.0
    for point in SAMPLE_POINTS:
        start = max(0.0, min(length * point, length - STEREO_SECONDS))
        pair = audio.decode_stereo(path, SR, start, STEREO_SECONDS).astype(np.float64)
        mid += float(np.square(pair[:, 0] + pair[:, 1]).sum())
        side += float(np.square(pair[:, 0] - pair[:, 1]).sum())
    return round(side / (mid + side), 4) if mid + side > 0 else None


def _analysis(path: Path, loaded, edge_seconds: float) -> dict:
    """The `analysis` keys of a track record, and the summary keys read off them."""
    length, sampled, body, head, tail = loaded
    intro, outro = _edges(loaded, edge_seconds)
    result = analysis.analyse(body, SR, intro, outro, sampled, head, tail)
    result["file"] = audio.probe(path)
    result["stereo_width"] = _stereo_width(path, length)
    return {
        "analysis": result,
        "analysis_version": analysis.VERSION,
        **{key: result[key] for key in ANALYSIS_SUMMARY},
    }


def measure_file(video_id: str, path: Path, edge_seconds: float, park_seconds: float) -> dict:
    """The Measurement and analysis for one audio file, as stored in data/tracks/."""
    loaded = _load(path, edge_seconds, park_seconds)
    length, sampled, body = loaded[:3]
    intro, outro = _edges(loaded, edge_seconds)
    measurement = models.Measurement(video_id, window(body), window(intro, "intro"), window(outro, "outro"))
    return {
        **asdict(measurement),
        "duration_s": round(length, 2),
        "measured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sampled": sampled,
        "measure_version": MEASURE_VERSION,
        **_analysis(path, loaded, edge_seconds),
    }


def summary(whole: dict) -> dict:
    """The flat keys of a track record, read off its whole-track window."""
    code = camelot(whole["key"])
    return {
        "key": whole["key"],
        "camelot": f"{code[0]}{code[1]}" if code else None,
        "key_dependable": whole["key_margin"] >= KEY_MARGIN_DEPENDABLE,
        "tempo_bpm": whole["tempo_bpm"],
        "tempo_dependable": whole["pulse"] >= PULSE_DEPENDABLE,
        "loudness_db": whole["loudness_db"],
        "brightness_hz": whole["brightness_hz"],
    }


def _backfill_summaries(video_ids: list[str]) -> None:
    """Add the summary keys to measured records that lack them, without decoding audio."""
    for video_id in video_ids:
        record = store.load_measurement(video_id)
        try:
            fields = summary(record["whole"])
        except (KeyError, TypeError):  # not measured, or an incomplete record
            continue
        if any(key not in record or record[key] != value for key, value in fields.items()):
            store.update_track(video_id, fields)


def run(args: argparse.Namespace) -> int:
    settings = config.load()
    edge_seconds = settings["measure"]["edge_seconds"]
    park_seconds = settings["order"]["park_over_minutes"] * 60
    playlist = store.load_playlist(store.resolve_playlist(args.playlist)[0])
    titles = {t["video_id"]: t.get("title") or "" for t in playlist["tracks"]}

    ids = list(titles)
    if args.only:
        only = list(dict.fromkeys(i for value in args.only for i in value.split(",") if i))
        for video_id in only:
            if video_id not in titles:
                print(f"not in this playlist: {video_id}", file=sys.stderr)
        ids = [i for i in ids if i in set(only)]

    todo: list[tuple[str, Path, bool]] = []  # the flag: only add the analysis
    missing: list[str] = []
    done_before = 0
    for video_id in ids:
        record = None if args.force else store.load_measurement(video_id)
        current = record is not None and record.get("measure_version") == MEASURE_VERSION
        if current and record.get("analysis_version") == analysis.VERSION:
            done_before += 1
            continue
        path = store.audio_path(video_id)
        if path is None:
            missing.append(video_id)
        else:
            todo.append((video_id, path, current))
    if args.limit is not None:
        todo = todo[: max(0, args.limit)]

    failed: list[str] = []
    upgraded = 0
    for number, (video_id, path, upgrade) in enumerate(todo, 1):
        label = f"[{number}/{len(todo)}] {video_id} {titles[video_id][:50]}"
        started = time.perf_counter()
        try:
            if upgrade:
                result = _analysis(path, _load(path, edge_seconds, park_seconds), edge_seconds)
                store.update_track(video_id, result)
            else:
                result = measure_file(video_id, path, edge_seconds, park_seconds)
                if not args.force and store.load_measurement(video_id) is not None:
                    result.pop("fingerprint")  # expensive, and unaffected by how we measure
                store.update_track(video_id, {**result, **summary(result["whole"])})
        except Exception as error:  # one bad file must not stop the run
            failed.append(video_id)
            print(f"{label}: FAILED: {error}", flush=True)
            continue
        took = f"took {time.perf_counter() - started:.0f} s"
        if upgrade:
            upgraded += 1
            sure = "" if result["mode_dependable"] else " (doubtful)"
            print(f"{label}: analysis added, {result['root']} {result['mode']}{sure} ({took})", flush=True)
            continue
        whole = result["whole"]
        note = ", sampled" if result["sampled"] else ""
        print(f"{label}: {whole['key']}, {whole['tempo_bpm']:.0f} bpm, {whole['loudness_db']:.0f} dB "
              f"({result['duration_s'] / 60:.1f} min{note}, {took})",
              flush=True)

    measured = sum(not upgrade for _, _, upgrade in todo) - sum(
        video_id in failed for video_id, _, upgrade in todo if not upgrade)
    print(f"measured {measured}, already measured {done_before}, "
          f"failed {len(failed)}, skipped for missing audio {len(missing)}, analysis added {upgraded}")
    if missing:
        print("missing audio: " + " ".join(missing))
    if failed:
        print("failed: " + " ".join(failed))

    _backfill_summaries(ids)
    return _fill_fingerprints([i for i in ids if store.load_measurement(i) is not None])


def _fill_fingerprints(video_ids: list[str]) -> int:
    """Hand measured tracks to segue.fingerprint, if that module exists."""
    if not video_ids or importlib.util.find_spec("segue.fingerprint") is None:
        return 0
    try:
        importlib.import_module("segue.fingerprint").fill(video_ids)
    except Exception as error:
        print(f"fingerprints failed: {error}", file=sys.stderr)
        return 1
    return 0
