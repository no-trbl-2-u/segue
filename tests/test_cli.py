import io
import sys
from types import SimpleNamespace

import pytest

from segue import cli, config, store


def test_every_stage_parses():
    parser = cli.build_parser()
    for stage in cli.STAGES:
        extra = ["abc12345"] if stage == "apply" else []  # apply also needs the proposal code
        assert parser.parse_known_args([stage, "liminal", *extra])[0].stage == stage


def test_unbuilt_stage_exits_nonzero(monkeypatch):
    monkeypatch.setattr(cli, "_load", lambda name: None)
    assert cli.main(["ingest", "liminal"]) == 2


def test_defaults_load():
    settings = config.load()
    assert settings["order"]["park_over_minutes"] == 15
    assert settings["measure"]["edge_seconds"] == 20


def test_resolve_playlist_url():
    assert store.resolve_playlist("https://www.youtube.com/playlist?list=PLabc123") == (
        "PLabc123",
        "https://www.youtube.com/playlist?list=PLabc123",
    )
    assert store.resolve_playlist("local-seeds") == ("local-seeds", None)


def test_audio_path_ignores_partial_downloads(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_CACHE_DIR", str(tmp_path))
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "abc.webm.part").write_bytes(b"")
    assert store.audio_path("abc") is None
    (tmp_path / "audio" / "abc.webm").write_bytes(b"")
    assert store.audio_path("abc").name == "abc.webm"


def test_redirected_console_cannot_crash_on_titles(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    stage = SimpleNamespace(run=lambda args: print("title: \u65e5\u672c"))
    monkeypatch.setattr(cli, "_load", lambda name: stage if name == "ingest" else None)
    assert cli.main(["ingest", "p"]) == 0
    stream.flush()
    assert raw.getvalue().startswith(b"title: ??")


def test_write_json_keeps_old_file_when_serialisation_fails(tmp_path):
    path = tmp_path / "a.json"
    store.write_json(path, {"ok": 1})
    with pytest.raises(TypeError):
        store.write_json(path, {"ok": 2, "bad": object()})
    assert path.read_bytes() == b'{\n  "ok": 1\n}\n'
    assert list(tmp_path.iterdir()) == [path]
