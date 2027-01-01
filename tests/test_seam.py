import math

import numpy as np
import pytest

from segue import profile, seam

DEFAULT = profile.parse("default", "```toml\n```\n")


def window(**changes) -> dict:
    return {"key": "C major", "key_margin": 0.2, "tempo_bpm": 100.0, "pulse": 2.0,
            "loudness_db": -20.0, "brightness_hz": 1000.0} | changes


def track(fingerprint=None, intro=None, outro=None, video_id="t") -> dict:
    return {"video_id": video_id, "whole": window(), "intro": window(**(intro or {})),
            "outro": window(**(outro or {})), "fingerprint": fingerprint, "duration_s": 200}


@pytest.mark.parametrize("key, code", [
    ("C major", (8, "B")), ("A minor", (8, "A")), ("C# minor", (12, "A")),
    ("Db major", (3, "B")), ("G major", (9, "B")), ("G# minor", (1, "A")),
])
def test_camelot(key, code):
    assert seam.camelot(key) == code


def test_camelot_rejects_other_text():
    assert seam.camelot("H major") is None and seam.camelot("C dorian") is None


def test_key_term():
    term = seam.seam(track(outro={"key": "C# minor"}), track(intro={"key": "G# minor"}),
                     DEFAULT, 1.0)["terms"]["key"]
    assert (term["d"], term["a"], term["b"]) == (0.15, "C# minor (12A)", "G# minor (1A)")
    relative = seam.seam(track(), track(intro={"key": "A minor"}), DEFAULT, 1.0)
    assert relative["terms"]["key"]["d"] == 0.10


@pytest.mark.parametrize("first, second, fold", [(60.0, 120.0, -1), (120.0, 60.0, 1)])
def test_half_and_double_time(first, second, fold):
    term = seam.seam(track(outro={"tempo_bpm": first}), track(intro={"tempo_bpm": second}),
                     DEFAULT, 1.0)["terms"]["tempo"]
    assert term["d"] == pytest.approx(0.15) and term["fold"] == fold


def test_skipped_terms_give_weighted_mean():
    a = track(outro={"key_margin": 0.0, "pulse": 0.1})
    b = track(intro={"loudness_db": -14.0, "brightness_hz": 2000.0})
    result = seam.seam(a, b, DEFAULT, 1.0)
    terms = result["terms"]
    assert terms["key"] == {"skipped": "no_clear_key"}
    assert terms["tempo"] == {"skipped": "no_clear_beat"}
    assert terms["edges"] == {"skipped": "missing"}  # no fade_s key at all
    assert terms["fingerprint"] == {"skipped": "no_fingerprint"}
    expected = (0.15 * 0.5 + 0.10 * (1 / 1.5)) / 0.25
    assert result["cost"] == pytest.approx(expected) and not result["unjudged"]
    assert sum(t.get("share", 0) for t in terms.values()) == pytest.approx(expected)


def test_silent_windows():
    quiet = {"loudness_db": -90.0}
    result = seam.seam(track(outro=quiet), track(intro={"loudness_db": -math.inf}), DEFAULT, 1.0)
    for name in ("key", "tempo", "brightness"):
        assert result["terms"][name] == {"skipped": "silent"}
    assert result["terms"]["loudness"]["d"] == 0
    assert result["terms"]["loudness"]["a"] == -60


def test_edges_and_fingerprint():
    a = track(fingerprint=[1.0, 0.0], outro={"fade_s": 20.0})
    b = track(fingerprint=[0.0, 1.0], intro={"fade_s": 2.0})
    terms = seam.seam(a, b, DEFAULT, 2.0)["terms"]
    assert terms["edges"]["d"] == pytest.approx(0.75)
    assert terms["fingerprint"]["d"] == pytest.approx(0.5)
    assert set(terms["fingerprint"]) == {"d", "share"}
    none = seam.seam(track(outro={"fade_s": None}), b, DEFAULT, 2.0)["terms"]
    assert none["edges"] == {"skipped": "missing"}


def test_zero_weight_and_unjudged():
    only_tempo = profile.parse("p", "```toml\n[weights]\nkey=0\nloudness=0\nbrightness=0\n"
                                    "edges=0\nfingerprint=0\ntuning=0\n```\n")
    result = seam.seam(track(outro={"pulse": 0.0}), track(), only_tempo, 1.0)
    assert result["cost"] == 0.5 and result["unjudged"]
    assert result["terms"]["key"] == {"skipped": "not_used"}
    assert tuple(result["terms"]) == seam.NAMES


def test_fingerprint_full():
    assert seam.fingerprint_full([track(), track([1.0, 0.0])]) == 1.0
    assert seam.fingerprint_full([track([1.0, 0.0]), track([1.0, 0.0])]) == 0.02
    assert seam.fingerprint_full([track([1.0, 0.0]), track([0.0, 1.0])]) == pytest.approx(1.0)


