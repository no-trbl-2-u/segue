"""Reading audio through ffmpeg, so any container yt-dlp saves will work."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np


def _run(cmd: list[str]) -> bytes:
    result = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL)
    if result.returncode:
        lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(f"{cmd[0]}: {lines[-1] if lines else f'exit code {result.returncode}'}")
    return result.stdout


def decode(path: str | Path, sr: int = 22050, start: float | None = None,
           duration: float | None = None) -> np.ndarray:
    """Mono float32 samples; `start` and `duration` (seconds) read only that stretch."""
    import numpy as np

    cmd = ["ffmpeg", "-v", "error"]
    # Before -i, -ss seeks in the file instead of decoding up to that point.
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-i", str(path), "-vn", "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"]
    return np.frombuffer(_run(cmd), dtype=np.float32)


def decode_stereo(path: str | Path, sr: int, start: float, duration: float) -> np.ndarray:
    """Two-channel float32 samples, shape (n, 2), of one short stretch."""
    import numpy as np

    out = _run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
                "-i", str(path), "-vn", "-f", "f32le", "-ac", "2", "-ar", str(sr), "-"])
    return np.frombuffer(out, dtype=np.float32).reshape(-1, 2)


def probe(path: str | Path) -> dict:
    """Codec, bit rate, sample rate, channels and size of a file's first audio stream."""
    info = json.loads(_run([
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "stream=codec_name,bit_rate,sample_rate,channels:format=bit_rate,size",
        "-of", "json", str(path)]))
    stream, container = (info.get("streams") or [{}])[0], info.get("format", {})

    def number(value) -> int | None:
        return int(value) if str(value).isdigit() else None

    # webm does not state a bit rate for the stream, only for the file
    bitrate = number(stream.get("bit_rate")) or number(container.get("bit_rate"))
    size = number(container.get("size"))
    return {
        "codec": stream.get("codec_name"),
        "bitrate_kbps": round(bitrate / 1000, 1) if bitrate else None,
        "sample_rate_hz": number(stream.get("sample_rate")),
        "channels": stream.get("channels"),
        "size_mb": round(size / 1e6, 3) if size is not None else None,
    }


def duration_of(path: str | Path) -> float:
    """Length in seconds as ffprobe reports it."""
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
    return float(out.decode().strip())
