import wave

import numpy as np
import pytest

from segue import analysis, cli, store
from segue.stages import measure
from test_measure import make_wav, playlist, home  # noqa: F401  (home is a fixture)

SR = 22050


def hz(midi):
    return 440 * 2 ** ((midi - 69) / 12)


def sine(midi, seconds, level=0.2, cents=0.0):
    t = np.arange(int(seconds * SR)) / SR
    return (level * np.sin(2 * np.pi * hz(midi + cents / 100) * t)).astype(np.float32)


def run(y):
    return analysis.analyse(y, SR, y[: 5 * SR], y[-5 * SR:])


def write_wav(path, y):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes((y * 32767).astype("<i2").tobytes())


def scale_over_drone(drone, notes):
    melody = np.concatenate([sine(n, 1.5) for n in notes * 2])
    return melody + sine(drone, len(melody) / SR, 0.25)


D, A = 38, 45  # D2, A2
D_DORIAN = (62, 64, 65, 67, 69, 71, 72)
C_MAJOR = (60, 62, 64, 65, 67, 69, 71)


def test_bare_fifth_has_a_root_but_no_mode():
    result = run(sine(D, 12) + sine(A, 12))
    assert result["root"] == "D" and result["root_confidence"] > 0.8
    assert result["pitch_classes_active"] == 2 and result["mode_dependable"] is False
    assert result["intro"]["root"] == result["outro"]["root"] == "D"
    assert set(result["intro"]) == set(analysis.EDGE_KEYS)


@pytest.mark.parametrize("drone, notes, root, mode", [
    (D, D_DORIAN, "D", "dorian"),
    (A, D_DORIAN, "A", "aeolian"),
    (36, C_MAJOR, "C", "ionian"),
    (41, C_MAJOR, "F", "lydian"),
])
def test_the_root_decides_between_relative_modes(drone, notes, root, mode):
    result = run(scale_over_drone(drone, notes))
    assert (result["root"], result["mode"]) == (root, mode)
    assert result["mode_dependable"] is True and result["scale_fit"] > 0.95
    assert sum(result["chroma"]) == pytest.approx(1, abs=0.001)


def test_every_mode_is_found_from_its_own_notes():
    for name, (scale, _) in analysis.MODES.items():
        chroma = np.zeros(12)
        chroma[list(scale)] = 0.1
        chroma[0] = 0.4
        assert analysis.fit_mode(chroma, 0)[0] == name


@pytest.mark.parametrize("cents", [30, -30])
def test_detuning_is_reported_and_corrected(cents):
    result = run(sine(62, 12, cents=cents) + sine(69, 12, cents=cents))
    assert result["tuning_cents"] == pytest.approx(cents, abs=4)
    assert result["root"] == "D"


def test_tuning_confidence():
    clean = run(sine(62, 12, cents=30) + sine(69, 12, cents=30))
    assert clean["tuning_confidence"] > 0.9
    noise = (0.2 * np.random.default_rng(0).standard_normal(12 * SR)).astype(np.float32)
    assert run(noise)["tuning_confidence"] < 0.1
    smear = sum(sine(midi, 12, 0.01) for midi in np.random.default_rng(1).uniform(57, 93, 60))
    result = run(smear)
    assert result["tuning_confidence"] < analysis.TUNING_TRUSTED
    assert result["mode_dependable"] is False


def test_an_untrusted_offset_between_two_notes_leaves_the_root_doubtful(monkeypatch):
    monkeypatch.setattr(analysis, "_tuning", lambda magnitude, sr: (0.5, 0.0))
    between = run(sine(62, 12, cents=50))
    assert between["root_confidence"] < analysis.DEPENDABLE_ROOT
    assert run(sine(62, 12))["root_confidence"] > 0.8


def test_noise_is_flat_and_has_no_mode():
    y = (0.2 * np.random.default_rng(0).standard_normal(12 * SR)).astype(np.float32)
    result = run(y)
    assert result["flatness"] > 0.4 and result["harmonic_share"] < 0.2
    assert result["mode_dependable"] is False and result["tuning_cents"] is None
    tone = run(sine(D, 12))
    assert tone["flatness"] < 0.01 and tone["harmonic_share"] > 0.9


def test_silence_gives_nulls():
    result = run(np.zeros(12 * SR, np.float32))
    assert result["root"] is None and result["mode"] is None and result["mfcc"] is None
    assert result["mode_dependable"] is False and result["intro"]["chroma"] is None
    assert result["silence_start_s"] == 12
    assert analysis.analyse(np.zeros(10, np.float32), SR, np.zeros(0), np.zeros(0))["root"] is None


