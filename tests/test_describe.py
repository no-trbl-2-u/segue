import json

import pytest

from segue import cli, store
from segue.stages import describe


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path))
    tracks = [{"video_id": i, "duration_s": d} for i, d in (("a", 200), ("b", 300), ("c", 2000))]
    store.write_json(store.playlist_file("p"), {"playlist_id": "p", "title": "Test", "tracks": tracks})


def measurement(video_id, key_margin, pulse, tempo=100.0):
    whole = {"key": "A minor", "key_margin": key_margin, "tempo_bpm": tempo, "pulse": pulse,
             "loudness_db": -20.0, "brightness_hz": 900.0}
    store.write_json(store.track_file(video_id), {"video_id": video_id, "whole": whole, "duration_s": 200})


def test_summary(capsys):
    measurement("a", describe.KEY_MARGIN_DEPENDABLE, describe.PULSE_DEPENDABLE)
    measurement("b", 0.0, 0.0)
    assert cli.main(["describe", "p", "--json"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert (s["tracks"], s["measured"], s["missing"], s["over_park_threshold"]) == (3, 2, 1, 1)
    assert s["dependable_key"] == 1 and s["common_keys"] == {"A minor": 1}
    assert s["dependable_tempo"] == 1 and s["tempo_bins"] == {"100-120": 1}
    assert cli.main(["describe", "p"]) == 0
    assert "1 of 2 (50%)" in capsys.readouterr().out


def test_nothing_measured(capsys):
    assert cli.main(["describe", "p"]) == 0
    assert "Nothing is measured yet" in capsys.readouterr().out


def test_corrupt_or_partial_track_files_and_odd_titles(capsys):
    measurement("a", 1.0, 1.0)
    store.track_file("b").write_text('{"video_id": ', encoding="utf-8")
    store.write_json(store.track_file("c"), {"video_id": "c"})
    playlist = store.load_playlist("p")
    store.write_json(store.playlist_file("p"), {**playlist, "title": "\u65e5\u672c"})
    assert cli.main(["describe", "p"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("??: 3 tracks, 1 measured, 2 not measured.")
    assert cli.main(["describe", "p", "--json"]) == 0
    out = capsys.readouterr().out
    assert out.isascii() and json.loads(out)["title"] == "\u65e5\u672c"
