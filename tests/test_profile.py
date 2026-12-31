import pytest

from segue import profile


def doc(toml: str = "") -> str:
    return f"# A profile\n\nProse.\n\n```toml\n{toml}```\n\nMore prose.\n"


def test_defaults_filled_in():
    p = profile.parse("x", doc('[weights]\ntempo = 0\n'))
    assert p.name == "x" and p.approved == ""
    assert p.weights == {"key": 0.25, "tempo": 0.0, "loudness": 0.15, "brightness": 0.10,
                         "edges": 0.05, "fingerprint": 0.20}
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
    ("[weights]\nkey=0\ntempo=0\nloudness=0\nbrightness=0\nedges=0\nfingerprint=0\n", "weights"),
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
