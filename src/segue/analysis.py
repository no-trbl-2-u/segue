"""Everything else worth knowing about a track's sound: array in, dict out.

Values that cannot be computed honestly (silence, too short, no beat) are None.
Means are taken over frames louder than -60 dB. Floats keep 4 significant figures.

Mode is found with the root fixed. Relative modes (D dorian, A aeolian, C ionian,
...) share one set of notes and differ only in which one is the root, so a mode is
never more trustworthy than its root; check `root_confidence` and `mode_dependable`.

One rule for tuning: the chroma behind root, pitch_centre and mode is shifted by
tuning_cents only when tuning_confidence is at least 0.3; otherwise A440 (offset 0)
is assumed, and since the notes may then sit between semitones, root_confidence and
pitch_centre_confidence are the worst over the chroma folded at -33, 0 and +33 cents
(0 if another note wins), and mode_dependable needs the same mode from all three.
Near +-50 cents a note is genuinely between two semitones, however high the
tuning_confidence: the name given is one of two equally good ones.

name                     unit    range      how computed
chroma                   share   0..1 x12   mean amplitude per pitch class (C first) of tuning-corrected CQT peaks, sums to 1
root                     name    C..B       strongest bass (C1-B3) pitch class, helped by its fifth; full range if no bass
root_confidence          -       0..1       lead of the root over the best other class (its fifth aside), 50% lead = 1
pitch_centre             name    C..B       strongest pitch class over the full range (C1-B7)
pitch_centre_confidence  -       0..1       lead of that class over the runner-up, 50% lead = 1
pitch_classes_active     count   0..12      pitch classes holding at least 3% of the chroma
mode                     name    7 modes    best weighted fit of the mode's scale to the chroma rotated to the root
mode_margin              share   0..        score of the best mode minus that of the runner-up
scale_fit                share   0..1       share of the chroma inside the chosen mode's scale
mode_dependable          flag    bool       root_confidence >= 0.3, mode_margin >= 0.03, 5+ active classes, scale_fit >= 0.8
tuning_cents             cents   -50..50    offset from A440 tuning (librosa.estimate_tuning); None for noise
tuning_confidence        -       0..1       share of salient pitches within 10 cents of that offset; 0 = no better than chance
chord_change_rate        /min    0..30      runs of 2 s blocks whose chroma differs from the block before
harmonic_stability       -       0..1       fraction of adjacent 2 s blocks that keep the same chroma
onset_rate               /s      0..        detected note or hit onsets per second; 0 when onset strength is flat
tempo_candidates         bpm     40..200    up to 3 peaks of the mean autocorrelation tempogram, with strength 0..1
tempo_stability          -       0..1       fraction of tempogram frames agreeing (within 8%) with their median tempo
peak_db                  dBFS    ..0        largest absolute sample; lossy files can decode above 0
dynamic_range_db         dB      0..        95th minus 10th percentile of frame loudness, edge silence left out
crest_db                 dB      0..        peak minus RMS level
loudness_curve           dBFS    20 values  RMS level of 20 equal stretches (floor -80); None for sampled tracks
loudest_at               -       0..1       position of the loudest 3 s; None for sampled tracks
silence_start_s          s       0..        leading audio below -60 dB (intro and outro windows skip it)
silence_end_s            s       0..        trailing audio below -60 dB
bandwidth_hz             Hz      0..11025   mean spectral bandwidth
rolloff_hz               Hz      0..11025   mean frequency below which 85% of the spectrum lies
flatness                 -       0..1       mean spectral flatness; 0 pure tone, higher is noisier
zero_crossing_rate       -       0..1       mean fraction of samples that change sign
contrast                 dB      0..        mean spectral contrast (peaks over valleys) across bands
bass_share               share   0..1       energy below 250 Hz
mid_share                share   0..1       energy from 250 to 2000 Hz
high_share               share   0..1       energy above 2000 Hz; the three sum to 1
harmonic_share           share   0..1       energy HPSS (margin 2, below 5.5 kHz) calls harmonic; low: noise or hits
spectral_flux            -       0..        mean rise between successive level-normalised spectra
evolution                -       0..1       half loudness spread (10 dB = 1), half brightness spread (1 octave = 1)
mfcc                     -       13 values  mean mel-frequency cepstral coefficients
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

VERSION = 2
NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# Semitones above the root, and the degree that sets the mode apart.
MODES = {
    "ionian": ((0, 2, 4, 5, 7, 9, 11), 11),
    "dorian": ((0, 2, 3, 5, 7, 9, 10), 9),
    "phrygian": ((0, 1, 3, 5, 7, 8, 10), 1),
    "lydian": ((0, 2, 4, 6, 7, 9, 11), 6),
    "mixolydian": ((0, 2, 4, 5, 7, 9, 10), 10),
    "aeolian": ((0, 2, 3, 5, 7, 8, 10), 8),
    "locrian": ((0, 1, 3, 5, 6, 8, 10), 6),
}
TONIC_WEIGHT = 2.0
FIFTH_WEIGHT = 1.5
CHARACTER_WEIGHT = 1.5

ACTIVE_SHARE = 0.03
DEPENDABLE_ROOT = 0.3
DEPENDABLE_MARGIN = 0.03
DEPENDABLE_CLASSES = 5
DEPENDABLE_FIT = 0.8

N_FFT, HOP, ONSET_HOP = 4096, 2048, 512
BINS_PER_SEMITONE = 3
OCTAVES, BASS_OCTAVES = 7, 3
SILENT_DB, FLOOR_DB = -60.0, -80.0
BLOCK_SECONDS = 2.0
CHANGE_DISTANCE = 0.15  # cosine distance between blocks that counts as a change of harmony
ONSET_FLOOR = 0.07      # onset strength varying less than this is ripple, not onsets
NOISE_FLATNESS = 0.3
TUNING_WINDOW = 0.1     # semitones either side of the offset that count as agreeing with it
TUNING_TRUSTED = 0.3    # tuning_confidence needed before the offset moves the chroma

TONAL_KEYS = ("root", "root_confidence", "pitch_centre", "pitch_centre_confidence",
              "pitch_classes_active", "mode", "mode_margin", "scale_fit", "mode_dependable",
              "tuning_cents", "tuning_confidence", "chroma")
EDGE_KEYS = ("root", "root_confidence", "mode", "mode_margin", "chroma")
KEYS = TONAL_KEYS + (
    "chord_change_rate", "harmonic_stability", "onset_rate", "tempo_candidates", "tempo_stability",
    "peak_db", "dynamic_range_db", "crest_db", "loudness_curve", "loudest_at",
    "silence_start_s", "silence_end_s", "bandwidth_hz", "rolloff_hz", "flatness",
    "zero_crossing_rate", "contrast", "bass_share", "mid_share", "high_share",
    "harmonic_share", "spectral_flux", "evolution", "mfcc",
)


def _round(value) -> float | None:
    import numpy as np

    return float(f"{float(value):.4g}") if np.isfinite(value) else None


def _db(power):
    import numpy as np

    return 10 * np.log10(np.maximum(power, 10 ** (FLOOR_DB / 10)))


def _frame_db(y: np.ndarray, sr: int) -> np.ndarray:
    import librosa

    return _db(librosa.feature.rms(y=y, hop_length=ONSET_HOP)[0] ** 2)


def _audible(y: np.ndarray, sr: int) -> bool:
    return len(y) >= sr // 2 and bool((_frame_db(y, sr) > SILENT_DB).any())


def _lead(scores: np.ndarray, top: int, skip: tuple[int, ...] = ()) -> float:
    """How far `scores[top]` stands above the others: 0 to 1, where half as much again left over is 1."""
    rest = max(v for i, v in enumerate(scores) if i != top and i not in skip)
    return min(1.0, max(0.0, float((scores[top] - rest) / scores[top]) / 0.5))


def fit_mode(chroma: np.ndarray, root: int) -> tuple[str, float, float]:
    """(mode, margin over the runner-up, share of chroma inside its scale) for a fixed root."""
    import numpy as np

    rotated = np.roll(chroma, -root)
    scores = []
    for name, (scale, character) in MODES.items():
        weights = np.full(12, -1.0)
        weights[list(scale)] = 1.0
        weights[0] = TONIC_WEIGHT
        if 7 in scale:
            weights[7] = FIFTH_WEIGHT
        weights[character] = CHARACTER_WEIGHT
        scores.append((float(weights @ rotated), name))
    scores.sort(key=lambda item: -item[0])
    best = scores[0][1]
    return best, scores[0][0] - scores[1][0], float(rotated[list(MODES[best][0])].sum())


def _cqt(y: np.ndarray, sr: int, tuning: float) -> np.ndarray:
    """Constant-Q amplitude, 3 bins per semitone from C1, shifted to the track's own tuning."""
    import librosa
    import numpy as np
    from scipy.ndimage import median_filter

    if len(y) < 2 * sr:  # the lowest filters are over a second long
        y = np.pad(y, (0, 2 * sr - len(y)))
    per_octave = 12 * BINS_PER_SEMITONE
    cqt = librosa.cqt(y, sr=sr, hop_length=HOP, fmin=librosa.note_to_hz("C1") * 2 ** (tuning / 12),
                      n_bins=OCTAVES * per_octave, bins_per_octave=per_octave, tuning=0.0)
    # Amplitude, not energy: squaring would let one drone hide every other note.
    # Only what stands above its surroundings is a note: the rest is hiss and reverb wash,
    # which would otherwise make all 12 classes look used.
    amplitude = np.abs(cqt)
    return np.maximum(amplitude - median_filter(amplitude, size=(per_octave + 1, 1)), 0)


