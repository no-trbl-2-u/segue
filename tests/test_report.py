import pytest

from segue import cli, rulings, store
from segue.stages import report

from test_order import PID, build_world, dirs, result, run  # noqa: F401  (dirs is a fixture)


def seam(**terms):
    return {"unjudged": False, "terms": {k: {"share": 0.1, **v} for k, v in terms.items()}}


@pytest.mark.parametrize("terms, text", [
    ({"loudness": {"d": 0.7, "a": -28.0, "b": -20.0}}, "A ends quiet and B starts much louder (8 dB)"),
    ({"loudness": {"d": 0.3, "a": -20.0, "b": -24.0}}, "A ends loud and B starts somewhat quieter (4 dB)"),
    ({"brightness": {"d": 0.6, "a": 300.0, "b": 900.0}}, "A ends dark and B opens much brighter"),
    ({"brightness": {"d": 0.6, "a": 900.0, "b": 300.0}}, "A ends bright and B opens much darker"),
    ({"edges": {"d": 0.6, "a": 7.0, "b": 1.0}}, "A fades away slowly but B starts abruptly"),
    ({"edges": {"d": 0.6, "a": 1.0, "b": 7.0}}, "A stops abruptly but B takes a while to build"),
    ({"key": {"d": 0.85, "a": "C# minor (12A)", "b": "G major (9B)"}},
     "their keys clash (C# minor into G major)"),
    ({"key": {"d": 0.4, "a": "C major (8B)", "b": "D major (10B)"}},
     "their keys are only loosely related (C major into D major)"),
    ({"tempo": {"d": 0.9, "a": 92.0, "b": 118.0}}, "the speed changes (92 to 118 beats per minute)"),
    ({"fingerprint": {"d": 0.5}}, "they have a different overall texture and mood"),
])
def test_reason_phrases(terms, text):
    assert report.reason(seam(**terms)) == text


def test_reason_picks_two_largest_and_uses_titles():
    record = {"unjudged": False, "terms": {
        "fingerprint": {"d": 0.9, "share": 0.3},
        "tempo": {"d": 0.3, "share": 0.1, "a": 90.0, "b": 100.0},
        "edges": {"d": 0.4, "share": 0.2, "a": 5.0, "b": 1.0},
        "key": {"skipped": "no_clear_key"}}}
    assert report.reason(record, "One", "Two") == (
        "they have a different overall texture and mood; One fades away slowly but Two starts abruptly")
    assert report.reason({"unjudged": True, "terms": {}}) == "Nothing could be compared here."
    small = seam(fingerprint={"d": 0.1})
    assert report.reason(small) == "they have a different overall texture and mood"


def test_report_contents(dirs, capsys):
    build_world(dirs, long=("t003",), unmeasured=("t005",), duplicate=True)
    run("--rule", "exclude:t001", "--said", "not that one")
    capsys.readouterr()
    assert cli.main(["report", PID, "--weakest", "3"]) == 0
    out = capsys.readouterr().out
    assert result()["code"] in out and "report.md" in out
    raw = (store.playlist_dir(PID) / "report.md").read_bytes()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    for heading in ("Summary", "Chapters", "The order", "Weakest seams", "What could not be measured",
                    "Your rulings", "Proposal code"):
        assert f"## {heading}" in text
    assert "Song t000 \\| é" in text
    assert "not that one" in text and "will be removed from the playlist" in text
    assert "extra copy, left at the end" in text
    assert "not measured" in text and "private" in text
    weakest = text.split("## Weakest seams")[1].split("## ")[0]
    assert weakest.count("\n| ") == 5  # header, divider and three seams


def test_hand_edited_ruling_makes_report_refuse(dirs):
    build_world(dirs)
    run("--rule", "before:t000,t002", "--said", "keep")
    assert cli.main(["report", PID]) == 0
    data = rulings.load(PID)
    data["rulings"][0]["tracks"] = ["t000", "t004"]
    rulings.save(PID, data)
    with pytest.raises(SystemExit, match="run `segue order` again"):
        cli.main(["report", PID])
    run()
    assert cli.main(["report", PID]) == 0


def test_report_lists_additions_and_all_excluded_copies(dirs):
    build_world(dirs, duplicate=True)
    playlist = store.load_playlist(PID)
    next(t for t in playlist["tracks"] if t["video_id"] == "t002")["added"] = True
    store.write_json(store.playlist_file(PID), playlist)
    run("--rule", "exclude:t000,t001", "--said", "out")
    assert cli.main(["report", PID]) == 0
    text = (store.playlist_dir(PID) / "report.md").read_text(encoding="utf-8")
    assert "all 2 copies will be removed from the playlist" in text
    assert "extra copy" not in text
    assert "Song t001 \\| é: will be removed from the playlist" in text
    assert "Song t002 \\| é: will be added to the playlist" in text
    assert "exactly this order, these additions and these removals" in text


@pytest.mark.parametrize("terms, text", [
    ({"root": {"d": 0.9, "a": "C", "b": "C#", "semitones": 1}},
     "both are held tones a semitone apart (C into C#)"),
    ({"tuning": {"d": 1.0, "a": 0.0, "b": 45.0, "cents": 45.0}},
     "B is tuned about 45 cents (hundredths of a semitone) away from A"),
])
def test_new_reason_phrases(terms, text):
    assert report.reason(seam(**terms)) == text


def test_chapters_table_shows_profile_and_tags(dirs):
    build_world(dirs, dependable=False)
    for i in range(20):
        store.update_track(f"t{i:03d}", {
            "analysis": {e: {"root": "C", "root_confidence": 0.9} for e in ("intro", "outro")}})
    chapters = store.playlist_dir(PID) / "chapters.json"
    data = store.read_json(chapters)
    data["chapters"][0]["distinctive_tags"] = ["dark", "beatless"]
    store.write_json(chapters, data)
    run()
    assert cli.main(["report", PID]) == 0
    text = (store.playlist_dir(PID) / "report.md").read_text(encoding="utf-8")
    assert "Stands out for |" in text and "| default | dark, beatless |" in text
    assert "root notes (the note each passage rests on) were compared" in text
