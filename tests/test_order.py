import itertools
import re
import time

import numpy as np
import pytest

from segue import cli, store
from segue.stages import order, report

PID = "PLtest"
NOTES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def window(rng, dependable=True):
    return {"key": f"{NOTES[rng.integers(12)]} {['major', 'minor'][rng.integers(2)]}",
            "key_margin": 0.2 if dependable else 0.0,
            "tempo_bpm": float(rng.uniform(70, 150)), "pulse": 2.0 if dependable else 0.1,
            "loudness_db": float(rng.uniform(-35, -10)),
            "brightness_hz": float(rng.uniform(300, 3000)), "fade_s": float(rng.uniform(0, 8))}


def profile_text(approved):
    return f'# test\n\n```toml\napproved = "{approved}"\n```\n'


def build_world(root, n=20, chapters=2, fingerprint=True, dependable=True, approved="2026-01-01",
                long=(), unmeasured=(), duplicate=False, seed=1):
    rng = np.random.default_rng(seed)
    ids = [f"t{i:03d}" for i in range(n)]
    tracks = [{"video_id": v, "title": f"Song {v} | é", "channel": "ch", "duration_s": 200,
               "position": i} for i, v in enumerate(ids)]
    if duplicate:
        tracks.append({**tracks[0], "position": n})
    store.write_json(store.playlist_file(PID), {
        "playlist_id": PID, "title": "Mix", "url": None, "fetched_at": "2026-01-01T00:00:00Z",
        "tracks": tracks, "failed": [{"video_id": "gone", "reason": "private"}]})
    for i, v in enumerate(ids):
        if v in unmeasured:
            continue
        vector = rng.normal(size=8) + (i % chapters) * 2
        store.write_json(store.track_file(v), {
            "video_id": v, "duration_s": 1200 if v in long else 200,
            "whole": window(rng, dependable), "intro": window(rng, dependable),
            "outro": window(rng, dependable),
            "fingerprint": (vector / np.linalg.norm(vector)).tolist() if fingerprint else None})
    seq = [v for v in ids if v not in long and v not in unmeasured]
    store.write_json(store.playlist_dir(PID) / "chapters.json", {
        "playlist_id": PID, "features": "measurements", "default_profile": "default",
        "parked_profile": None, "next_chapter": chapters + 1,
        "chapters": [{"id": f"ch{c + 1:02d}", "name": f"Chapter {c + 1}", "name_by": "engine",
                      "locked": False, "profile": None, "tracks": seq[c::chapters]}
                     for c in range(chapters)]})
    (root / "profiles").mkdir(exist_ok=True)
    (root / "profiles" / "default.md").write_text(profile_text(approved), encoding="utf-8")
    return ids


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SEGUE_PROFILES_DIR", str(tmp_path / "profiles"))
    return tmp_path


def run(*flags):
    return cli.main(["order", PID, *flags])


def result():
    return store.read_json(store.playlist_dir(PID) / "proposal.json")


def neighbours(path):
    return {frozenset(p) for p in zip(path, path[1:])}


def joined(path):
    return ",".join(path)


def test_every_id_once(dirs):
    ids = build_world(dirs, long=("t003",), unmeasured=("t005",), duplicate=True)
    assert run("--rule", "exclude:t001") == 0
    p = result()
    assert sorted(p["order"] + p["excluded"]) == ids
    assert p["parked"]["tracks"] == ["t003"]
    assert p["order"][-2:] == ["t003", "t005"]
    assert p["duplicates"] == ["t000"]
    assert len(p["seams"]) == len(p["order"]) - 2
    assert p["seams"][-1]["kind"] == "parked_join"
    assert sum(s["kind"] == "chapter_join" for s in p["seams"]) == 1
    assert p["code"] and not p["draft"]


