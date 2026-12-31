"""Sound profiles: how much each difference between two tracks matters.

A profile is `profiles/<name>.md`: prose for the agent plus one ```toml block.
"""

from __future__ import annotations

import math
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from segue import config

TERMS = ("key", "tempo", "loudness", "brightness", "edges", "fingerprint")

_DEFAULTS: dict[str, dict[str, float]] = {
    "weights": {"key": 0.25, "tempo": 0.25, "loudness": 0.15, "brightness": 0.10,
                "edges": 0.05, "fingerprint": 0.20},
    "limits": {"key_margin_min": 0.05, "pulse_min": 0.6},
    "scales": {"tempo_full_pct": 20.0, "loudness_full_db": 12.0,
               "brightness_full_octaves": 1.5, "fade_full_s": 8.0},
}


@dataclass(frozen=True)
class Profile:
    name: str
    approved: str
    weights: dict[str, float]
    key_margin_min: float
    pulse_min: float
    tempo_full_pct: float
    loudness_full_db: float
    brightness_full_octaves: float
    fade_full_s: float


def profiles_dir() -> Path:
    return Path(os.environ.get("SEGUE_PROFILES_DIR") or config.ROOT / "profiles")


def parse(name: str, text: str) -> Profile:
    where = f"segue: profile {name}.md"
    text = text.replace("\r\n", "\n")
    blocks = re.findall(r"^```toml[ \t]*\n(.*?)^```[ \t]*$", text, re.M | re.S)
    if len(blocks) != 1:
        raise SystemExit(f"{where} must have exactly one ```toml block, found {len(blocks)}.")
    try:
        data = tomllib.loads(blocks[0])
    except tomllib.TOMLDecodeError as error:
        raise SystemExit(f"{where} has invalid TOML ({error}); fix the block.") from None

    approved = data.pop("approved", "")
    if not isinstance(approved, str):
        raise SystemExit(f"{where}: approved must be a quoted string.")
    values = {table: dict(keys) for table, keys in _DEFAULTS.items()}
    for table, entries in data.items():
        if table not in values or not isinstance(entries, dict):
            raise SystemExit(f"{where}: unknown key {table}; remove it or fix the spelling.")
        for key, value in entries.items():
            label = f"{table}.{key}"
            if key not in values[table]:
                raise SystemExit(f"{where}: unknown key {label}; remove it or fix the spelling.")
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0):
                raise SystemExit(f"{where}: {label} must be a number of 0 or more.")
            if table == "scales" and value == 0:
                raise SystemExit(f"{where}: {label} must be above 0.")
            values[table][key] = float(value)
    if sum(values["weights"].values()) <= 0:
        raise SystemExit(f"{where}: weights sum to 0; give at least one a positive value.")
    return Profile(name=name, approved=approved, weights=values["weights"],
                   **values["limits"], **values["scales"])


def load(name: str) -> Profile:
    path = profiles_dir() / f"{name}.md"
    if not path.is_file():
        raise SystemExit(f"segue: no profile {name}; create {path}.")
    return parse(name, path.read_text(encoding="utf-8"))
