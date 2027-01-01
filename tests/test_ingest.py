"""Ingest tests. yt-dlp is replaced by a fake, so nothing touches the network."""

import json
import os
import subprocess
import sys

import pytest

from segue import cli, config, store, youtube

URL = "https://www.youtube.com/playlist?list=PLtest"


class FakeYtDlp:
    def __init__(self, entries, broken=()):
        self.entries = entries
        self.broken = set(broken)
        self.downloads: list[str] = []
        self.detailed: list[str] = []
        self.extra: dict[str, dict] = {}

    def __call__(self, command, **kwargs):
        assert command[:5] == [sys.executable, "-m", "yt_dlp", "--js-runtimes", "node"]
        url = command[-1]
        if "--flat-playlist" in command:
            return self.done(json.dumps({"title": "Test list", "entries": self.entries}))
        if "--dump-json" in command:
            assert "--skip-download" in command
            ids = [a.split("v=")[1] for a in command if a.startswith("https://")]
            self.detailed += ids
            lines = [json.dumps({"id": v, **self.extra.get(v, {})}) for v in ids if v not in self.broken]
            errors = "".join(f"ERROR: [youtube] {v}: Video unavailable\n" for v in ids if v in self.broken)
            return self.done("\n".join(lines), error=errors)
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
    assert "3 tracks listed, 1 already cached, 2 downloaded now, 0 audio missing, 0 details unavailable." in capsys.readouterr().out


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


def files():
    return sorted(p.name for p in store.audio_dir().iterdir())


def test_details_are_fetched_once_and_merged(monkeypatch, capsys):
    runner = fake(monkeypatch, count=3)
    runner.extra["v0"] = {"artist": "Brian Eno", "track": "1/1", "album": "Airports", "release_year": 2004,
                          "release_date": "19780901", "tags": ["Ambient Music", "ambient music"],
                          "categories": ["Music"], "webpage_url": "https://x/v0", "channel": "Brian Eno"}
    store.update_track("v0", {"tags": ["calm"], "whole": {}})
    runner.broken = {"v2"}
    cache("v2")
    assert cli.main(["ingest", URL]) == 0
    record = store.load_track("v0")
    assert (record["artist"], record["title"], record["name_source"]) == ("Brian Eno", "1/1", "youtube-music")
    assert (record["album"], record["year"], record["url"]) == ("Airports", 1978, "https://x/v0")
    assert record["source_tags"] == ["ambient-music", "music"] and record["details_at"]
    assert record["tags"] == ["calm"] and record["audio_file"] == "v0.webm"
    assert "no details for v2" in capsys.readouterr().err
    broken = store.load_track("v2")
    assert broken["title"] == "Song 2 \u00e9" and "details_at" not in broken
    assert store.load_measurement("v1") is None
    runner.detailed.clear()
    assert cli.main(["ingest", URL]) == 0
    assert runner.detailed == ["v2"]


def test_no_details(monkeypatch):
    runner = fake(monkeypatch, count=1)
    assert cli.main(["ingest", URL, "--no-details"]) == 0
    assert runner.detailed == [] and store.load_track("v0")["name_source"] == "channel"


