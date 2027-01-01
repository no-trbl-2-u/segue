import numpy as np
import pytest

from segue import cli, rulings, store
from segue.stages import chapters

PL = "local-test"


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path / "data"))
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "default.md").write_text("```toml\n```\n", encoding="utf-8")
    monkeypatch.setenv("SEGUE_PROFILES_DIR", str(profiles))


def make(n, clusters=2, no_print=(), dependable=True, long=()):
    """n tracks; track i belongs to cluster i % clusters."""
    rng = np.random.default_rng(1)
    tracks = []
    for i in range(n):
        video_id = f"v{i:03d}"
        c = i % clusters
        vector = np.zeros(16)
        vector[c] = 1.0
        vector += rng.normal(0, 0.05, 16)
        window = {"key": "C major", "key_margin": 0.2 if dependable else 0.0, "tempo_bpm": 100.0,
                  "pulse": 2.0 if dependable else 0.1, "loudness_db": -30.0 + 8 * c + rng.random(),
                  "brightness_hz": 500.0 * (c + 1) + rng.random()}
        store.write_json(store.track_file(video_id), {
            "video_id": video_id, "duration_s": 2000 if i in long else 200, "whole": window,
            "fingerprint": None if i in no_print else (vector / np.linalg.norm(vector)).tolist(),
        })
        tracks.append({"video_id": video_id, "title": f"Song \u00e9 {i}", "channel": "c",
                       "duration_s": 200, "position": i})
    store.write_json(store.playlist_file(PL), {"playlist_id": PL, "title": "T", "tracks": tracks})


def path():
    return store.playlist_dir(PL) / "chapters.json"


def run(*flags):
    assert cli.main(["chapters", PL, *flags]) == 0
    return store.read_json(path())


def members(doc):
    return {c["id"]: c["tracks"] for c in doc["chapters"]}


def everyone(doc):
    return sorted(i for c in doc["chapters"] for i in c["tracks"])


def test_two_clusters_and_identical_reruns(capsys):
    make(40)
    first = run()
    text = path().read_bytes()
    assert first["features"] == "fingerprint" and first["next_chapter"] == 3
    assert members(first)["ch01"] == [f"v{i:03d}" for i in range(0, 40, 2)]
    summary = first["chapters"][0]["summary"]
    assert summary["tracks"] == 20 and summary["clear_beat"] == 20 and len(summary["typical"]) == 3
    assert "Song ? " in capsys.readouterr().out
    run()
    assert path().read_bytes() == text
    path().unlink()
    run()
    assert path().read_bytes() == text


def test_no_fingerprints_and_nothing_dependable():
    make(30, no_print=range(30), dependable=False)
    doc = run()
    assert doc["features"] == "measurements"
    assert everyone(doc) == [f"v{i:03d}" for i in range(30)]
    assert all(c["summary"]["clear_key"] == 0 == c["summary"]["clear_beat"] for c in doc["chapters"])


def test_one_track_without_fingerprint_gets_a_chapter():
    make(20, no_print={7})
    doc = run()
    assert doc["features"] == "fingerprint" and len(everyone(doc)) == 20
    assert "v007" in everyone(doc)


def test_small_playlist_is_one_chapter_and_count():
    make(15, clusters=3)
    assert len(run()["chapters"]) == 1
    doc = run("--regroup", "--count", "3")
    assert len(doc["chapters"]) == 3
    assert [c["id"] for c in doc["chapters"]] == ["ch01", "ch02", "ch03"]  # numbered afresh
    with pytest.raises(SystemExit, match="--count"):
        run("--count", "2")


def test_large_groups_are_split():
    make(90, clusters=1)
    doc = run()
    assert all(len(c["tracks"]) <= 40 for c in doc["chapters"]) and len(everyone(doc)) == 90


