import subprocess
import wave

import numpy as np
import pytest

from segue import audio, cli, store
from segue.stages import measure

SR = 22050


def make_wav(path, seconds, freq=440.0, clicks=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(seconds * SR)) / SR
    y = 0.3 * np.sin(2 * np.pi * freq * t)
    if clicks:
        y[:: SR // 2] = 0.9
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes((y * 32767).astype("<i2").tobytes())


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(measure, "_fill_fingerprints", lambda ids: 0)
    return tmp_path


def playlist(*ids):
    tracks = [{"video_id": i, "title": i, "channel": "c", "duration_s": 5, "position": n}
              for n, i in enumerate(ids)]
    store.write_json(store.playlist_file("p"), {"playlist_id": "p", "tracks": tracks})


def test_decode_reads_only_the_window(tmp_path):
    path = tmp_path / "a.wav"
    make_wav(path, 6)
    assert audio.duration_of(path) == pytest.approx(6, abs=0.05)
    assert len(audio.decode(path, start=2, duration=1.5)) == pytest.approx(1.5 * SR, abs=50)
    assert audio.decode(path).dtype == np.float32


def test_decode_error(tmp_path):
    (tmp_path / "bad.webm").write_bytes(b"nonsense")
    with pytest.raises(RuntimeError):
        audio.decode(tmp_path / "bad.webm")


def test_measure_writes_tracks_and_skips(home, capsys):
    playlist("good", "short", "bad", "absent")
    make_wav(store.audio_dir() / "good.wav", 8, clicks=True)
    make_wav(store.audio_dir() / "short.wav", 0.2)
    (store.audio_dir() / "bad.webm").write_bytes(b"nonsense")

    assert cli.main(["measure", "p"]) == 0
    out = capsys.readouterr().out
    assert "measured 2" in out and "failed 1" in out and "missing audio 1" in out

    result = store.load_measurement("good")
    assert result["duration_s"] == pytest.approx(8, abs=0.05)
    assert result["sampled"] is False and result["fingerprint"] is None
    for part in ("whole", "intro", "outro"):
        assert set(result[part]) == {"key", "key_margin", "tempo_bpm", "pulse",
                                     "loudness_db", "brightness_hz", "fade_s"}
    assert result["whole"]["fade_s"] is None
    assert result["intro"]["fade_s"] is not None and result["outro"]["fade_s"] is not None
    assert store.load_measurement("short") is not None
    assert store.load_measurement("bad") is None

    assert cli.main(["measure", "p"]) == 0
    assert "already measured 2" in capsys.readouterr().out
    assert cli.main(["measure", "p", "--force", "--only", "short"]) == 0
    assert "measured 1," in capsys.readouterr().out


def test_limit(home):
    playlist("one", "two")
    make_wav(store.audio_dir() / "one.wav", 2)
    make_wav(store.audio_dir() / "two.wav", 2)
    cli.main(["measure", "p", "--limit", "1"])
    assert store.load_measurement("one") and store.load_measurement("two") is None


def test_long_track_is_never_decoded_whole(tmp_path, monkeypatch):
    path = tmp_path / "long.wav"
    make_wav(path, 200)
    calls = []
    real = audio.decode

    def spy(p, sr=SR, start=None, duration=None):
        calls.append((start, duration))
        return real(p, sr, start, duration)

    monkeypatch.setattr(audio, "decode", spy)
    result = measure.measure_file("long", path, edge_seconds=5, park_seconds=100)
    assert result["sampled"] is True
    assert result["duration_s"] == pytest.approx(200, abs=0.05)
    assert [d for _, d in calls] == [60, 60, 60, 60, 60]
    assert [round(s) for s, _ in calls] == [0, 140, 50, 100, 140]


def hits(seconds, times):
    rng = np.random.default_rng(0)
    y = np.zeros(int(seconds * SR), np.float32)
    burst = np.exp(-np.arange(2000) / 300) * rng.standard_normal(2000) * 0.8
    for at in times:
        y[int(at * SR):int(at * SR) + 2000] += burst.astype(np.float32)
    return y


def tone(seconds, freq=220.0):
    return (0.2 * np.sin(2 * np.pi * freq * np.arange(int(seconds * SR)) / SR)).astype(np.float32)


@pytest.mark.parametrize("bpm", [60, 90, 120, 174])
def test_pulse_is_high_for_a_steady_beat(bpm):
    assert measure.window(hits(20, np.arange(0, 19.8, 60 / bpm))).pulse > 0.8


def test_pulse_is_low_without_a_beat():
    drone = tone(20) + tone(20, 330.7)
    assert measure.window(drone).pulse < 0.3
    assert measure.window(tone(20, 440)).pulse < 0.3
    assert measure.window(hits(20, (3, 8.7, 15.2))).pulse < 0.3


def test_fade_times():
    ramp = np.linspace(0, 1, 8 * SR, dtype=np.float32)
    rising = np.concatenate([tone(8) * ramp, tone(12)])
    # within 6 dB of full level is half amplitude: halfway up the ramp
    assert measure.window(rising, "intro").fade_s == pytest.approx(4, abs=0.4)
    assert measure.window(rising[::-1].copy(), "outro").fade_s == pytest.approx(4, abs=0.4)
    assert measure.window(rising, "outro").fade_s == pytest.approx(0, abs=0.4)
    late = np.concatenate([np.zeros(5 * SR, np.float32), tone(15)])
    assert measure.window(late, "intro").fade_s == pytest.approx(5, abs=0.4)
    assert measure.window(np.zeros(20 * SR, np.float32), "intro").fade_s is None
    assert measure.window(rising).fade_s is None


@pytest.mark.parametrize("flags", [["--only=-a_1,two"], ["--only", "two", "--only=-a_1"]])
def test_only_accepts_ids_starting_with_a_dash(home, capsys, flags):
    playlist("-a_1", "two", "three")
    assert cli.main(["measure", "p", *flags]) == 0
    captured = capsys.readouterr()
    assert "missing audio 2" in captured.out and "not in this playlist" not in captured.err


@pytest.mark.parametrize("content", [b"", b'{"video_id": "one", ', b"\xff"])
def test_corrupt_track_file_is_measured_again(home, capsys, content):
    playlist("one")
    make_wav(store.audio_dir() / "one.wav", 2)
    store.track_file("one").parent.mkdir(parents=True)
    store.track_file("one").write_bytes(content)
    assert cli.main(["measure", "p"]) == 0
    assert "measured 1, already measured 0" in capsys.readouterr().out
    assert store.load_measurement("one")["video_id"] == "one"


def test_force_keeps_other_stages_keys_and_writes_summaries(home):
    playlist("one")
    make_wav(store.audio_dir() / "one.wav", 2)
    store.update_track("one", {"artist": "A", "tags": ["calm"]})
    assert store.load_measurement("one") is None
    for flags in ([], ["--force"]):
        assert cli.main(["measure", "p", *flags]) == 0
        record = store.load_measurement("one")
        assert record["artist"] == "A" and record["tags"] == ["calm"]
        assert record["key"] == record["whole"]["key"] and record["camelot"][-1] in "AB"
        assert record["tempo_dependable"] is (record["whole"]["pulse"] >= 0.6)


def test_summaries_are_backfilled_without_decoding(home, monkeypatch):
    playlist("one")
    whole = {"key": "C# minor", "key_margin": 0.05, "tempo_bpm": 90.0, "pulse": 0.1,
             "loudness_db": -20.0, "brightness_hz": 900.0}
    store.update_track("one", {"whole": whole})
    monkeypatch.setattr(audio, "decode", None)
    assert cli.main(["measure", "p"]) == 0
    record = store.load_track("one")
    assert (record["camelot"], record["key_dependable"], record["tempo_dependable"]) == ("12A", True, False)
