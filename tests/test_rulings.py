import pytest

from segue import rulings

IDS = set("abcdefgh")


def make(*specs):
    data = {"next_id": 1, "rulings": []}
    for spec in specs:
        type_, tracks = spec[0], list(spec[1])
        rulings.add(data, type_, tracks, f"say {type_} {spec[1]}", *spec[2:])
    return data


def resolve(data, unmeasured=frozenset()):
    return rulings.resolve(data, IDS, set(unmeasured))


def fails(func, *needles):
    with pytest.raises(SystemExit) as error:
        func()
    message = str(error.value)
    assert message.startswith("segue: ")
    for needle in needles:
        assert needle in message


def test_load_save_add_remove(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path))
    assert rulings.load("p") == {"next_id": 1, "rulings": []}
    data = make(("before", "ab"), ("chapter", "c", "ch01"))
    rulings.remove(data, "r2")
    rulings.add(data, "exclude", ["d"], "drop d")
    rulings.save("p", data)
    loaded = rulings.load("p")
    assert [r["id"] for r in loaded["rulings"]] == ["r1", "r3"]
    assert loaded["next_id"] == 4
    assert loaded["rulings"][1]["said"] == "drop d" and len(loaded["rulings"][1]["added"]) == 10


@pytest.mark.parametrize("args", [("after", ["a", "b"]), ("apart", ["a"]), ("before", ["a", "a"]),
                                  ("chapter", ["a"]), ("exclude", ["a"], "ch01")])
def test_add_rejects(args):
    data = make()
    fails(lambda: rulings.add(data, args[0], args[1], "x", *args[2:]))
    assert data == {"next_id": 1, "rulings": []}
    fails(lambda: rulings.remove(data, "r9"), "r9")


def test_before_chains():
    result = resolve(make(("before", "bc"), ("before", "ab"), ("before", "de")))
    assert result.chains == [["a", "b", "c"], ["d", "e"]]
    assert result.sets == []


def test_exclusion_drops_from_other_rulings():
    data = make(("before", "abcd"), ("apart", "bef"), ("together", "bg"),
                ("chapter", "b", "ch01"), ("exclude", "b"))
    result = resolve(data, unmeasured="b")
    assert result.excluded == {"b"}
    assert result.chains == [["c", "d"]]  # a and c are not linked across the gap
    assert result.apart == {("e", "f"): "r2"}
    assert result.sets == [] and result.placed == {}


@pytest.mark.parametrize("pairs", [("ab", "ac"), ("ac", "bc"), ("ab", "bc", "ca")])
def test_before_conflicts(pairs):
    data = make(*[("before", p) for p in pairs])
    fails(lambda: resolve(data), "r", '"say before')


def test_together_absorbs_chains_and_merges():
    data = make(("before", "ab"), ("before", "cd"), ("together", "be"), ("together", "fg"),
                ("together", "cf"), ("before", "gh"))
    result = resolve(data)
    assert result.chains == []
    assert result.sets == [[["a", "b"], ["e"]], [["c", "d"], ["f"], ["g", "h"]]]
    rulings.add(data, "together", ["d", "a"], "all")
    assert resolve(data).sets == [[["a", "b"], ["c", "d"], ["e"], ["f"], ["g", "h"]]]


@pytest.mark.parametrize("type_", ["before", "apart", "together", "chapter"])
def test_unknown_and_unmeasured(type_):
    extra = ("ch01",) if type_ == "chapter" else ()
    fails(lambda: resolve(make((type_, "az", *extra))), "r1", "not in the playlist", '"say ')
    fails(lambda: resolve(make((type_, "ab", *extra)), unmeasured="a"), "r1", "not measured")
    resolve(make(("exclude", "z")))


def test_apart_and_chapter():
    result = resolve(make(("apart", "cab"), ("chapter", "de", "ch02"), ("chapter", "f", "parked")))
    assert result.apart == {("a", "c"): "r1", ("b", "c"): "r1", ("a", "b"): "r1"}
    assert result.placed == {"d": "ch02", "e": "ch02", "f": "parked"}
    fails(lambda: resolve(make(("chapter", "a", "ch01"), ("chapter", "a", "ch02"))), "r1", "r2")


ORDER = ["ch01", "ch02"]


def place(data, member):
    return rulings.sections(data, resolve(data), ORDER, member)


def test_sections_single_placement_and_missing_chapter():
    member = {"a": "ch01", "b": "parked"}
    data = make(("chapter", "a", "parked"), ("chapter", "b", "ch02"))
    assert place(data, member) == {"a": "parked", "b": "ch02"}
    assert member == {"a": "ch01", "b": "parked"}
    fails(lambda: place(make(("chapter", "a", "ch09")), member), "r1", "ch09", '"say chapter')


def test_sections_bundles():
    before = make(("before", "abc"))
    assert set(place(before, {"a": "ch01", "b": "ch02", "c": "ch02"}).values()) == {"ch02"}
    tie = make(("together", "ab"))
    assert place(tie, {"a": "ch02", "b": "ch01"}) == {"a": "ch01", "b": "ch01"}
    assert place(tie, {"a": "parked", "b": "parked"}) == {"a": "parked", "b": "parked"}
    mixed = {"a": "parked", "b": "ch01"}
    fails(lambda: place(tie, mixed), "r1", "chapter ruling", '"say together ab"')
    rulings.add(tie, "chapter", ["a"], "here", "ch02")
    assert place(tie, mixed) == {"a": "ch02", "b": "ch02"}
    rulings.add(tie, "chapter", ["b"], "there", "ch01")
    fails(lambda: place(tie, mixed), "r2", "r3", '"there"')
    fails(lambda: place(make(("before", "ab")), {}), "r1", "segue chapters")
