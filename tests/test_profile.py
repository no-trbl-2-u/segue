import pytest

from segue import profile


def doc(toml: str = "") -> str:
    return f"# A profile\n\nProse.\n\n```toml\n{toml}```\n\nMore prose.\n"


def test_defaults_filled_in():
    p = profile.parse("x", doc('[weights]\ntempo = 0\n'))
    assert p.name == "x" and p.approved == ""
    assert p.weights == {"key": 0.25, "tempo": 0.0, "loudness": 0.15, "brightness": 0.10,
                         "edges": 0.05, "fingerprint": 0.20, "tuning": 0.10}
    assert tuple(p.weights) == profile.TERMS
    assert (p.key_margin_min, p.pulse_min, p.tempo_full_pct) == (0.05, 0.6, 20)
    assert (p.loudness_full_db, p.brightness_full_octaves, p.fade_full_s) == (12, 1.5, 8)


def test_load_uses_env_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_PROFILES_DIR", str(tmp_path))
    (tmp_path / "drone.md").write_bytes(
        doc('approved = "2026-12-31"\n[scales]\nfade_full_s = 4\n').replace("\n", "\r\n").encode())
    assert profile.profiles_dir() == tmp_path
    p = profile.load("drone")
    assert p.approved == "2026-12-31" and p.fade_full_s == 4
    with pytest.raises(SystemExit, match="segue: no profile nope"):
        profile.load("nope")


@pytest.mark.parametrize("toml, named", [
    ("[weights]\ntemp = 1\n", "weights.temp"),
    ("[weight]\nkey = 1\n", "weight"),
    ("aproved = 'x'\n", "aproved"),
    ("[weights]\nkey = -1\n", "weights.key"),
    ("[weights]\nkey = 'a'\n", "weights.key"),
    ("[limits]\npulse_min = true\n", "limits.pulse_min"),
    ("[scales]\nfade_full_s = 0\n", "scales.fade_full_s"),
    ("[weights]\nkey=0\ntempo=0\nloudness=0\nbrightness=0\nedges=0\nfingerprint=0\ntuning=0\n", "weights"),
    ("[weights\n", "TOML"),
])
def test_bad_values_name_file_and_key(toml, named):
    with pytest.raises(SystemExit) as error:
        profile.parse("bad", doc(toml))
    message = str(error.value)
    assert message.startswith("segue: ") and "bad.md" in message and named in message


@pytest.mark.parametrize("text", ["no block here", doc() + doc()])
def test_zero_or_two_blocks(text):
    with pytest.raises(SystemExit, match="exactly one"):
        profile.parse("x", text)


def test_applies_to():
    assert profile.parse("x", doc()).applies_tags == ()
    p = profile.parse("x", doc('[applies_to]\ntags = ["Beatless", "dark"]\nmin_share = 0.8\n'))
    assert (p.applies_tags, p.min_share) == (("beatless", "dark"), 0.8)
    assert profile.parse("x", doc('[applies_to]\ntags = ["a"]\n')).min_share == 0.6


@pytest.mark.parametrize("toml, named", [
    ("applies_to = 1\n", "applies_to"),
    ("[applies_to]\nmin_share = 0.5\n", "applies_to.tags"),
    ("[applies_to]\ntags = []\n", "applies_to.tags"),
    ("[applies_to]\ntags = 'beatless'\n", "applies_to.tags"),
    ("[applies_to]\ntags = [1]\n", "applies_to.tags"),
    ("[applies_to]\ntags = ['a']\nmin_share = 0\n", "applies_to.min_share"),
    ("[applies_to]\ntags = ['a']\nmin_share = 2\n", "applies_to.min_share"),
    ("[applies_to]\ntags = ['a']\nshare = 1\n", "applies_to.share"),
])
def test_bad_applies_to(toml, named):
    with pytest.raises(SystemExit) as error:
        profile.parse("bad", doc(toml))
    assert "bad.md" in str(error.value) and named in str(error.value)


def records(*tag_lists):
    return [{"tags": list(t)} for t in tag_lists]


def test_pick(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_PROFILES_DIR", str(tmp_path))
    (tmp_path / "default.md").write_text(doc(), encoding="utf-8")
    for name, tag_list, share in (("one", '"beatless"', 0.9), ("two", '"beatless", "dark"', 0.5),
                                  ("b-low", '"quiet"', 0.5), ("c-high", '"quiet"', 0.7),
                                  ("a-high", '"quiet"', 0.7)):
        (tmp_path / f"{name}.md").write_text(
            doc(f"[applies_to]\ntags = [{tag_list}]\nmin_share = {share}\n"), encoding="utf-8")
    both = ["beatless", "dark"]
    assert profile.pick(records(both, both))[0] == "two"  # most tags
    assert profile.pick(records(["beatless"], ["beatless"]))[0] == "one"
    name, reason = profile.pick(records(["quiet"], ["quiet"], ["quiet"], ["quiet"], ["loud"]))
    assert (name, reason) == ("a-high", "80% of tracks are quiet")  # higher share, then name
    assert profile.pick(records(["loud"]))[0] == "default"
    uploaded = {"tags": ["quiet"], "tag_sources": {"source": ["quiet"]}}
    assert profile.pick([uploaded])[0] == "default"


def test_renamed_profile_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_PROFILES_DIR", str(tmp_path))
    with pytest.raises(SystemExit, match="renamed to beatless"):
        profile.load("ambient-drone")