def test_position_measures():
    y = np.concatenate([np.zeros(3 * SR, np.float32), sine(D, 10, 0.05), sine(D, 5, 0.5),
                        np.zeros(2 * SR, np.float32)])
    result = run(y)
    assert result["silence_start_s"] == pytest.approx(3, abs=0.2)
    assert result["silence_end_s"] == pytest.approx(2, abs=0.2)
    assert len(result["loudness_curve"]) == 20 and result["loudest_at"] == pytest.approx(0.775, abs=0.07)
    assert result["dynamic_range_db"] == pytest.approx(20, abs=2)
    sampled = analysis.analyse(y, SR, y[: 5 * SR], y[-5 * SR:], sampled=True)
    assert sampled["loudness_curve"] is None and sampled["loudest_at"] is None
    assert sampled["silence_start_s"] == pytest.approx(3, abs=0.2)


def test_harmony_changes_and_beats():
    still = run(sine(D, 24) + sine(A, 24))
    assert still["chord_change_rate"] == 0 and still["harmonic_stability"] == 1
    assert still["onset_rate"] == 0 and still["tempo_candidates"] == []
    changing = run(np.concatenate([sine(n, 4) for n in (62, 63, 62, 63, 62, 63)]))
    assert changing["chord_change_rate"] > 8
    clicks = np.zeros(24 * SR, np.float32)
    clicks[:: SR // 2] = 0.9
    beat = run(clicks)
    assert beat["onset_rate"] == pytest.approx(2, abs=0.2) and beat["tempo_stability"] > 0.9
    assert any(abs(c["bpm"] - 120) < 4 for c in beat["tempo_candidates"])


def test_upgrade_adds_analysis_and_leaves_the_rest(home, capsys):  # noqa: F811
    playlist("one")
    make_wav(store.audio_dir() / "one.wav", 6)
    cli.main(["measure", "p"])
    record = store.load_track("one")
    first = record["analysis"]
    assert record["analysis_version"] == analysis.VERSION and record["root"] == "A"
    assert first["file"]["codec"] == "pcm_s16le" and first["file"]["channels"] == 1
    assert first["stereo_width"] == 0

    for key in ("analysis", "analysis_version", *measure.ANALYSIS_SUMMARY):
        del record[key]
    record.update(artist="A", tags=["calm"], fingerprint=[0.25], whole={**record["whole"], "tempo_bpm": 1.0})
    store.write_json(store.track_file("one"), record)
    capsys.readouterr()
    assert cli.main(["measure", "p"]) == 0
    assert "analysis added 1" in capsys.readouterr().out
    upgraded = store.load_track("one")
    for key in ("whole", "intro", "outro", "fingerprint", "artist", "tags", "measured_at"):
        assert store.json.dumps(upgraded[key]) == store.json.dumps(record[key])
    assert upgraded["analysis"] == first  # deterministic
    before = store.track_file("one").read_bytes()
    assert cli.main(["measure", "p"]) == 0
    assert "already measured 1" in capsys.readouterr().out
    assert store.track_file("one").read_bytes() == before


@pytest.mark.parametrize("park_seconds", [1000, 10])
def test_edge_windows_skip_silence(tmp_path, park_seconds):
    sound, quiet = sine(62, 30), np.zeros(8 * SR, np.float32)
    results = {}
    for name, y in (("plain", sound), ("padded", np.concatenate([quiet, sound, quiet]))):
        write_wav(tmp_path / f"{name}.wav", y)
        results[name] = measure.measure_file(name, tmp_path / f"{name}.wav", 5, park_seconds)
    plain, padded = results["plain"], results["padded"]
    for part in ("intro", "outro"):
        assert padded[part]["loudness_db"] == pytest.approx(plain[part]["loudness_db"], abs=0.5)
        assert padded[part]["fade_s"] < 0.5
        assert padded["analysis"][part]["root"] == "D"
    assert padded["analysis"]["silence_start_s"] == pytest.approx(8, abs=0.1)
    assert padded["analysis"]["silence_end_s"] == pytest.approx(8, abs=0.1)


@pytest.mark.parametrize("y", [np.zeros(12 * SR, np.float32), np.zeros(0, np.float32),
                               np.zeros(100, np.float32),
                               np.concatenate([np.zeros(9 * SR), sine(62, 0.05), np.zeros(9 * SR)])])
def test_sound_window_edge_cases(y):
    for edge in ("intro", "outro"):
        cut = analysis.sound_window(y.astype(np.float32), SR, 5, edge)
        assert len(cut) <= 5 * SR and (len(cut) > 0) == (len(y) > 0)


def test_records_from_before_the_trim_are_measured_again_but_keep_the_fingerprint(home, capsys):  # noqa: F811
    playlist("one")
    make_wav(store.audio_dir() / "one.wav", 6)
    store.update_track("one", {"artist": "A", "tags": ["calm"], "fingerprint": [0.25, 0.5],
                               "analysis_version": analysis.VERSION,
                               "whole": {"stale": True}, "outro": {"stale": True}})
    before = store.load_track("one")
    assert cli.main(["measure", "p"]) == 0
    assert "measured 1," in capsys.readouterr().out
    after = store.load_track("one")
    assert after["measure_version"] == measure.MEASURE_VERSION and "stale" not in after["outro"]
    for key in ("fingerprint", "artist", "tags"):
        assert store.json.dumps(after[key]) == store.json.dumps(before[key])