def synthetic(count: int) -> list[dict]:
    rng = np.random.default_rng(0)
    notes = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

    def random_window() -> dict:
        return window(key=f"{rng.choice(notes)} {rng.choice(['major', 'minor'])}",
                      key_margin=float(rng.uniform(0, 0.3)), tempo_bpm=float(rng.uniform(60, 180)),
                      pulse=float(rng.uniform(0, 3)), loudness_db=float(rng.uniform(-70, -5)),
                      brightness_hz=float(rng.uniform(20, 4000)), fade_s=float(rng.uniform(0, 12)))

    tracks = []
    for i in range(count):
        vector = rng.normal(size=512)
        tracks.append({"video_id": f"v{i:03}", "whole": random_window(), "intro": random_window(),
                       "outro": random_window(), "duration_s": 200,
                       "fingerprint": None if i % 7 == 0 else
                       (vector / np.linalg.norm(vector)).tolist()})
    return tracks


def test_matrix_matches_seam_and_stays_in_range():
    tracks = synthetic(25)
    full = seam.fingerprint_full(tracks)
    costs = seam.matrix(tracks, DEFAULT, full)
    assert costs.shape == (25, 25) and costs.min() >= 0 and costs.max() <= 1
    for i, a in enumerate(tracks):
        for j, b in enumerate(tracks):
            assert costs[i][j] == (0 if i == j else seam.seam(a, b, DEFAULT, full)["cost"])
    assert isinstance(tracks[1]["fingerprint"], list)  # input untouched


def edged(root, confidence=0.9, cents=0.0, sure=0.9, video_id="t", key_margin=0.0) -> dict:
    note = {"root": root, "root_confidence": confidence}
    return track(video_id=video_id, intro={"key_margin": key_margin},
                 outro={"key_margin": key_margin}) | {
        "analysis": {"intro": note, "outro": note},
        "tuning_cents": cents, "tuning_confidence": sure}


@pytest.mark.parametrize("second, gap, cost", [
    ("C", 0, 0.0), ("C#", 1, 0.9), ("B", 1, 0.9), ("D", 2, 0.6), ("D#", 3, 0.4), ("E", 4, 0.4),
    ("F", 5, 0.2), ("G", 5, 0.2), ("F#", 6, 1.0),
])
def test_root_intervals(second, gap, cost):
    result = seam.seam(edged("C"), edged(second), DEFAULT, 1.0)
    term = result["terms"]["root"]
    assert (term["d"], term["semitones"], term["a"], term["b"]) == (cost, gap, "C", second)
    assert result["terms"]["key"] == {"skipped": "no_clear_key"}


def test_root_takes_the_key_weight():
    terms = seam.seam(edged("C"), edged("C#"), DEFAULT, 1.0)["terms"]
    counted = {n: t for n, t in terms.items() if "d" in t}
    total = sum(DEFAULT.weights["key" if n == "root" else n] for n in counted)
    assert terms["root"]["share"] == pytest.approx(0.25 * 0.9 / total)


def test_root_only_when_key_is_unusable_and_both_roots_are_confident():
    clear = seam.seam(edged("C", key_margin=0.2), edged("C#", key_margin=0.2), DEFAULT, 1.0)
    assert clear["terms"]["root"] == {"skipped": "key_used"}
    unsure = seam.seam(edged("C"), edged("C#", confidence=0.4), DEFAULT, 1.0)
    assert unsure["terms"]["root"] == {"skipped": "no_clear_root"}
    silent = seam.seam(track(outro={"loudness_db": -90.0}), edged("C"), DEFAULT, 1.0)
    assert silent["terms"]["root"] == {"skipped": "silent"}
    # A's outro and B's intro are what count, not the other edges
    a = edged("C") | {"analysis": {"outro": {"root": "C", "root_confidence": 0.9}}}
    b = edged("C") | {"analysis": {"intro": {"root": "F#", "root_confidence": 0.5}}}
    assert seam.seam(a, b, DEFAULT, 1.0)["terms"]["root"]["d"] == 1.0


@pytest.mark.parametrize("first, second, apart", [(49, -49, 2), (0, 45, 45), (-10, 10, 20)])
def test_tuning_folds_at_a_semitone(first, second, apart):
    term = seam.seam(edged("C", cents=first), edged("C", cents=second), DEFAULT, 1.0)["terms"]["tuning"]
    assert term["cents"] == apart
    assert term["d"] == pytest.approx(min(1, apart / 40))


def test_tuning_and_root_skip_reasons():
    unsure = seam.seam(edged("C"), edged("C", sure=0.2), DEFAULT, 1.0)["terms"]
    assert unsure["tuning"] == {"skipped": "unsure_tuning"}
    old = seam.seam(track(outro={"key_margin": 0.0}), track(), DEFAULT, 1.0)
    assert old["terms"]["root"] == old["terms"]["tuning"] == {"skipped": "missing"}
    assert 0 <= old["cost"] <= 1
    off = profile.parse("p", "```toml\n[weights]\nkey = 0\ntuning = 0\n```\n")
    terms = seam.seam(edged("C"), edged("C#"), off, 1.0)["terms"]
    assert terms["root"] == terms["tuning"] == {"skipped": "not_used"}
