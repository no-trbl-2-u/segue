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

from segue import config, tags

TERMS = ("key", "tempo", "loudness", "brightness", "edges", "fingerprint", "tuning")
# old profile name -> new; old chapters.json files still use the old one
RENAMED = {"ambient-drone": "beatless"}
MIN_SHARE = 0.6

_DEFAULTS: dict[str, dict[str, float]] = {
    "weights": {"key": 0.25, "tempo": 0.25, "loudness": 0.15, "brightness": 0.10,
                "edges": 0.05, "fingerprint": 0.20,
                "tuning": 0.10},
    "limits": {"key_margin_min": 0.05, "pulse_min": 0.6,
               "root_confidence_min": 0.5, "tuning_confidence_min": 0.3},
    "scales": {"tempo_full_pct": 20.0, "loudness_full_db": 12.0,
               "brightness_full_octaves": 1.5, "fade_full_s": 8.0, "tuning_full_cents": 40.0},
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
    root_confidence_min: float
    tuning_confidence_min: float
    tuning_full_cents: float
    # empty: the profile is never picked automatically
    applies_tags: tuple[str, ...] = ()
    min_share: float = 0.0


def profiles_dir() -> Path:
    return Path(os.environ.get("SEGUE_PROFILES_DIR") or config.ROOT / "profiles")


def _applies_to(where: str, table) -> tuple[tuple[str, ...], float]:
    if not isinstance(table, dict):
        raise SystemExit(f"{where}: applies_to must be a table.")
    for key in table:
        if key not in ("tags", "min_share"):
            raise SystemExit(f"{where}: unknown key applies_to.{key}; remove it or fix the spelling.")
    listed = table.get("tags")
    if (not isinstance(listed, list) or not listed
            or not all(isinstance(t, str) and t.strip() for t in listed)):
        raise SystemExit(f"{where}: applies_to.tags must be a list of one or more tag names.")
    share = table.get("min_share", MIN_SHARE)
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 < share <= 1:
        raise SystemExit(f"{where}: applies_to.min_share must be a number above 0 and at most 1.")
    return tuple(sorted({tags.normalise(t) for t in listed})), float(share)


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
    applies_tags, min_share = (), 0.0
    if "applies_to" in data:
        applies_tags, min_share = _applies_to(where, data.pop("applies_to"))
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
                   **values["limits"], **values["scales"],
                   applies_tags=applies_tags, min_share=min_share)


def load(name: str) -> Profile:
    path = profiles_dir() / f"{name}.md"
    if not path.is_file():
        if name in RENAMED:
            raise SystemExit(f"segue: profile {name} was renamed to {RENAMED[name]}; run "
                             "`segue chapters` again, or use the new name.")
        raise SystemExit(f"segue: no profile {name}; create {path}.")
    return parse(name, path.read_text(encoding="utf-8"))


def pick(records: list[dict]) -> tuple[str, str]:
    """(profile name, plain reason) for a group of track records, from their tags.

    Uploader-only tags are ignored. Of the profiles that fit, the one asking for
    the most tags wins, then the higher min_share, then the name.
    """
    owned = [{tag for tag, _ in tags.counts([r], uploader_tags=False)} for r in records]
    fits = []
    for path in sorted(profiles_dir().glob("*.md")):
        candidate = load(path.stem)
        if not candidate.applies_tags or not owned:
            continue
        share = sum(t >= set(candidate.applies_tags) for t in owned) / len(owned)
        if share >= candidate.min_share:
            fits.append((-len(candidate.applies_tags), -candidate.min_share, candidate.name,
                         share, candidate.applies_tags))
    if not fits:
        return "default", "no profile's tags cover enough of these tracks"
    _, _, name, share, wanted = min(fits)
    return name, f"{int(share * 100 + 1e-9)}% of tracks are {' and '.join(wanted)}"
