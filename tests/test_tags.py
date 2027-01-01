import copy

import pytest

from segue import cli, store, tags
from segue.stages import tag

VOCAB = tags.load_vocabulary()
LIMITS = VOCAB["measured"]
OWNED = {"tags", "tag_sources", "tag_scores", "tagged_at"}


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path))
    tracks = [{"video_id": i, "title": f"Song \u65e5 {i}"} for i in ("a", "b", "c")]
    store.write_json(store.playlist_file("p"), {"playlist_id": "p", "title": "T", "tracks": tracks})
    # one axis per prompt, so a fingerprint chooses its tags directly
    all_prompts = tags.prompts(VOCAB)
    vectors = {p: [float(i == j) for j in range(len(all_prompts))] for i, p in enumerate(all_prompts)}
    calls = []
    monkeypatch.setattr(tag, "_embed", lambda vocabulary: calls.append(1) or vectors)
    return calls


def fingerprint(*names):
    listed = {t: p for g in VOCAB["sound"].values() for t, p in (g["tags"] | g.get("background", {})).items()}
    wanted = {prompt for n in names for prompt in listed[n]}
    return [float(p in wanted) for p in tags.prompts(VOCAB)]


def record(**whole):
    base = {"key": "D# minor", "key_margin": 0.2, "tempo_bpm": 120.0, "pulse": 0.3,
            "loudness_db": -20.0, "brightness_hz": 900.0, "fade_s": None}
    return {"whole": base | whole, "intro": {"fade_s": None}, "outro": {"fade_s": None}, "duration_s": 200}


def measured(r):
    return set(tags.measured_tags(r, LIMITS, 15))


@pytest.mark.parametrize("field,value,present,absent", [
    ("pulse", 0.599, "beatless", "steady-beat"),
    ("pulse", 0.6, "steady-beat", "beatless"),
    ("key_margin", 0.05, "clear-key", "no-clear-key"),
    ("key_margin", 0.049, "no-clear-key", "key-d-sharp-minor"),
    ("key_margin", 0.05, "key-d-sharp-minor", "no-clear-key"),
    ("loudness_db", -24.1, "quiet", "loud"),
    ("loudness_db", -13.9, "loud", "quiet"),
    ("brightness_hz", 499.0, "dark", "bright"),
    ("brightness_hz", 1201.0, "bright", "dark"),
])
def test_whole_rules(field, value, present, absent):
    got = measured(record(**{field: value}))
    assert present in got and absent not in got


@pytest.mark.parametrize("field,value,unwanted", [
    ("loudness_db", -24.0, "quiet"), ("loudness_db", -14.0, "loud"),
    ("brightness_hz", 500.0, "dark"), ("brightness_hz", 1200.0, "bright"),
])
def test_at_the_threshold_gives_no_tag(field, value, unwanted):
    assert unwanted not in measured(record(**{field: value}))


@pytest.mark.parametrize("tempo,pulse,expected", [
    (89.9, 0.9, {"slow"}), (90.0, 0.9, set()), (140.0, 0.9, set()), (140.1, 0.9, {"fast"}),
    (60.0, 0.5, set()), (170.0, 0.5, set()),
])
def test_tempo_only_with_a_steady_beat(tempo, pulse, expected):
    assert measured(record(tempo_bpm=tempo, pulse=pulse)) & {"slow", "fast"} == expected


@pytest.mark.parametrize("fade,expected", [
    (None, set()), (0.0, {"hard-start", "hard-end"}), (0.49, {"hard-start", "hard-end"}),
    (0.5, set()), (4.9, set()), (5.0, {"fades-in", "fades-out"}),
])
def test_fades(fade, expected):
    r = record()
    r["intro"]["fade_s"] = r["outro"]["fade_s"] = fade
    assert measured(r) & {"hard-start", "hard-end", "fades-in", "fades-out"} == expected


@pytest.mark.parametrize("duration,expected", [
    (89.9, {"short"}), (90, set()), (900, set()), (901, {"long"}),
])
def test_length(duration, expected):
    assert measured(record() | {"duration_s": duration}) & {"short", "long"} == expected