def test_group_returns_row_indices():
    make(20)
    ms = [store.load_measurement(f"v{i:03d}") for i in range(20)]
    mode, X, F = chapters.features(ms)
    assert chapters.group(X, F, mode) == [list(range(0, 20, 2)), list(range(1, 20, 2))]
    space, rows = chapters.means(X, F, [[0, 2], [1]])
    assert space == "fingerprint" and rows.shape == (2, 16)


@pytest.mark.parametrize("regroup", [False, True])
def test_owner_rename_merge_move_survive(regroup):
    make(80, clusters=4)
    doc = run()
    assert len(doc["chapters"]) == 4
    run("--merge", "ch01,ch02")
    run("--rename", "ch03:Dark", "--owner")
    run("--move", "ch03:v000", "--said", "goes with the dark ones")
    doc = run(*(["--regroup"] if regroup else []))
    got = members(doc)
    assert set(f"v{i:03d}" for i in range(1, 80, 4)) <= set(got["ch01"])
    assert "v000" in got["ch03"] and "v000" not in got["ch01"]
    named = next(c for c in doc["chapters"] if c["id"] == "ch03")
    assert (named["name"], named["name_by"], named["locked"]) == ("Dark", "owner", True)
    assert len(everyone(doc)) == 80
    assert rulings.load(PL)["rulings"][0]["said"] == "goes with the dark ones"
    with pytest.raises(SystemExit, match="owner named ch03"):
        run("--rename", "ch03:Other")


def test_move_replaces_ruling_and_merge_rewrites_it():
    make(40)
    run()
    run("--move", "ch02:v000")
    doc = run("--move", "parked:v000")
    assert "v000" not in everyone(doc)
    doc = run("--move", "ch02:v000")
    assert "v000" in members(doc)["ch02"]
    assert [r["chapter"] for r in rulings.load(PL)["rulings"]] == ["ch02"]
    doc = run("--merge", "ch01,ch02")
    assert list(members(doc)) == ["ch01"] and len(everyone(doc)) == 40
    assert rulings.load(PL)["rulings"][0]["chapter"] == "ch01"


def test_locked_chapter_survives_regroup():
    make(60, clusters=3)
    before = members(run("--lock", "ch02"))["ch02"]
    doc = run("--regroup")
    assert members(doc)["ch02"] == before
    assert [c["id"] for c in doc["chapters"]] == ["ch01", "ch02", "ch03"]  # ch02 stays, the rest fill in
    doc = run("--unlock", "ch02")
    assert not any(c["locked"] for c in doc["chapters"])


def test_new_long_and_excluded_tracks_on_default_run():
    make(40)
    run()
    make(42, long={1})
    data = rulings.load(PL)
    rulings.save(PL, rulings.add(data, "exclude", ["v003"], "no"))
    doc = run()
    assert len(doc["chapters"]) == 2
    assert {"v040"} <= set(members(doc)["ch01"]) and "v041" in members(doc)["ch02"]
    assert not {"v001", "v003"} & set(everyone(doc))


@pytest.mark.parametrize("flags", [
    ["--rename", "ch09:X"], ["--merge", "ch01,ch09"], ["--move", "ch09:v000"],
    ["--lock", "ch09"], ["--unlock", "ch09"], ["--profile", "ch09:default"],
])
def test_unknown_chapter_writes_nothing(flags):
    make(40)
    run()
    text = path().read_bytes()
    with pytest.raises(SystemExit, match="ch09"):
        run("--move", "ch02:v000", *flags)
    assert path().read_bytes() == text and rulings.load(PL)["rulings"] == []


def test_profiles():
    make(20)
    doc = run("--profile", "parked:default", "--profile", "ch01:default", "--profile", "default")
    assert doc["parked_profile"] == "default" and doc["chapters"][0]["profile"] == "default"
    doc["chapters"][0]["profile"] = "ghost"
    store.write_json(path(), doc)
    with pytest.raises(SystemExit, match="ghost"):
        run()


def add_beatless():
    (store.data_dir().parent / "profiles" / "beatless.md").write_text(
        '```toml\n[applies_to]\ntags = ["beatless"]\n```\n', encoding="utf-8")


