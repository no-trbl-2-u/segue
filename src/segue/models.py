"""Records passed between stages and stored as JSON under data/."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Track:
    video_id: str
    title: str
    channel: str
    duration_s: int


@dataclass
class Window:
    """Measurements of one stretch of a track (whole, intro or outro)."""

    key: str            # e.g. "C# minor"
    key_margin: float   # how far the best key stands clear of the runner-up
    tempo_bpm: float
    pulse: float        # how strongly a beat is present; low means beatless
    loudness_db: float
    brightness_hz: float


@dataclass
class Measurement:
    video_id: str
    whole: Window
    intro: Window
    outro: Window
    fingerprint: list[float] | None = None  # filled once the fingerprint model is chosen (PLAN.md phase 2)
