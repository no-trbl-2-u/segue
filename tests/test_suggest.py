"""Suggest tests. Search, the ingest and measure commands and fingerprints are faked."""

import json

import pytest

from segue import cli, store
from segue.stages import ingest

X, Y, Z = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]


def measure(video_id, fingerprint):
    store.write_json(store.track_file(video_id), {"video_id": video_id, "fingerprint": fingerprint})


def cache(video_id):
    store.audio_dir().mkdir(parents=True, exist_ok=True)
    (store.audio_dir() / f"{video_id}.opus").write_bytes(b"x")


def entry(video_id, duration=100, title=None):
    return {"id": video_id, "title": title or f"Title {video_id}", "channel": "C", "duration": duration}


@pytest.fixture(autouse=True)
def playlist(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path / "data"))
    tracks = [{"video_id": v, "title": f"Own {v}", "channel": "C", "duration_s": 100, "position": i}
              for i, v in enumerate(["a", "b", "c"])]
    store.write_json(store.playlist_file("mine"), {"playlist_id": "mine", "tracks": tracks, "failed": []})
    for video_id, fingerprint in (("a", X), ("b", X), ("c", Y)):
        measure(video_id, fingerprint)


class Fake:
    """Stands in for yt-dlp search and for `segue ingest` / `segue measure`."""

    def __init__(self, monkeypatch, entries, prints, undownloadable=()):
        self.entries, self.prints, self.undownloadable = entries, prints, set(undownloadable)
        self.searches, self.commands = [], []
        real = cli.main

        def main(argv=None):
            if argv[0] == "suggest":
                return real(argv)
            self.commands.append(argv)
            if argv[0] == "ingest":
                for url in argv[3:]:
                    video_id = url.split("v=")[1]
                    if video_id not in self.undownloadable:
                        cache(video_id)
                        if video_id in self.prints:
                            measure(video_id, self.prints[video_id])
            return 0

        def info(url, *flags):
            self.searches.append((url, flags))
            return {"entries": self.entries}, ""

        monkeypatch.setattr(cli, "main", main)
        monkeypatch.setattr(ingest, "_info", info)


def candidates():
    path = store.playlist_dir("mine") / "candidates.json"
    return {c["video_id"]: c for c in json.loads(path.read_text(encoding="utf-8"))["candidates"]}


def test_search_filters_measures_and_ranks(monkeypatch, capsys):
    entries = [entry("a"), entry("near", title="Caf\u00e9"), entry("far"), entry("short", 29),
               entry("long", 901), entry("live", None), entry("noprint"), entry("gone")]
    runner = Fake(monkeypatch, entries, {"near": X, "far": Z}, undownloadable={"gone"})
    assert cli.main(["suggest", "mine", "--query", "drone", "--per-query", "5"]) == 0
    assert runner.searches == [("ytsearch5:drone", ("--flat-playlist",))]
    assert runner.commands[0][:3] == ["ingest", "mine--candidates", "--tracks"]
    assert [u.split("v=")[1] for u in runner.commands[0][3:]] == ["near", "far", "noprint", "gone"]
    assert runner.commands[1] == ["measure", "mine--candidates"]
    found = candidates()
    assert set(found) == {"near", "far", "noprint", "gone"}
    assert found["gone"]["status"] == "failed" and found["gone"]["reason"]
    assert found["near"]["fit"] == pytest.approx(2 / 5 ** 0.5, abs=1e-4)
    assert found["near"]["nearest"] == ["a", "b", "c"]
    assert found["far"]["fit"] == 0 and found["noprint"]["fit"] is None
    assert found["near"]["status"] == "pending" and found["near"]["target"] == "playlist"
    out = capsys.readouterr().out
    assert out.isascii() and out.index("Caf?") < out.index("Title far") < out.index("Title noprint")
    assert "Own a" in out


def test_known_candidates_never_resurface(monkeypatch):
    runner = Fake(monkeypatch, [entry("n1")], {"n1": X})
    cli.main(["suggest", "mine", "--query", "q"])
    cli.main(["suggest", "mine", "--reject", "n1"])
    runner.commands.clear()
    runner.entries = [entry("n1"), entry("n2")]
    cli.main(["suggest", "mine", "--query", "q"])
    assert runner.commands[0][3:] == [ingest._WATCH + "n2"]
    assert candidates()["n1"]["status"] == "rejected" and set(candidates()) == {"n1", "n2"}


