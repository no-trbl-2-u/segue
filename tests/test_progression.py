import re

import pytest

from segue import cli, rulings, store

from test_order import PID, build_world, dirs, result, run  # noqa: F401  (dirs is a fixture)


def page():
    return (store.playlist_dir(PID) / "progression.html").read_bytes()


def world(dirs):
    ids = build_world(dirs, n=8, chapters=2, long=("t007",))
    for i, v in enumerate(ids):
        store.update_track(v, {
            "artist": "Nobody", "title": f"Invented <{v}> é",
            "key": "C major", "camelot": "8B", "key_dependable": i % 2 == 0,
            "tempo_bpm": 90.0, "tempo_dependable": i == 0,
            "loudness_db": -20.0 - i, "brightness_hz": 500.0 + 100 * i,
            "root": "C", "root_confidence": 0.9, "mode": "dorian", "mode_dependable": True,
            "tuning_cents": 10.0, "tuning_confidence": 0.8,
            "tags": ["dark", "mine", "uploader-word"],
            "tag_sources": {"measured": ["dark"], "owner": ["mine"], "source": ["uploader-word"]},
        })
    run()
    return ids


def test_page_contents(dirs, capsys):
    ids = world(dirs)
    capsys.readouterr()
    assert cli.main(["progression", PID]) == 0
    assert "progression.html" in capsys.readouterr().out
    raw = page()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    for v in ids:
        assert f"Nobody - Invented &lt;{v}&gt; é" in text
        assert f"<{v}>" not in text
    assert len(re.findall(r'<rect class="seam[ "]', text)) == len(result()["seams"]) == 7
    assert not re.search(r"https?://", text)
    assert "uploader-word" not in text
    assert '<span>mine</span>' in text
    assert "Parked long tracks" in text
    assert result()["code"] in text
    assert "\u2014" not in text


def test_stale_proposal_is_refused(dirs):
    world(dirs)
    rulings.save(PID, {"rulings": [{"id": "r1", "type": "before", "tracks": ["t000", "t001"]}]})
    with pytest.raises(SystemExit, match="run `segue order` again"):
        cli.main(["progression", PID])
    assert not (store.playlist_dir(PID) / "progression.html").exists()