def test_rename_dry_run_then_real_and_idempotent(monkeypatch, capsys):
    entries = [{"id": i, "title": t, "channel": "C", "duration": 1}
               for i, t in (("a1", "Band - Song"), ("a2", "BAND - song (Official Audio)"), ("a3", "Band - Other"))]
    fake(monkeypatch, count=0, extra=entries)
    for video_id in ("a1", "a2", "a3", "stray"):
        cache(video_id)
    (store.audio_dir() / "band--other.opus").write_bytes(b"not ours")
    assert cli.main(["ingest", URL, "--no-details"]) == 0
    before = files()
    records = [store.load_track(v) for v in ("a1", "a2", "a3")]
    capsys.readouterr()
    assert cli.main(["ingest", URL, "--rename", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "a1.opus -> band--song.opus" in out and "a2.opus -> band--song--a2.opus" in out
    assert files() == before and records == [store.load_track(v) for v in ("a1", "a2", "a3")]

    assert cli.main(["ingest", URL, "--rename"]) == 0
    expected = ["band--other--a3.opus", "band--other.opus", "band--song--a2.opus", "band--song.opus",
                "index.json", "stray.opus"]
    assert files() == expected
    assert (store.audio_dir() / "band--other.opus").read_bytes() == b"not ours"
    assert store.audio_index() == {"a1": "band--song.opus", "a2": "band--song--a2.opus",
                                   "a3": "band--other--a3.opus"}
    assert store.audio_path("a2").name == store.load_track("a2")["audio_file"] == "band--song--a2.opus"
    capsys.readouterr()
    assert cli.main(["ingest", URL, "--rename"]) == 0
    assert "0 renamed, 3 already named" in capsys.readouterr().out and files() == expected

    runner = fake(monkeypatch, count=0, extra=entries)
    assert cli.main(["ingest", URL]) == 0
    assert runner.downloads == []  # named files still count as cached

    assert cli.main(["ingest", URL, "--name", "a1", "\u00d8ther", "New"]) == 0
    assert store.audio_path("a1").name == "other--new.opus"
    assert cli.main(["ingest", URL]) == 0
    assert store.load_track("a1")["artist"] == "\u00d8ther"
    assert store.load_track("a1")["name_source"] == "owner"


def test_interrupted_rename_stays_findable(monkeypatch):
    fake(monkeypatch, count=1)
    cache("v0")
    assert cli.main(["ingest", URL, "--no-details"]) == 0
    assert cli.main(["ingest", URL, "--rename"]) == 0
    real, calls = os.rename, []

    def flaky(source, target):
        calls.append(source)
        if len(calls) == 2:
            raise OSError("locked")
        real(source, target)

    monkeypatch.setattr(os, "rename", flaky)
    assert cli.main(["ingest", URL, "--name", "v0", "X", "Y"]) == 1
    assert store.audio_path("v0").read_bytes() == b"mine"
    assert store.load_track("v0")["name_source"] == "owner"


def test_damaged_index_stops_renaming(monkeypatch):
    fake(monkeypatch, count=1)
    cache("v0")
    assert cli.main(["ingest", URL, "--no-details"]) == 0
    store.audio_index_file().write_text("{", encoding="utf-8")
    with pytest.raises(SystemExit, match="damaged"):
        cli.main(["ingest", URL, "--rename"])
    assert (store.audio_dir() / "v0.opus").exists()


BOT = "Sign in to confirm you're not a bot"


class FakeApi:
    """Stands in for the signed-in YouTube client."""

    def __init__(self, monkeypatch, videos, items=()):
        self.videos, self.items, self.asked = videos, list(items), []
        youtube.token_file().write_text("{}", encoding="utf-8")

        def connect(interactive=True):
            assert not interactive
            return self

        monkeypatch.setattr(youtube, "connect", connect)

    def video_details(self, ids):
        self.asked.append(list(ids))
        return {v: self.videos[v] for v in ids if v in self.videos}

    def list_items(self, playlist_id):
        return [{"item_id": f"i{n}", "video_id": v} for n, v in enumerate(self.items)]

    def playlist_title(self, playlist_id):
        return "Private list"


def blocked(monkeypatch, message):
    """yt-dlp that can download but cannot look anything up."""
    runner = fake(monkeypatch, count=0)

    def run(command, **kwargs):
        if "-J" in command or "--dump-json" in command:
            ids = [a.split("v=")[1] for a in command if "v=" in a]
            return runner.done(code=1, error="".join(f"ERROR: [youtube] {v}: {message}\n" for v in ids)
                               or f"ERROR: [youtube:tab] PLtest: {message}")
        return runner(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    return runner


def test_failed_lookups_are_filled_from_the_record_and_counted(monkeypatch, capsys):
    blocked(monkeypatch, BOT)
    cache("abc")
    store.update_track("abc", {"artist": "Band", "title": "Song", "channel": "Chan", "duration_s": 61.4,
                               "name_source": "title-split"})
    assert cli.main(["ingest", "seeds", "--tracks", "https://youtu.be/abc"]) == 0
    track = saved("seeds")["tracks"][0]
    assert (track["title"], track["channel"], track["duration_s"]) == ("Band - Song", "Chan", 61)
    assert store.load_track("abc")["title"] == "Song"
    out = capsys.readouterr().out
    assert "0 audio missing, 1 details unavailable." in out and "0 failed" not in out
    assert "details unavailable for Band - Song [abc]" in out
    assert "rate-limiting" in out and "no saved Google sign-in" in out


def test_api_is_the_second_source_for_details(monkeypatch, capsys):
    runner = blocked(monkeypatch, BOT)
    api = FakeApi(monkeypatch, {"abc": {"title": "Band - Song", "channel": "Chan", "duration": 90,
                                        "tags": ["Slow Music"]}})
    assert cli.main(["ingest", "seeds", "--tracks", "https://youtu.be/abc"]) == 0
    assert runner.downloads == ["abc"] and api.asked == [["abc"]]
    assert saved("seeds")["tracks"][0]["duration_s"] == 90
    record = store.load_track("abc")
    assert (record["artist"], record["title"], record["source_tags"]) == ("Band", "Song", ["slow-music"])
    assert "details_at" not in record
    out = capsys.readouterr().out
    assert "signed-in YouTube API" in out and "0 details unavailable." in out


def test_private_playlist_is_listed_signed_in(monkeypatch, capsys):
    blocked(monkeypatch, "YouTube said: The playlist does not exist.")
    with pytest.raises(SystemExit, match="could not list"):
        cli.main(["ingest", URL, "--no-download"])
    assert "no saved Google sign-in" in capsys.readouterr().out
    FakeApi(monkeypatch, {"a": {"title": "One - Two", "channel": "C", "duration": 10, "tags": []}},
            items=["a", "hidden"])
    assert cli.main(["ingest", URL, "--no-download"]) == 3  # one of two is unavailable
    playlist = saved()
    assert playlist["title"] == "Private list"
    assert [t["title"] for t in playlist["tracks"]] == ["One - Two", "[Unavailable video]"]
    assert [f["video_id"] for f in playlist["failed"]] == ["hidden"]
    assert "listed with the signed-in YouTube API" in capsys.readouterr().out


def test_cookies_from_browser_is_off_unless_set(monkeypatch):
    runner = fake(monkeypatch, count=1)
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return runner(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(config, "load", lambda: {})
    assert cli.main(["ingest", URL, "--no-download"]) == 0
    assert not any("--cookies-from-browser" in c for c in commands)
    commands.clear()
    monkeypatch.setattr(config, "load", lambda: {"ingest": {"cookies_from_browser": "firefox"}})
    assert cli.main(["ingest", URL]) == 0
    assert commands and all(c[c.index("--cookies-from-browser") + 1] == "firefox" for c in commands)
