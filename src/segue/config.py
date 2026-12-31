"""Settings: segue.toml (committed defaults) overlaid by segue.local.toml (this PC only)."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "cache"   # downloaded audio; never committed
DATA_DIR = ROOT / "data"     # playlists, measurements, proposals, snapshots


def load(root: Path = ROOT) -> dict:
    settings: dict = {}
    for name in ("segue.toml", "segue.local.toml"):
        path = root / name
        if path.exists():
            for section, values in tomllib.loads(path.read_text(encoding="utf-8")).items():
                settings.setdefault(section, {}).update(values)
    return settings
