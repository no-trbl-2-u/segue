"""Reading audio through ffmpeg, so any container yt-dlp saves will work."""

from __future__ import annotations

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


def duration_of(path: str | Path) -> float:
    """Length in seconds as ffprobe reports it."""
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
    return float(out.decode().strip())