def test_chapter_and_like_targets(monkeypatch):
    store.write_json(store.playlist_dir("mine") / "chapters.json",
                     {"chapters": [{"id": "ch01", "tracks": ["c"]}]})
    runner = Fake(monkeypatch, [entry("n1")], {"n1": Y})
    cli.main(["suggest", "mine", "--query", "q", "--chapter", "ch01"])
    assert candidates()["n1"]["fit"] == 1 and candidates()["n1"]["nearest"] == ["c"]
    runner.entries = [entry("n2")]
    runner.prints = {"n2": Y}
    cli.main(["suggest", "mine", "--query", "q", "--like", "a", "b"])
    assert candidates()["n2"]["fit"] == 0 and candidates()["n2"]["target"] == "like:a,b"
    runner.searches.clear()
    for bad in (["--chapter", "ch09"], ["--like", "zzz"]):
        with pytest.raises(SystemExit):
            cli.main(["suggest", "mine", "--query", "q", *bad])
    assert runner.searches == []


def test_accept_and_reject(monkeypatch, capsys):
    Fake(monkeypatch, [entry("-n1"), entry("n2")], {"-n1": X, "n2": Y})
    cli.main(["suggest", "mine", "--query", "q"])
    before = store.load_playlist("mine")
    with pytest.raises(SystemExit):
        cli.main(["suggest", "mine", "--accept", "n2", "nope"])
    assert store.load_playlist("mine") == before and candidates()["n2"]["status"] == "pending"
    cli.main(["suggest", "mine", "--accept=-n1", "--reject", "n2"])
    added = store.load_playlist("mine")["tracks"][-1]
    assert added == {"video_id": "-n1", "title": "Title -n1", "channel": "C", "duration_s": 100,
                     "position": 3, "added": True}
    assert candidates()["-n1"]["status"] == "accepted" and candidates()["n2"]["status"] == "rejected"
    cli.main(["suggest", "mine", "--accept=-n1"])  # no second copy
    assert len(store.load_playlist("mine")["tracks"]) == 4
    capsys.readouterr()
    cli.main(["suggest", "mine", "--list"])
    assert "no pending candidates" in capsys.readouterr().out
    cli.main(["suggest", "mine", "--reject=-n1"])  # a change of mind removes it
    assert store.load_playlist("mine")["tracks"] == before["tracks"]


def test_exactly_one_mode():
    for extra in ([], ["--list", "--accept", "a"]):
        with pytest.raises(SystemExit):
            cli.main(["suggest", "mine", *extra])


def test_failed_downloads_are_remembered_and_stop(monkeypatch, capsys):
    runner = Fake(monkeypatch, [entry("n1")], {"n1": X}, undownloadable={"n1"})
    real = cli.main

    def main(argv=None):
        code = real(argv)
        if argv[0] == "ingest":
            reason = "Sign in to confirm you're not a bot"
            store.write_json(store.playlist_file(argv[1]),
                             {"failed": [{"video_id": "n1", "reason": reason}]})
            return ingest.STOP_CODE
        return code

    monkeypatch.setattr(cli, "main", main)
    assert cli.main(["suggest", "mine", "--query", "q"]) == ingest.STOP_CODE
    out = capsys.readouterr().out
    assert "Title n1 [n1]: Sign in" in out and "rate-limiting" in out
    assert candidates()["n1"]["status"] == "failed"
    with pytest.raises(SystemExit, match="never downloaded"):
        cli.main(["suggest", "mine", "--accept", "n1"])
    runner.commands.clear()
    assert cli.main(["suggest", "mine", "--query", "q"]) == 0
    assert runner.commands == []
    monkeypatch.setattr(cli, "main", real)
    runner.undownloadable.clear()
    assert cli.main(["suggest", "mine", "--query", "q", "--retry-failed"]) == 0
    assert candidates()["n1"]["status"] == "pending"
