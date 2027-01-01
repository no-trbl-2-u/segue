import pytest

from segue import proposal, store


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path))
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "default.md").write_bytes(b"one\ntwo\n")
    monkeypatch.setattr(proposal, "_profiles_dir", lambda: profiles)
    return tmp_path


def playlist(*tracks):
    return {"tracks": [{"video_id": v, "duration_s": d, "position": i} for i, (v, d) in enumerate(tracks)]}


def measure(video_id, **fields):
    store.write_json(store.track_file(video_id), {"video_id": video_id, "measured_at": "t", **fields})


def test_split(data):
    listing = playlist(("z", 100), ("long", 901), ("edge", 900), ("gone", 100), ("x", 100),
                       ("z", 100), ("kept", 100), ("forced", 100), ("short", 100), ("real", 100), ("z", 100))
    listing["failed"] = [{"video_id": "gone", "reason": "video unavailable"}]
    for v in ("z", "edge", "x", "forced", "short"):
        measure(v)
    measure("long", duration_s=0)        # falls back to the playlist's length
    measure("kept", duration_s=2000)     # measurement wins, but a chapter ruling keeps it
    measure("real", duration_s=1000)
    listing["tracks"].append({"video_id": "new", "duration_s": 5, "position": 11})
    result = proposal.split(listing, {"x"}, {"kept": "ch01", "forced": "parked"}, 15)
    assert result == {
        "sequenced": ["z", "edge", "kept", "short"],
        "parked": ["long", "forced", "real"],
        "unmeasured": [{"video_id": "gone", "reason": "video unavailable"},
                       {"video_id": "new", "reason": "not measured"}],
        "excluded": ["x"],
        "duplicates": ["z"],
    }


def test_code_for():
    code = proposal.code_for("PL", ["a", "b"], ["c", "d"])
    assert len(code) == 8 and int(code, 16) >= 0
    assert code == proposal.code_for("PL", ["a", "b"], ["d", "c"])
    assert code != proposal.code_for("PL", ["b", "a"], ["c", "d"])
    assert code != proposal.code_for("PL", ["a", "b"], ["c"])


def test_is_stale(data):
    folder = store.playlist_dir("p")
    store.write_json(store.playlist_file("p"), playlist(("a", 100), ("b", 100)))
    store.write_json(folder / "chapters.json", {"chapters": []})
    measure("a", duration_s=100, measured_at="then")
    made = {"playlist_id": "p", "inputs": proposal.inputs("p", ["default"])}
    assert proposal.is_stale(made) == []
    measure("a", duration_s=100, measured_at="now")
    (data / "profiles" / "default.md").write_bytes(b"one\r\ntwo\r\n")
    assert proposal.is_stale(made) == []

    store.write_json(folder / "rulings.json", {"next_id": 2, "rulings": [{"id": "r1"}]})
    assert proposal.is_stale(made) == ["rulings"]
    measure("a", duration_s=101)
    store.write_json(folder / "chapters.json", {"chapters": [1]})
    (data / "profiles" / "default.md").write_bytes(b"three\n")
    assert proposal.is_stale(made) == ["chapters", "rulings", "measurements", "profile:default"]


def test_load(data):
    with pytest.raises(SystemExit, match="segue order"):
        proposal.load("p")
    store.write_json(store.playlist_dir("p") / "proposal.json", {"code": "x"})
    assert proposal.load("p") == {"code": "x"}


def test_split_excluded_copies_are_not_duplicates(data):
    listing = playlist(("a", 100), ("b", 100), ("c", 100), ("a", 100))
    for v in "abc":
        measure(v)
    result = proposal.split(listing, {"a"}, {}, 15)
    assert result["excluded"] == ["a"] and result["duplicates"] == []