def _fold(power: np.ndarray, shift: int = 0) -> np.ndarray:
    """Sum CQT bins (starting at C) into the 12 pitch classes; keeps any time axis.

    `shift` moves the centre of every class by that many bins (thirds of a semitone).
    """
    import numpy as np

    pitch_class = ((np.arange(len(power)) + BINS_PER_SEMITONE // 2 - shift) // BINS_PER_SEMITONE) % 12
    return np.stack([power[pitch_class == n].sum(axis=0) for n in range(12)])


def _spectrum(y: np.ndarray) -> np.ndarray:
    import librosa
    import numpy as np

    return np.abs(librosa.stft(y, n_fft=N_FFT, hop_length=HOP))


def _tuning(magnitude: np.ndarray, sr: int) -> tuple[float, float]:
    """(offset from A440 in semitones, confidence 0..1) from the salient pitches of a spectrum."""
    import librosa
    import numpy as np

    pitches, strengths = librosa.piptrack(S=magnitude, sr=sr, n_fft=N_FFT)
    found = pitches > 0
    if not found.any():
        return 0.0, 0.0
    salient = pitches[found & (strengths >= np.median(strengths[found]))]
    offset = float(librosa.pitch_tuning(salient))
    away = (12 * np.log2(salient / 440) - offset + 0.5) % 1 - 0.5
    share = float(np.mean(np.abs(away) <= TUNING_WINDOW))
    chance = 2 * TUNING_WINDOW  # the share a flat histogram gives
    return offset, min(1.0, max(0.0, (share - chance) / (1 - chance)))


def _pitches(amplitude: np.ndarray, shift: int) -> tuple[np.ndarray, int, float, int, float]:
    """(chroma, root, root confidence, pitch centre, its confidence) under one folding."""
    import numpy as np

    total = _fold(amplitude, shift).sum(axis=1)
    chroma = total / total.sum()
    bass = _fold(amplitude[: BASS_OCTAVES * 12 * BINS_PER_SEMITONE], shift).sum(axis=1)
    low = bass / bass.sum() if bass.sum() > 0.02 * total.sum() else chroma
    support = low + 0.3 * np.roll(low, -7)  # a fifth above speaks for the note below it
    root = int(np.argmax(support))
    centre = int(np.argmax(chroma))
    return (chroma, root, _lead(support, root, skip=((root + 7) % 12,)),
            centre, _lead(chroma, centre))


def _tonal(y: np.ndarray, sr: int, magnitude: np.ndarray) -> tuple[dict, np.ndarray]:
    """The tonal measures of audible audio, and its chroma over time."""
    import librosa
    import numpy as np

    noise = float(librosa.feature.spectral_flatness(S=magnitude).mean()) > NOISE_FLATNESS
    offset, sureness = (0.0, 0.0) if noise else _tuning(magnitude, sr)
    trusted = sureness >= TUNING_TRUSTED
    amplitude = _cqt(y, sr, offset if trusted else 0.0)
    frames = _fold(amplitude)
    chroma, root, root_confidence, centre, centre_confidence = _pitches(amplitude, 0)
    mode, margin, scale_fit = fit_mode(chroma, root)
    same_mode = True
    if not trusted:  # would a third of a semitone either way have told another story?
        for shift in (-1, 1):
            other, other_root, other_sure, other_centre, other_centre_sure = _pitches(amplitude, shift)
            root_confidence = min(root_confidence, other_sure if other_root == root else 0.0)
            centre_confidence = min(centre_confidence,
                                    other_centre_sure if other_centre == centre else 0.0)
            same_mode = same_mode and fit_mode(other, root)[0] == mode
    active = int((chroma >= ACTIVE_SHARE).sum())
    result = {
        "root": NOTES[root],
        "root_confidence": _round(root_confidence),
        "pitch_centre": NOTES[centre],
        "pitch_centre_confidence": _round(centre_confidence),
        "pitch_classes_active": active,
        "mode": mode,
        "mode_margin": _round(margin),
        "scale_fit": _round(scale_fit),
        "mode_dependable": bool(same_mode and root_confidence >= DEPENDABLE_ROOT
                                and margin >= DEPENDABLE_MARGIN and active >= DEPENDABLE_CLASSES
                                and scale_fit >= DEPENDABLE_FIT),
        "tuning_cents": None if noise else _round(100 * offset),
        "tuning_confidence": _round(sureness),
        "chroma": [_round(v) for v in chroma],
    }
    return result, frames


def edge(y: np.ndarray, sr: int) -> dict:
    """The tonal subset kept for an intro or outro."""
    import numpy as np

    y = np.asarray(y, dtype=np.float32)
    if not _audible(y, sr):
        return dict.fromkeys(EDGE_KEYS)
    tonal, _ = _tonal(y, sr, _spectrum(y))
    return {key: tonal[key] for key in EDGE_KEYS}


def _harmony_changes(frames: np.ndarray, sr: int) -> dict:
    import numpy as np

    size = round(BLOCK_SECONDS * sr / HOP)
    blocks = [frames[:, i:i + size].mean(axis=1) for i in range(0, frames.shape[1] - size + 1, size)]
    quiet = 1e-6 * max((b.sum() for b in blocks), default=0.0)
    changed = []
    for a, b in zip(blocks, blocks[1:]):
        if a.sum() > quiet and b.sum() > quiet:
            similarity = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
            changed.append(1 - similarity > CHANGE_DISTANCE)
    if not changed:
        return {}
    runs = sum(now and not before for before, now in zip([False, *changed], changed))
    return {
        "chord_change_rate": _round(runs / (len(changed) * BLOCK_SECONDS / 60)),
        "harmonic_stability": _round(1 - sum(changed) / len(changed)),
    }


def _rhythm(y: np.ndarray, sr: int) -> dict:
    import librosa
    import numpy as np

    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=ONSET_HOP)
    if float(onset.std()) < ONSET_FLOOR:
        return {"onset_rate": 0.0, "tempo_candidates": []}
    onsets = librosa.onset.onset_detect(onset_envelope=onset, sr=sr, hop_length=ONSET_HOP)
    result = {"onset_rate": _round(len(onsets) / (len(y) / sr)), "tempo_candidates": []}

    # Without its local mean, onset strength only matches itself where hits really recur.
    from scipy.ndimage import uniform_filter1d

    swing = onset - uniform_filter1d(onset, round(2 * sr / ONSET_HOP))
    tempogram = librosa.feature.tempogram(onset_envelope=swing, sr=sr, hop_length=ONSET_HOP)
    bpms = librosa.tempo_frequencies(len(tempogram), sr=sr, hop_length=ONSET_HOP)
    usable = np.flatnonzero((bpms >= 40) & (bpms <= 200))
    mean = tempogram.mean(axis=1)
    peaks = [i for i in usable if mean[i] > 0 and mean[i] >= mean[i - 1] and mean[i] >= mean[i + 1]]
    peaks.sort(key=lambda i: -mean[i])
    result["tempo_candidates"] = [{"bpm": _round(bpms[i]), "strength": _round(min(1.0, mean[i]))}
                                  for i in peaks[:3]]
    if peaks and len(onset) >= len(tempogram):
        each = bpms[usable][np.argmax(tempogram[usable], axis=0)]
        middle = float(np.median(each))
        result["tempo_stability"] = _round(np.mean(np.abs(each / middle - 1) <= 0.08))
    return result


def _segments(values: np.ndarray, count: int = 20) -> list[np.ndarray] | None:
    import numpy as np

    return np.array_split(values, count) if len(values) >= count else None


def _dynamics(y: np.ndarray, sr: int, level: np.ndarray, sampled: bool) -> dict:
    import numpy as np

    loud = np.flatnonzero(level > SILENT_DB)
    inner = level[loud[0]: loud[-1] + 1]
    peak = 20 * np.log10(float(np.abs(y).max()))
    result = {
        "peak_db": _round(peak),
        "dynamic_range_db": _round(np.percentile(inner, 95) - np.percentile(inner, 10)),
        "crest_db": _round(peak - _db(np.mean(np.square(y, dtype=np.float64)))),
    }
    if not sampled:
        parts = _segments(y)
        result["loudness_curve"] = [_round(_db(np.mean(np.square(p, dtype=np.float64)))) for p in parts]
        width = min(len(level), round(3 * sr / ONSET_HOP))
        smooth = np.convolve(10 ** (level / 10), np.ones(width) / width, mode="valid")
        centre = int(np.argmax(smooth)) + (width - 1) / 2
        result["loudest_at"] = _round(centre / max(1, len(level) - 1))
    return result


def silent_edges(y: np.ndarray, sr: int) -> tuple[int, int]:
    """Samples of near-silence before and after the sound; both len(y) if there is none."""
    import numpy as np

    if len(y) == 0:
        return 0, 0
    loud = np.flatnonzero(_frame_db(y, sr) > SILENT_DB)
    if not len(loud):
        return len(y), len(y)
    frames = len(y) // ONSET_HOP
    return (min(len(y), int(loud[0]) * ONSET_HOP),
            min(len(y), max(0, frames - int(loud[-1])) * ONSET_HOP))


def sound_window(y: np.ndarray, sr: int, seconds: float, edge: str) -> np.ndarray:
    """The first ("intro") or last ("outro") `seconds` of sound in `y`.

    Silence at both ends is dropped first. Audio with no sound at all is cut as it is.
    """
    lead, trail = silent_edges(y, sr)
    if lead + trail < len(y):
        y = y[lead: len(y) - trail]
    size = int(seconds * sr)
    return y[:size] if edge == "intro" else y[-size:]


def _silence(head: np.ndarray, tail: np.ndarray, sr: int) -> dict:
    """Seconds of near-silence at the start of `head` and at the end of `tail`."""
    result = {}
    for name, samples, side in (("silence_start_s", head, 0), ("silence_end_s", tail, 1)):
        if len(samples) == 0:
            continue
        result[name] = _round(round(silent_edges(samples, sr)[side] / sr, 2))
    return result


def _timbre(y: np.ndarray, sr: int, magnitude: np.ndarray) -> dict:
    import librosa
    import numpy as np

    level = _db(librosa.feature.rms(y=y, frame_length=N_FFT, hop_length=HOP)[0] ** 2)
    keep = level[: magnitude.shape[1]] > SILENT_DB
    if not keep.any():
        return {}
    spec = magnitude[:, : len(keep)][:, keep]
    power = spec ** 2
    frequencies = librosa.fft_frequencies(sr=sr, n_fft=N_FFT)
    energy = power.sum(axis=1)
    total = float(energy.sum())
    centroid = librosa.feature.spectral_centroid(S=spec, sr=sr)[0]
    zcr = librosa.feature.zero_crossing_rate(y, frame_length=N_FFT, hop_length=HOP)[0][: len(keep)]

    normal = spec / np.maximum(spec.sum(axis=0), 1e-10)
    rise = np.maximum(np.diff(normal, axis=1), 0)

    low = spec[: N_FFT // 4]  # below 5.5 kHz, which keeps the median filters affordable
    harmonic = librosa.decompose.hpss(low, kernel_size=17, margin=2.0)[0]
    mel = librosa.feature.melspectrogram(S=power, sr=sr, n_fft=N_FFT)
    mfcc = librosa.feature.mfcc(S=librosa.power_to_db(mel), n_mfcc=13).mean(axis=1)

    result = {
        "bandwidth_hz": _round(librosa.feature.spectral_bandwidth(S=spec, sr=sr).mean()),
        "rolloff_hz": _round(librosa.feature.spectral_rolloff(S=spec, sr=sr).mean()),
        "flatness": _round(librosa.feature.spectral_flatness(S=spec).mean()),
        "zero_crossing_rate": _round(zcr[keep].mean()),
        "contrast": _round(librosa.feature.spectral_contrast(S=spec, sr=sr).mean()),
        "bass_share": _round(energy[frequencies < 250].sum() / total),
        "mid_share": _round(energy[(frequencies >= 250) & (frequencies < 2000)].sum() / total),
        "high_share": _round(energy[frequencies >= 2000].sum() / total),
        "harmonic_share": _round(min(1.0, (harmonic ** 2).sum() / (low ** 2).sum())),
        "spectral_flux": _round(np.sqrt((rise ** 2).sum(axis=0)).mean() if rise.size else 0.0),
        "mfcc": [_round(v) for v in mfcc],
    }
    loud_parts, bright_parts = _segments(level[: len(keep)][keep]), _segments(centroid)
    if loud_parts is not None:
        loudness = np.std([p.mean() for p in loud_parts])
        octaves = np.std(np.log2(np.maximum([p.mean() for p in bright_parts], 20.0)))
        result["evolution"] = _round(0.5 * min(1.0, loudness / 10) + 0.5 * min(1.0, octaves))
    return result


def analyse(y: np.ndarray, sr: int, intro: np.ndarray, outro: np.ndarray,
            sampled: bool = False, head: np.ndarray | None = None,
            tail: np.ndarray | None = None) -> dict:
    """All measures of a track.

    `y` is the whole track, or with `sampled` a few stretches of a long one, in
    which case nothing that depends on position in the track is given. `intro` and
    `outro` are the edge windows to describe (see `sound_window`); `head` and
    `tail` are the untrimmed start and end that silence is timed on, by default
    `y` itself (the windows when sampled).
    """
    import numpy as np

    y = np.asarray(y, dtype=np.float32)
    result = dict.fromkeys(KEYS)
    result["mode_dependable"] = False
    if head is None:
        head = intro if sampled else y
    if tail is None:
        tail = outro if sampled else y
    result.update(_silence(head, tail, sr))
    result["intro"] = edge(intro, sr)
    result["outro"] = edge(outro, sr)
    if not _audible(y, sr):
        return result
    magnitude = _spectrum(y)
    tonal, frames = _tonal(y, sr, magnitude)
    result.update(tonal)
    result.update(_harmony_changes(frames, sr))
    result.update(_rhythm(y, sr))
    result.update(_dynamics(y, sr, _frame_db(y, sr), sampled))
    result.update(_timbre(y, sr, magnitude))
    return result