def test_softmax_pick_and_min_share():
    group = {"pick": 2, "min_share": 0.3, "tags": {"x": ["px"], "y": ["py"], "z": ["pz"]}}
    vocabulary = {"scale": 10.0, "sound": {"g": group}}
    vectors = {"px": [1, 0, 0], "py": [0, 1, 0], "pz": [0, 0, 1]}
    picked, scores = tags.sound_tags([1.0, 1.0, 0.0], vocabulary, vectors)
    assert picked == ["x", "y"] and scores == {"x": 0.5, "y": 0.5, "z": 0.0}
    assert tags.sound_tags([1.0, 0.0, 0.0], vocabulary, vectors)[0] == ["x"]  # others under min_share
    group["pick"] = 1
    assert tags.sound_tags([1.0, 1.0, 0.0], vocabulary, vectors)[0] == ["x"]
    group["min_share"] = 0.6
    assert tags.sound_tags([1.0, 1.0, 0.0], vocabulary, vectors)[0] == []


def test_prompts_are_averaged_and_background_is_never_a_tag():
    group = {"pick": 2, "min_share": 0.1, "tags": {"x": ["p1", "p2"]}, "background": {"y": ["p3"]}}
    vocabulary = {"scale": 10.0, "sound": {"g": group}}
    vectors = {"p1": [2, 0, 0], "p2": [0, 1, 0], "p3": [0, 0, 1]}
    picked, scores = tags.sound_tags([1.0, 1.0, 0.0], vocabulary, vectors)
    assert picked == ["x"] and list(scores) == ["x"] and scores["x"] > 0.99
    picked, scores = tags.sound_tags([0.0, 0.0, 1.0], vocabulary, vectors)
    assert picked == [] and scores["x"] < 0.01
    assert tags.prompts(vocabulary) == ["p1", "p2", "p3"]


def analysed(**values):
    return measured(record() | {"analysis": values}) - measured(record())


@pytest.mark.parametrize("key,value,expected", [
    ("harmonic_share", 0.83, {"tonal"}), ("harmonic_share", 0.53, {"noisy"}), ("harmonic_share", 0.7, set()),
    ("evolution", 0.27, {"static"}), ("evolution", 0.61, {"evolving"}), ("evolution", 0.44, set()),
    ("onset_rate", 0.0, {"sparse"}), ("onset_rate", 3.5, {"busy"}), ("onset_rate", 2.0, set()),
    ("dynamic_range_db", 8.4, {"flat-dynamics"}), ("dynamic_range_db", 23.0, {"wide-dynamics"}),
    ("dynamic_range_db", 15.0, set()),
    ("bass_share", 0.3, {"thin"}), ("bass_share", 0.76, {"bass-heavy"}), ("bass_share", 0.5, set()),
    ("stereo_width", 0.1, {"narrow-stereo"}), ("stereo_width", 0.39, {"wide-stereo"}),
    ("stereo_width", 0.2, set()),
    ("harmonic_stability", 0.4, {"harmony-moving"}), ("harmonic_stability", 0.83, {"harmony-still"}),
    ("harmonic_stability", 0.6, set()),
    ("silence_start_s", 2.0, {"silent-start"}), ("silence_start_s", 1.9, set()),
    ("silence_end_s", 5.0, {"long-tail"}), ("silence_end_s", 4.9, set()),
])
def test_analysis_extremes(key, value, expected):
    assert analysed(**{key: value}) == expected
    assert analysed(**{key: None}) == set()


@pytest.mark.parametrize("values,expected", [
    ({"root": "C#", "root_confidence": 0.5}, {"root-c-sharp"}),
    ({"root": "C#", "root_confidence": 0.49}, set()),
    ({"root": None, "root_confidence": None}, set()),
    ({"mode": "dorian", "mode_dependable": True}, {"mode-dorian"}),
    ({"mode": "dorian", "mode_dependable": False}, set()),
    ({"tuning_cents": -25.0, "tuning_confidence": 0.5}, {"detuned"}),
    ({"tuning_cents": 24.0, "tuning_confidence": 0.9}, set()),
    ({"tuning_cents": 40.0, "tuning_confidence": 0.49}, set()),
    ({"tuning_cents": 40.0, "tuning_confidence": None}, set()),
    ({"tuning_cents": 40.0}, set()),
])
def test_root_mode_and_tuning(values, expected):
    assert analysed(**values) == expected


def test_new_analysis_means_tagging_again(capsys):
    save()
    cli.main(["tag", "p"])
    store.update_track("a", {"analysis": {"evolution": 0.9, "file": {"name": "x"}}})
    capsys.readouterr()
    cli.main(["tag", "p"])
    assert "tagged 1, unchanged 0" in capsys.readouterr().out and "evolving" in load()["tags"]
    store.update_track("a", {"analysis": {"evolution": 0.9, "file": {"name": "renamed"}}})
    cli.main(["tag", "p"])
    assert "tagged 0, unchanged 1" in capsys.readouterr().out


