"""Sound fingerprints from LAION CLAP, a model that puts audio and words in one space.

A fingerprint is the L2-normalised mean of the embeddings of a few 10-second windows
of a track. torch and transformers are imported only when the model is first used.
"""

from __future__ import annotations

import argparse
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from segue import audio, store

if TYPE_CHECKING:
    import numpy as np

MODEL_ID = "laion/clap-htsat-unfused"
SR = 48_000
WINDOW_S = 10.0
SHORT_S = 12.0  # tracks shorter than this get a single window
POINTS = (0.25, 0.50, 0.75)


@lru_cache(maxsize=1)
def _load():
    from transformers import ClapModel, ClapProcessor

    model = ClapModel.from_pretrained(MODEL_ID).eval()
    return model, ClapProcessor.from_pretrained(MODEL_ID)


def _unit(vector: np.ndarray) -> np.ndarray:
    import numpy as np

    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("embedding has no direction (zero or not finite)")
    return vector / norm


def embed_audio(wav_48k: np.ndarray) -> np.ndarray:
    """One L2-normalised 512-d vector for a clip of about 10 s, mono at 48 kHz."""
    import torch

    model, processor = _load()
    # The processor crops longer clips at a random place, so trim to keep results repeatable.
    wav = wav_48k[: int(WINDOW_S * SR)]
    inputs = processor(audio=wav, sampling_rate=SR, return_tensors="pt")
    with torch.inference_mode():
        # pooler_output is the projection into the space shared with text.
        features = model.get_audio_features(**inputs).pooler_output
    return _unit(features[0].numpy())


def embed_text(text: str) -> np.ndarray:
    """L2-normalised 512-d vector for a description such as "eerie"."""
    import torch

    model, processor = _load()
    inputs = processor(text=[text], return_tensors="pt", padding=True, truncation=True)
    with torch.inference_mode():
        features = model.get_text_features(**inputs).pooler_output
    return _unit(features[0].numpy())


def score_text(fingerprint: list[float], text: str) -> float:
    """Cosine similarity between a track's fingerprint and a description."""
    import numpy as np

    return float(np.dot(_unit(np.asarray(fingerprint, dtype=np.float32)), embed_text(text)))


def _starts(duration_s: float) -> list[float]:
    """Where the windows begin: intro, 25%, 50%, 75% and the last 10 seconds."""
    if duration_s < SHORT_S:
        return [0.0]
    last = duration_s - WINDOW_S
    return [0.0, *(min(duration_s * p, last) for p in POINTS), last]


def embed_track(path: str | Path, duration_s: float) -> list[float]:
    """Fingerprint of a file; only the windows are decoded, never the whole track."""
    import numpy as np

    vectors = []
    for start in _starts(duration_s):
        wav = audio.decode(path, sr=SR, start=start, duration=WINDOW_S)
        if len(wav):
            vectors.append(embed_audio(wav))
    if not vectors:
        raise ValueError(f"no audio decoded from {path}")
    return [round(float(x), 5) for x in _unit(np.mean(vectors, axis=0))]


def fill(video_ids: list[str], force: bool = False) -> int:
    """Add fingerprints to measured, cached tracks; return how many were written."""
    todo = []
    for video_id in video_ids:
        path, record = store.audio_path(video_id), store.load_measurement(video_id)
        if path and record is not None and (force or record.get("fingerprint") is None):
            todo.append((video_id, path))

    filled = 0
    for number, (video_id, path) in enumerate(todo, 1):
        began = time.perf_counter()
        try:
            fingerprint = embed_track(path, audio.duration_of(path))
            if store.load_measurement(video_id) is None:
                raise RuntimeError("its measurement disappeared while embedding")
            # Merged into the current record, so changes made meanwhile are kept.
            store.update_track(video_id, {"fingerprint": fingerprint})
        except Exception as error:
            print(f"fingerprint {number}/{len(todo)} {video_id} failed: {error}",
                  file=sys.stderr, flush=True)
            continue
        filled += 1
        print(f"fingerprint {number}/{len(todo)} {video_id} "
              f"{time.perf_counter() - began:.1f}s", flush=True)
    return filled


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m segue.fingerprint",
                                     description="Fill sound fingerprints for an ingested playlist.")
    parser.add_argument("playlist", help="playlist URL, a name from segue.local.toml, or a local id")
    parser.add_argument("--force", action="store_true", help="compute again even if present")
    args = parser.parse_args(argv)
    playlist_id, _ = store.resolve_playlist(args.playlist)
    ids = [track["video_id"] for track in store.load_playlist(playlist_id)["tracks"]]
    print(f"filled {fill(ids, args.force)} fingerprints")
    return 0


if __name__ == "__main__":
    sys.exit(main())