def tag(n, tags_for):
    for i in range(n):
        store.update_track(f"v{i:03d}", {"tags": tags_for(i)})


def two_kinds(i):
    return ["beatless", "dark", "root-c"] if i % 2 == 0 else ["steady-beat", "dark"]


def test_profile_picked_by_tags(capsys):
    make(40)
    add_beatless()
    tag(40, two_kinds)
    doc = run()
    first, second = doc["chapters"]
    assert (first["profile"], first["profile_by"]) == ("beatless", "auto")
    assert first["profile_reason"] == "100% of tracks are beatless"
    assert second["profile"] == "default"
    assert first["distinctive_tags"] == ["beatless"]  # dark is everywhere, root-* ignored
    assert second["distinctive_tags"] == ["steady-beat"]
    assert "top_tags" not in first
    out = capsys.readouterr().out
    assert "stands out for: beatless" in out and "100% of tracks are beatless" in out
    assert "segue tag" not in out


def test_parked_tracks_get_a_pick():
    make(22, long={0})
    add_beatless()
    tag(22, lambda i: ["beatless"] if i == 0 else ["steady-beat"])
    doc = run()
    assert (doc["parked_profile"], doc["parked_profile_by"]) == ("beatless", "auto")


def test_no_tags_hint(capsys):
    make(20)
    add_beatless()
    doc = run()
    assert doc["chapters"][0]["profile"] == "default"
    assert capsys.readouterr().out.count("segue tag") == 1


def test_owner_profile_survives_regroup():
    make(60, clusters=3)
    add_beatless()
    tag(60, lambda i: ["beatless"])
    first = run()
    assert {c["profile"] for c in first["chapters"]} == {"beatless"}
    kept = members(first)["ch02"]
    run("--profile", "ch02:default")
    doc = run("--regroup")
    chapter = next(c for c in doc["chapters"] if c["id"] == "ch02")
    assert (chapter["profile"], chapter["profile_by"], chapter["tracks"]) == ("default", "owner", kept)
    assert run("--profile", "ch02:auto")["chapters"][0]["profile"] == "beatless"
    doc = run("--profile", "default", "--regroup")
    assert {(c["profile"], c["profile_by"]) for c in doc["chapters"]} == {("default", "playlist")}
    assert {c["profile"] for c in run("--profile", "auto")["chapters"]} == {"beatless"}


def test_stale_profile_name(capsys):
    make(40)
    add_beatless()
    doc = run()
    doc["default_profile"] = "ambient-drone"
    doc["chapters"][0].update(profile="ambient-drone")
    doc["chapters"][0].pop("profile_by")
    store.write_json(path(), doc)
    capsys.readouterr()
    doc = run()
    assert "is now beatless" in capsys.readouterr().out
    assert doc["default_profile"] == "default"
    assert (doc["chapters"][0]["profile"], doc["chapters"][0]["profile_by"]) == ("beatless", "owner")
    assert doc["chapters"][1]["profile"] == "default"


def test_regroup_skips_ids_that_rulings_name():
    make(40)
    run()
    run("--move", "ch02:v000")
    gone = ["v000", *(f"v{i:03d}" for i in range(1, 40, 2))]
    rulings.save(PL, rulings.add(rulings.load(PL), "exclude", gone, "no"))
    run()  # ch02 is now empty and goes, but r1 still names it
    doc = run("--regroup", "--count", "2")
    assert list(members(doc)) == ["ch01", "ch03"]


def test_move_to_the_chapter_it_is_in_saves_nothing(capsys):
    make(40, long={2})
    run()
    text = path().read_bytes()
    capsys.readouterr()
    run("--move", "ch01:v000", "--move", "parked:v002", "--said", "x")
    out = capsys.readouterr().out
    assert "already in ch01 (Chapter 1); nothing changes." in out and "already parked" in out
    assert path().read_bytes() == text and rulings.load(PL)["rulings"] == []
