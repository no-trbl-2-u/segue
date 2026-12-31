"""Ingest tests. yt-dlp is replaced by a fake, so nothing touches the network."""

import json
import subprocess
import sys

import pytest

from segue import cli, store

URL = "https://www.youtube.com/playlist?list=PLtest"


class FakeYtDlp:
    def __init__(self, entries, broken=()):
        self.entries = entries
        self.broken = set(broken)
        self.downloads: list[str] = []

    def __call__(self, command, **kwargs):
        assert command[:5] == [sys.executable, "-m", "yt_dlp", "--js-runtimes", "node"]
        url = command[-1]
        if "--flat-playlist" in command:
            return self.done(json.dumps({"title": "Test list", "entries": self.entries}))
        video_id = url.split("v=")[-1].rsplit("/", 1)[-1]
        if video_id in self.broken:
            return self.done(code=1, error=f"WARNING: x\nERROR: [youtube] {video_id}: Video unavailable")
        if "-J" in command:
            return self.done(json.dumps({"id": video_id, "title": "T", "channel": "C", "duration": 61.0}))
        self.downloads.append(video_id)
        template = command[command.index("-o") + 1]
        with open(template.replace("%(id)s", video_id).replace("%(ext)s", "webm"), "wb"):
            pass
        return self.done()

    @staticmethod
    def done(out="", code=0, error=""):
        return subprocess.CompletedProcess([], code, out, error)


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path / "data"))


def fake(monkeypatch, count=20, broken=(), extra=()):
    entries = [{"id": f"v{i}", "title": f"Song {i} \u00e9", "channel": "C", "duration": 100} for i in range(count)]
    runner = FakeYtDlp(entries + list(extra), broken)
    monkeypatch.setattr(subprocess, "run", runner)
    return runner


def cache(video_id):
    store.audio_dir().mkdir(parents=True, exist_ok=True)
    (store.audio_dir() / f"{video_id}.opus").write_bytes(b"mine")


def saved(playlist_id="PLtest"):
    return store.load_playlist(playlist_id)


def test_lists_and_downloads_only_missing(monkeypatch, capsys):
    runner = fake(monkeypatch, count=3)
    cache("v1")
    assert cli.main(["ingest", URL]) == 0
    assert runner.downloads == ["v0", "v2"]
    assert (store.audio_dir() / "v1.opus").read_bytes() == b"mine"
    playlist = saved()
    assert playlist["title"] == "Test list" and playlist["url"] == URL
    assert [t["position"] for t in playlist["tracks"]] == [0, 1, 2]
    assert playlist["failed"] == []
    assert "3 tracks listed, 1 already cached, 2 downloaded now, 0 failed, 0 still missing." in capsys.readouterr().out


def test_no_download_and_limit(monkeypatch):
    runner = fake(monkeypatch, count=5)
    assert cli.main(["ingest", URL, "--no-download"]) == 0
    assert runner.downloads == [] and len(saved()["tracks"]) == 5
    cache("v0")
    assert cli.main(["ingest", URL, "--limit", "2"]) == 0
    assert runner.downloads == ["v1", "v2"]


def test_failures_are_recorded_then_replaced(monkeypatch, capsys):
    runner = fake(monkeypatch, broken={"v3"})
    assert cli.main(["ingest", URL]) == 0
    assert saved()["failed"] == [{"video_id": "v3", "reason": "[youtube] v3: Video unavailable"}]
    runner.broken.clear()
    assert cli.main(["ingest", URL]) == 0
    assert saved()["failed"] == []


def test_more_than_ten_percent_failed_stops(monkeypatch, capsys):
    gone = {"id": "dead", "title": "[Private video]", "channel": None, "duration": None}
    runner = fake(monkeypatch, count=8, broken={"v0"}, extra=[gone])
    assert cli.main(["ingest", URL]) == 3
    assert "dead" not in runner.downloads
    assert {f["video_id"] for f in saved()["failed"]} == {"v0", "dead"}
    assert "STOP" in capsys.readouterr().out


def test_local_playlist_from_links(monkeypatch):
    runner = fake(monkeypatch, broken={"bad"})
    links = ["https://www.youtube.com/watch?v=abc", "https://youtu.be/bad"]
    assert cli.main(["ingest", "seeds", "--tracks", *links]) == 3
    playlist = saved("seeds")
    assert playlist["url"] is None
    assert [t["video_id"] for t in playlist["tracks"]] == ["abc", "bad"]
    assert playlist["tracks"][0]["duration_s"] == 61
    assert [f["video_id"] for f in playlist["failed"]] == ["bad"]
    assert runner.downloads == ["abc"]
    # Running again without links reuses the stored list.
    (store.audio_dir() / "abc.webm").unlink()
    runner.broken.clear()
    assert cli.main(["ingest", "seeds"]) == 0
    assert runner.downloads == ["abc", "abc", "bad"]


def test_tracks_with_a_url_is_refused(monkeypatch):
    fake(monkeypatch)
    with pytest.raises(SystemExit):
        cli.main(["ingest", URL, "--tracks", "https://youtu.be/abc"])


def test_relisting_keeps_accepted_suggestions(monkeypatch):
    fake(monkeypatch, count=2)
    assert cli.main(["ingest", URL, "--no-download"]) == 0
    playlist = saved()
    extra = {"channel": "C", "duration_s": 90, "added": True}
    playlist["tracks"] += [{"video_id": "new", "title": "N", "position": 2, **extra},
                           {"video_id": "v0", "title": "dup", "position": 3, **extra}]
    store.write_json(store.playlist_file("PLtest"), playlist)
    fake(monkeypatch, count=3)
    assert cli.main(["ingest", URL, "--no-download"]) == 0
    tracks = saved()["tracks"]
    assert [t["video_id"] for t in tracks] == ["v0", "v1", "v2", "new"]
    assert [t["position"] for t in tracks] == [0, 1, 2, 3]
    assert tracks[3]["added"] is True and "added" not in tracks[0]


def test_from_merges_ingested_playlists(monkeypatch):
    runner = fake(monkeypatch)
    link = "https://youtu.be/"
    assert cli.main(["ingest", "a", "--tracks", link + "x", link + "y", "--no-download"]) == 0
    assert cli.main(["ingest", "b", "--tracks", link + "y", link + "z", "--no-download"]) == 0
    assert cli.main(["ingest", "pile", "--from", "a", "b", "--tracks", link + "w", link + "x"]) == 0
    tracks = saved("pile")["tracks"]
    assert [t["video_id"] for t in tracks] == ["x", "y", "z", "w"]
    assert [t["position"] for t in tracks] == [0, 1, 2, 3]
    assert runner.downloads == ["x", "y", "z", "w"]
    assert cli.main(["ingest", "c", "--tracks", link + "q", "--no-download"]) == 0
    assert cli.main(["ingest", "pile", "--from", "c", "--no-download"]) == 0
    assert [t["video_id"] for t in saved("pile")["tracks"]] == ["x", "y", "z", "w", "q"]
    with pytest.raises(SystemExit):
        cli.main(["ingest", URL, "--from", "a"])
    with pytest.raises(SystemExit):
        cli.main(["ingest", "pile", "--from", "nope"])
