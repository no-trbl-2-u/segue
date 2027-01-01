"""Seam cost: how rough the change from the end of track A to the start of track B is.

Each term is a distance from 0 (no difference) to 1 (worst), or a skip reason.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from segue.profile import TERMS, Profile

if TYPE_CHECKING:
    import numpy as np

SILENT_DB = -60.0
# Every term a seam records; "root" stands in for "key" and uses its weight.
NAMES = ("key", "root", *TERMS[1:])
# cost by the gap between two root notes in semitones, folded to 0..6
_ROOT_GAP = (0.0, 0.9, 0.6, 0.4, 0.4, 0.2, 1.0)

_PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
# distance by steps round the Camelot wheel (0 to 6)
_SAME_LETTER = (0.0, 0.15, 0.40, 0.65, 0.85, 0.95, 1.0)
_OTHER_LETTER = (0.10, 0.35, 0.55, 0.75, 0.90, 1.0, 1.0)


def _pitch_class(note: str, accidental: str) -> int:
    return (_PITCH[note] + {"": 0, "#": 1, "♯": 1, "b": -1, "♭": -1}[accidental]) % 12


def camelot(key: str) -> tuple[int, str] | None:
    """("C# minor") -> (12, "A"); None if the text is not a key."""
    if not isinstance(key, str):
        return None
    match = re.fullmatch(r"([A-G])([#b♯♭]?) (major|minor)", key.strip())
    if not match:
        return None
    note, accidental, mode = match.groups()
    pc = _pitch_class(note, accidental)
    if mode == "major":
        return (pc * 7 + 7) % 12 + 1, "B"
    return ((pc + 3) * 7 + 7) % 12 + 1, "A"


def fingerprint_full(measurements: list[dict]) -> float:
    """The fingerprint distance that counts as worst, relative to these tracks."""
    import numpy as np

    prints = [m["fingerprint"] for m in measurements if m.get("fingerprint") is not None]
    if len(prints) < 2:
        return 1.0
    stack = np.asarray(prints, dtype=float)
    distances = 1.0 - (stack @ stack.T)[np.triu_indices(len(prints), k=1)]
    distances = distances[np.isfinite(distances)]
    if not distances.size:
        return 1.0
    return max(float(np.percentile(distances, 95)), 0.02)


def _clip(x: float) -> float:
    return min(max(x, 0.0), 1.0)


def _number(value) -> float | None:
    """A finite float, or None if missing."""
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _loudness(window: dict) -> float | None:
    value = window.get("loudness_db")
    if value is None:
        return None
    value = max(float(value), SILENT_DB)  # also turns -inf (digital silence) into the floor
    return value if math.isfinite(value) else None


_MISSING = {"skipped": "missing"}


def _key(a: dict, b: dict, profile: Profile) -> dict:
    margins = _number(a.get("key_margin")), _number(b.get("key_margin"))
    if None in margins:
        return dict(_MISSING)
    if min(margins) < profile.key_margin_min:
        return {"skipped": "no_clear_key"}
    first, second = camelot(a.get("key")), camelot(b.get("key"))
    if first is None or second is None:
        return dict(_MISSING)
    steps = min((first[0] - second[0]) % 12, (second[0] - first[0]) % 12)
    table = _SAME_LETTER if first[1] == second[1] else _OTHER_LETTER
    return {"d": table[steps],
            "a": f"{a['key']} ({first[0]}{first[1]})",
            "b": f"{b['key']} ({second[0]}{second[1]})"}


def _root(a: dict, b: dict, profile: Profile) -> dict:
    """`a` and `b` are the `analysis` edges: A's outro and B's intro."""
    notes = []
    for window in (a, b):
        name, confidence = window.get("root"), _number(window.get("root_confidence"))
        match = re.fullmatch(r"([A-G])([#b♯♭]?)", name.strip()) if isinstance(name, str) else None
        if match is None or confidence is None:
            return dict(_MISSING)
        if confidence < profile.root_confidence_min:
            return {"skipped": "no_clear_root"}
        notes.append((name.strip(), _pitch_class(*match.groups())))
    (first, x), (second, y) = notes
    gap = min((x - y) % 12, (y - x) % 12)
    return {"d": _ROOT_GAP[gap], "a": first, "b": second, "semitones": gap}


def _tuning(a: dict, b: dict, profile: Profile) -> dict:
    """`a` and `b` are whole track records."""
    cents = _number(a.get("tuning_cents")), _number(b.get("tuning_cents"))
    sure = _number(a.get("tuning_confidence")), _number(b.get("tuning_confidence"))
    if None in cents or None in sure:
        return dict(_MISSING)
    if min(sure) < profile.tuning_confidence_min:
        return {"skipped": "unsure_tuning"}
    apart = abs(cents[1] - cents[0]) % 100
    apart = min(apart, 100 - apart)  # 100 cents is a whole semitone: in tune again
    return {"d": _clip(apart / profile.tuning_full_cents), "a": cents[0], "b": cents[1],
            "cents": apart}


def _tempo(a: dict, b: dict, profile: Profile) -> dict:
    pulses = _number(a.get("pulse")), _number(b.get("pulse"))
    if None in pulses:
        return dict(_MISSING)
    if min(pulses) < profile.pulse_min:
        return {"skipped": "no_clear_beat"}
    first, second = _number(a.get("tempo_bpm")), _number(b.get("tempo_bpm"))
    if first is None or second is None or first <= 0 or second <= 0:
        return dict(_MISSING)
    x = math.log2(second / first)
    best, fold = math.inf, 0
    for k in (0, -1, 1):  # as is, then half and double time, which cost a little more
        candidate = (2 ** abs(x + k) - 1) * 100 / profile.tempo_full_pct + (0.15 if k else 0.0)
        if candidate < best:
            best, fold = candidate, k
    return {"d": _clip(best), "a": first, "b": second, "fold": fold}


def _loudness_term(a: dict, b: dict, profile: Profile) -> dict:
    first, second = _loudness(a), _loudness(b)
    if first is None or second is None:
        return dict(_MISSING)
    return {"d": _clip(abs(second - first) / profile.loudness_full_db), "a": first, "b": second}


def _brightness(a: dict, b: dict, profile: Profile) -> dict:
    first, second = _number(a.get("brightness_hz")), _number(b.get("brightness_hz"))
    if first is None or second is None:
        return dict(_MISSING)
    octaves = abs(math.log2(max(second, 50.0) / max(first, 50.0)))
    return {"d": _clip(octaves / profile.brightness_full_octaves), "a": first, "b": second}


def _edges(a: dict, b: dict, profile: Profile) -> dict:
    first, second = _number(a.get("fade_s")), _number(b.get("fade_s"))
    if first is None or second is None:
        return dict(_MISSING)
    soft_a = _clip(first / profile.fade_full_s)
    soft_b = _clip(second / profile.fade_full_s)
    return {"d": abs(soft_a - soft_b), "a": first, "b": second}


def _fingerprint(a: dict, b: dict, fp_full: float) -> dict:
    first, second = a.get("fingerprint"), b.get("fingerprint")
    if first is None or second is None:
        return {"skipped": "no_fingerprint"}
    import numpy as np

    dot = float(np.dot(np.asarray(first, dtype=float), np.asarray(second, dtype=float)))
    if not math.isfinite(dot):
        return dict(_MISSING)
    return {"d": _clip((1.0 - dot) / fp_full)}


def seam(a: dict, b: dict, profile: Profile, fp_full: float) -> dict:
    """Cost of playing measurement `b` straight after `a`: A's outro against B's intro."""
    out, into = a.get("outro") or {}, b.get("intro") or {}
    silent = any(level is not None and level <= SILENT_DB
                 for level in (_loudness(out), _loudness(into)))
    # root has no weight of its own: it takes key's place
    weights = {**profile.weights, "root": profile.weights["key"]}
    terms: dict[str, dict] = {}
    for name in NAMES:
        if weights[name] <= 0:
            terms[name] = {"skipped": "not_used"}
        elif silent and name in ("key", "root", "tempo", "brightness"):
            terms[name] = {"skipped": "silent"}
        elif name == "key":
            terms[name] = _key(out, into, profile)
        elif name == "root":
            if "d" in terms["key"]:
                terms[name] = {"skipped": "key_used"}
            else:
                terms[name] = _root((a.get("analysis") or {}).get("outro") or {},
                                    (b.get("analysis") or {}).get("intro") or {}, profile)
        elif name == "tempo":
            terms[name] = _tempo(out, into, profile)
        elif name == "loudness":
            terms[name] = _loudness_term(out, into, profile)
        elif name == "brightness":
            terms[name] = _brightness(out, into, profile)
        elif name == "edges":
            terms[name] = _edges(out, into, profile)
        elif name == "tuning":
            terms[name] = _tuning(a, b, profile)
        else:
            terms[name] = _fingerprint(a, b, fp_full)

    counted = [name for name in NAMES if "d" in terms[name]]
    if not counted:
        return {"cost": 0.5, "unjudged": True, "terms": terms}
    total = sum(weights[name] for name in counted)
    for name in counted:
        terms[name]["share"] = weights[name] * terms[name]["d"] / total
    cost = _clip(sum(terms[name]["share"] for name in counted))  # clip rounding error only
    return {"cost": cost, "unjudged": False, "terms": terms}


def matrix(measurements: list[dict], profile: Profile, fp_full: float) -> np.ndarray:
    """matrix[i][j] is the cost of track j straight after track i; the diagonal is 0."""
    import numpy as np

    # Convert each fingerprint once; converting inside every seam is what would be slow.
    prepared = [m if m.get("fingerprint") is None
                else {**m, "fingerprint": np.asarray(m["fingerprint"], dtype=float)}
                for m in measurements]
    costs = np.zeros((len(prepared), len(prepared)))
    for i, a in enumerate(prepared):
        for j, b in enumerate(prepared):
            if i != j:
                costs[i, j] = seam(a, b, profile, fp_full)["cost"]
    return costs