def save(video_id="a", **extra):
    store.write_json(store.track_file(video_id), {"video_id": video_id, **record(), **extra})


def load(video_id="a"):
    return store.load_track(video_id)


def test_sources_determinism_and_other_keys(data, capsys):
    save(fingerprint=fingerprint("organ", "organ"), source_tags=["lofi"], artist="x", extra={"k": 1})
    before = load()
    assert cli.main(["tag", "p"]) == 0
    assert "tagged 1, unchanged 0, not measured 2" in capsys.readouterr().out
    first = load()
    assert {k: v for k, v in first.items() if k not in OWNED} == before
    assert {"organ"} <= set(first["tag_sources"]["sound"])
    assert first["tag_sources"]["source"] == ["lofi"]
    assert first["tags"] == sorted(set(first["tags"])) and {"lofi", "organ", "beatless"} <= set(first["tags"])
    assert first["tag_scores"]["organ"] > 0.9
    text = store.track_file("a").read_bytes()
    assert cli.main(["tag", "p", "--force"]) == 0
    assert store.track_file("a").read_bytes() == text
    again = tags.tag_record(copy.deepcopy(before), VOCAB, tag._embed(VOCAB), 15)
    assert again == {k: first[k] for k in again}


def test_owner_edits_survive_and_removal_wins(data):
    save(fingerprint=fingerprint("organ"))
    assert cli.main(["tag", "p", "--add", "a", "Night Drive", "keep"]) == 0
    assert cli.main(["tag", "p", "--drop", "a", "organ", "beatless"]) == 0
    assert data == []  # no model for owner edits
    for flags in ([], ["--force"]):
        cli.main(["tag", "p", *flags])
        got = load()
        assert {"night-drive", "keep"} <= set(got["tags"])
        assert not {"organ", "beatless"} & set(got["tags"])
        assert got["tag_sources"]["owner"] == ["keep", "night-drive"]
        assert got["tag_sources"]["owner_removed"] == ["beatless", "organ"]
    cli.main(["tag", "p", "--add", "a", "organ"])
    assert "organ" in load()["tags"]
    with pytest.raises(SystemExit, match="not a track"):
        cli.main(["tag", "p", "--add", "zz", "x"])
    with pytest.raises(SystemExit, match="VIDEO_ID TAG"):
        cli.main(["tag", "p", "--drop", "a"])


def test_owner_tag_on_an_unmeasured_track():
    cli.main(["tag", "p", "--add", "b", "later"])
    assert load("b")["tags"] == ["later"] and store.load_measurement("b") is None


def test_no_fingerprint_needs_no_model(data):
    save(source_tags=["lofi"])
    cli.main(["tag", "p"])
    got = load()
    assert data == [] and got["tag_sources"]["sound"] == [] and got["tag_scores"] == {}
    assert {"lofi", "beatless"} <= set(got["tags"])


def test_skip_until_vocabulary_or_inputs_change(data, capsys, tmp_path, monkeypatch):
    save(fingerprint=fingerprint("organ"))
    cli.main(["tag", "p"])
    cli.main(["tag", "p"])
    assert len(data) == 1 and "tagged 0, unchanged 1" in capsys.readouterr().out
    store.update_track("a", {"source_tags": ["new"]})
    cli.main(["tag", "p"])
    assert "new" in load()["tags"]
    changed = tmp_path / "tags.toml"
    changed.write_text(tags.VOCABULARY_FILE.read_text(encoding="utf-8") + "\n# edit\n", encoding="utf-8")
    monkeypatch.setattr(tags, "VOCABULARY_FILE", changed)
    capsys.readouterr()
    cli.main(["tag", "p"])
    assert "tagged 1, unchanged 0" in capsys.readouterr().out


def test_list_is_ascii(capsys):
    save()
    cli.main(["tag", "p"])
    capsys.readouterr()
    assert cli.main(["tag", "p", "--list"]) == 0
    out = capsys.readouterr().out
    assert out.isascii() and "Song ? a: beatless" in out and "   1  clear-key" in out


def test_list_hides_uploader_tags_unless_all(capsys):
    save()
    store.update_track("a", {"tags": ["dark", "vlog"], "tag_sources": {"owner": ["dark"], "source": ["vlog"]}})
    assert cli.main(["tag", "p", "--list"]) == 0
    assert "vlog" not in capsys.readouterr().out
    assert cli.main(["tag", "p", "--list", "--all"]) == 0
    assert "vlog" in capsys.readouterr().out
