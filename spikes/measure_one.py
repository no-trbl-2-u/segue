"""Spike: can free local tools measure one cached track on this PC?

Usage: uv run --with librosa python spikes/measure_one.py cache/audio/<id>.webm

Decodes with ffmpeg (so any container yt-dlp saves will work), then reports
key, tempo, loudness and brightness for the whole track, its first 20 s and
its last 20 s. Not part of the package; kept as evidence for PLAN.md.
"""

from __future__ import annotations

import subprocess
import sys

import librosa
import numpy as np

SR = 22050
EDGE_SECONDS = 20

# Krumhansl-Schmuckler key profiles.
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def decode(path: str) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"]
    raw = subprocess.run(cmd, check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def key_of(y: np.ndarray) -> tuple[str, float]:
    chroma = librosa.feature.chroma_cqt(y=y, sr=SR).mean(axis=1)
    scores = []
    for tonic in range(12):
        scores.append((float(np.corrcoef(np.roll(MAJOR, tonic), chroma)[0, 1]), f"{NOTES[tonic]} major"))
        scores.append((float(np.corrcoef(np.roll(MINOR, tonic), chroma)[0, 1]), f"{NOTES[tonic]} minor"))
    scores.sort(reverse=True)
    # Confidence: how far the best key stands clear of the runner-up.
    return scores[0][1], scores[0][0] - scores[1][0]


def describe(label: str, y: np.ndarray) -> None:
    key, key_conf = key_of(y)
    tempo = float(np.atleast_1d(librosa.feature.tempo(y=y, sr=SR))[0])
    onset = librosa.onset.onset_strength(y=y, sr=SR)
    pulse = float(onset.std() / (onset.mean() + 1e-9))  # crude "is there a beat" score
    rms_db = float(librosa.amplitude_to_db(librosa.feature.rms(y=y)).mean())
    centroid = float(librosa.feature.spectral_centroid(y=y, sr=SR).mean())
    print(
        f"{label:>6}: key={key} (margin {key_conf:.3f})  tempo={tempo:.1f} bpm (pulse {pulse:.2f})  "
        f"loudness={rms_db:.1f} dB  brightness={centroid:.0f} Hz"
    )


def main() -> None:
    y = decode(sys.argv[1])
    print(f"decoded {len(y) / SR:.1f} s")
    edge = EDGE_SECONDS * SR
    describe("whole", y)
    describe("intro", y[:edge])
    describe("outro", y[-edge:])


if __name__ == "__main__":
    main()
