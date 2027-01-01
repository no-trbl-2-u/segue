import numpy as np
import pytest

from segue import audio, fingerprint, store


def test_window_starts():
    assert fingerprint._starts(8) == [0.0]
    assert fingerprint._starts(100) == [0.0, 25.0, 50.0, 75.0, 90.0]
    assert fingerprint._starts(20) == [0.0, 5.0, 10.0, 10.0, 10.0]


def test_embed_track_averages_and_normalises(monkeypatch):
    calls = []

    def decode(path, sr, start, duration):
        calls.append((sr, start, duration))
        return np.full(4, start, dtype=np.float32)

    def embed(wav):
        return np.eye(512, dtype=np.float32)[0 if wav[0] < 50 else 1]

    monkeypatch.setattr(audio, "decode", decode)
    monkeypatch.setattr(fingerprint, "embed_audio", embed)
    result = fingerprint.embed_track("x.webm", 100)

    assert calls == [(48000, s, 10.0) for s in (0.0, 25.0, 50.0, 75.0, 90.0)]
    assert len(result) == 512
    # two windows point one way, three the other
    assert result[0] == pytest.approx(2 / 13**0.5, abs=1e-5)
    assert result[1] == pytest.approx(3 / 13**0.5, abs=1e-5)


def test_embed_track_with_no_audio_fails(monkeypatch):
    monkeypatch.setattr(audio, "decode", lambda *a, **k: np.zeros(0, dtype=np.float32))
    with pytest.raises(ValueError):
        fingerprint.embed_track("x.webm", 5)


def test_fill(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SEGUE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path / "data"))
    store.audio_dir().mkdir(parents=True)
    for video_id in ("new", "done", "bad", "unmeasured"):
        (store.audio_dir() / f"{video_id}.webm").write_bytes(b"")
    store.write_json(store.track_file("new"), {"video_id": "new", "fingerprint": None})
    store.write_json(store.track_file("done"), {"video_id": "done", "fingerprint": [1.0]})
    store.write_json(store.track_file("bad"), {"video_id": "bad", "fingerprint": None})
    store.write_json(store.track_file("uncached"), {"video_id": "uncached", "fingerprint": None})

    def embed_track(path, duration_s):
        if path.stem == "bad":
            raise RuntimeError("broken file")
        return [0.5]

    monkeypatch.setattr(audio, "duration_of", lambda path: 100.0)
    monkeypatch.setattr(fingerprint, "embed_track", embed_track)
    store.update_track("new", {"artist": "A", "tags": ["calm"]})
    ids = ["new", "done", "bad", "unmeasured", "uncached"]

    assert fingerprint.fill(ids) == 1
    assert store.load_measurement("new")["fingerprint"] == [0.5]
    assert store.load_measurement("new")["tags"] == ["calm"]
    assert store.load_measurement("done")["fingerprint"] == [1.0]
    assert store.load_measurement("bad")["fingerprint"] is None
    assert store.load_measurement("unmeasured") is None
    assert "bad failed: broken file" in capsys.readouterr().err

    assert fingerprint.fill(["done"], force=True) == 1
    assert store.load_measurement("done")["fingerprint"] == [0.5]
