"""Track split, proposal code and stale check (design sections 1, 7 and 9)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from segue import config, store

# The track record keys that chapters and order read.
_ORDER_KEYS = ("whole", "intro", "outro", "fingerprint", "duration_s", "sampled",
               "analysis", "tuning_cents", "tuning_confidence", "tags")

def split(playlist: dict, excluded: set[str], placed: dict[str, str], park_minutes: float) -> dict:
    """Put each video id in one place, keeping the playlist's order."""
    out: dict = {"sequenced": [], "parked": [], "unmeasured": [], "excluded": [], "duplicates": []}
    failed = {f["video_id"]: f["reason"] for f in playlist.get("failed", [])}
    seen: set[str] = set()
    for track in sorted(playlist["tracks"], key=lambda t: t["position"]):
        video_id = track["video_id"]
        if video_id in seen:
            # apply deletes every copy of an excluded id, so none is left over
            if video_id not in excluded and video_id not in out["duplicates"]:
                out["duplicates"].append(video_id)
            continue
        seen.add(video_id)
        if video_id in excluded:
            out["excluded"].append(video_id)
            continue
        measurement = store.load_measurement(video_id)
        if measurement is None:
            reason = failed.get(video_id, "not measured")
            out["unmeasured"].append({"video_id": video_id, "reason": reason})
            continue
        length = measurement.get("duration_s") or track.get("duration_s") or 0
        target = placed.get(video_id)
        parked = target == "parked" or (target is None and length > park_minutes * 60)
        out["parked" if parked else "sequenced"].append(video_id)
    return out


def _digest(obj) -> str:
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def code_for(playlist_id: str, order: list[str], excluded: list[str]) -> str:
    return _digest({"playlist_id": playlist_id, "order": list(order), "removed": sorted(excluded)})[:8]


def _profiles_dir() -> Path:
    from segue.profile import profiles_dir

    return profiles_dir()


def _profile_hash(name: str) -> str | None:
    path = _profiles_dir() / f"{name}.md"
    if not path.exists():
        return None
    # read_text normalises line endings to "\n"
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def inputs(playlist_id: str, profile_names: list[str]) -> dict:
    """Hashes of everything a proposal was built from. A missing profile hashes as None."""
    playlist = store.load_playlist(playlist_id)
    chapters_path = store.playlist_dir(playlist_id) / "chapters.json"
    rulings_path = store.playlist_dir(playlist_id) / "rulings.json"
    rulings = store.read_json(rulings_path)["rulings"] if rulings_path.exists() else []
    measurements = {}
    for track in playlist["tracks"]:
        measurement = store.load_measurement(track["video_id"])
        if measurement is not None:
            # Only what chapters and order read: renaming a track must not stale a proposal.
            # Tags are included because a chapter's profile is picked from them.
            measurements[track["video_id"]] = {k: measurement.get(k) for k in _ORDER_KEYS}
    return {
        "playlist": _digest([[t["video_id"], t["duration_s"]] for t in playlist["tracks"]]),
        "chapters": _digest(store.read_json(chapters_path) if chapters_path.exists() else None),
        "rulings": _digest(rulings),
        "measurements": _digest(measurements),
        "profiles": {name: _profile_hash(name) for name in sorted(set(profile_names))},
        "park_over_minutes": config.load()["order"]["park_over_minutes"],
    }


def load(playlist_id: str) -> dict:
    path = store.playlist_dir(playlist_id) / "proposal.json"
    if not path.exists():
        raise SystemExit(f"segue: there is no proposal for {playlist_id}; run `segue order` first")
    return store.read_json(path)


def is_stale(proposal: dict) -> list[str]:
    """Names of the inputs that changed; a profile is named "profile:<name>"."""
    old = proposal["inputs"]
    new = inputs(proposal["playlist_id"], list(old["profiles"]))
    changed = [k for k in new if k != "profiles" and old.get(k) != new[k]]
    changed += [f"profile:{n}" for n, h in new["profiles"].items() if old["profiles"][n] != h]
    return changed