def test_each_ruling_type_holds(dirs):
    build_world(dirs)
    assert run("--rule", "before:t000,t002,t004", "--rule", "together:t006,t008,t010",
               "--rule", "apart:t001,t003,t005", "--rule", "chapter:ch02:t012",
               "--rule", "exclude:t014", "--rule", "chapter:parked:t016", "--said", "x") == 0
    p = result()
    path = p["order"]
    assert "t000,t002,t004" in joined(path)
    spots = sorted(path.index(t) for t in ("t006", "t008", "t010"))
    assert spots[2] - spots[0] == 2
    for pair in itertools.combinations(["t001", "t003", "t005"], 2):
        assert frozenset(pair) not in neighbours(path)
    assert "t012" in next(c for c in p["chapters"] if c["id"] == "ch02")["tracks"]
    assert "t014" not in path and p["excluded"] == ["t014"]
    assert p["parked"]["tracks"] == ["t016"]
    assert p["rulings_applied"] == [f"r{i}" for i in range(1, 7)]
    assert len(store.read_json(store.playlist_dir(PID) / "rulings.json")["rulings"]) == 6
    assert run("--unrule", "r5") == 0
    assert "t014" in result()["order"]


@pytest.mark.parametrize("rules, cited", [
    (["before:t000,t001", "before:t000,t002"], "r1"),
    (["before:t000,t001", "before:t001,t000"], "circle"),
    (["chapter:ch01:t000", "chapter:ch02:t000"], "r2"),
    (["before:t000,t001", "apart:t000,t001"], "r2"),
])
def test_contradictions_write_nothing(dirs, rules, cited):
    build_world(dirs)
    with pytest.raises(SystemExit, match=cited) as error:
        run(*[x for r in rules for x in ("--rule", r)], "--said", "mine")
    assert "mine" in str(error.value)
    assert not (store.playlist_dir(PID) / "proposal.json").exists()
    assert not (store.playlist_dir(PID) / "rulings.json").exists()


def test_solve_not_worse_than_nearest_neighbour():
    rng = np.random.default_rng(0)
    for _ in range(20):
        cost, head, tail = rng.random((8, 8)), rng.random(8), rng.random(8)

        def total(p):
            return head[p[0]] + sum(cost[a, b] for a, b in zip(p, p[1:])) + tail[p[-1]]

        paths = []
        for start in range(8):
            p = [start]
            while len(p) < 8:
                p.append(min((j for j in range(8) if j not in p), key=lambda j: cost[p[-1], j]))
            paths.append(total(p))
        got = [u[0] for u in order.solve([[i] for i in range(8)], cost, head, tail)]
        assert sorted(got) == list(range(8))
        assert total(got) <= min(paths) + 1e-9


def test_solve_keeps_unit_order():
    cost = np.random.default_rng(3).random((6, 6))
    got = order.solve([[0, 1, 2], [3], [4, 5]], cost, np.zeros(6), np.zeros(6))
    assert sorted(map(tuple, got)) == [(0, 1, 2), (3,), (4, 5)]


def test_unapproved_profile_needs_draft(dirs):
    build_world(dirs, approved="")
    with pytest.raises(SystemExit, match="not approved"):
        run()
    assert run("--draft") == 0
    assert result()["draft"] is True and result()["code"] == ""
    assert cli.main(["report", PID]) == 0
    text = (store.playlist_dir(PID) / "report.md").read_text(encoding="utf-8")
    assert "cannot be applied until these profiles are approved: default" in text


def test_draft_flag_with_approved_profile_is_not_a_draft(dirs):
    build_world(dirs)
    assert run("--draft") == 0
    assert result()["draft"] is False and result()["code"]


def test_same_inputs_same_result(dirs):
    build_world(dirs, n=30, chapters=3)
    run()
    first = result()
    run()
    assert (result()["order"], result()["code"]) == (first["order"], first["code"])


def test_without_fingerprints_key_or_tempo(dirs):
    build_world(dirs, fingerprint=False, dependable=False)
    assert run() == 0
    assert cli.main(["report", PID]) == 0
    assert report.reason(result()["seams"][0])


def test_timing_165_tracks(dirs, capsys):
    build_world(dirs, n=165, chapters=1)
    started = time.perf_counter()
    assert run() == 0
    seconds = time.perf_counter() - started
    with capsys.disabled():
        print(f"\n165 tracks, one chapter: {seconds:.1f} s")
    assert seconds < 60
    assert not re.search("Traceback", capsys.readouterr().out)
