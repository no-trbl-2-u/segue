import json
import random
from types import SimpleNamespace

import pytest

from segue import cli, proposal, store, youtube

PL = "PLtest"


class FakeYouTube:
    def __init__(self, video_ids, quota=None, broken=False):
        self.lists = {PL: [{"item_id": f"item{i}", "video_id": v} for i, v in enumerate(video_ids)]}
        self.writes = 0
        self.quota = quota  # writes allowed before quotaExceeded
        self.broken = broken  # accept writes but apply them wrongly
        self.unavailable = set()  # videos that cannot be inserted
        self.move_error = None
        self.log = []

    def videos(self, playlist_id=PL):
        return [item["video_id"] for item in self.lists[playlist_id]]

    def _write(self):
        if self.quota is not None and self.writes >= self.quota:
            raise youtube.QuotaExceeded("used up")
        self.writes += 1

    def list_items(self, playlist_id):
        return [dict(item) for item in self.lists[playlist_id]]

    def move_item(self, playlist_id, item_id, video_id, position):
        if self.move_error:
            raise self.move_error
        self._write()
        self.log.append("move")
        if self.broken:
            return
        items = self.lists[playlist_id]
        item = next(i for i in items if i["item_id"] == item_id)
        assert item["video_id"] == video_id
        items.remove(item)
        items.insert(position, item)

    def delete_item(self, item_id):
        self._write()
        self.log.append("delete")
        for items in self.lists.values():
            items[:] = [i for i in items if i["item_id"] != item_id]

    def create_playlist(self, title):
        self._write()
        self.lists["PLnew"] = []
        return "PLnew"

    def add_item(self, playlist_id, video_id):
        if video_id in self.unavailable:
            raise youtube.VideoUnavailable("videoNotFound")
        self._write()
        self.log.append("add")
        if not self.broken:
            self.lists[playlist_id].append({"item_id": f"new{self.writes}", "video_id": video_id})
        return f"new{self.writes}"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGUE_DATA_DIR", str(tmp_path))

    monkeypatch.setattr(proposal, "is_stale", lambda p: [])
    monkeypatch.setattr(youtube.time, "sleep", lambda seconds: None)

    def make(current, order, excluded=(), draft=False, **options):
        fake = FakeYouTube(current, **options)
        monkeypatch.setattr(youtube, "connect", lambda: fake)
        excluded = list(excluded)
        code = "" if draft else proposal.code_for(PL, order, excluded)
        data = {"playlist_id": PL, "code": code, "order": order, "excluded": excluded, "draft": draft}
        store.write_json(store.playlist_dir(PL) / "proposal.json", data)
        store.write_json(store.playlist_file(PL), {"tracks": [{"video_id": v, "title": v} for v in order]})
        fake.code = code
        return fake

    return make


def apply(fake, *extra):
    return cli.main(["apply", PL, fake.code or "none", *extra])


def snapshots():
    return sorted(youtube.snapshot_dir(PL).glob("*.json"))


def lis_length(values):
    best = []
    for i, value in enumerate(values):
        best.append(1 + max((best[j] for j in range(i) if values[j] < value), default=0))
    return max(best, default=0)


def test_plan_moves_is_correct_and_minimal():
    rng = random.Random(1)
    for _ in range(500):
        target = [f"v{i}" for i in range(rng.randrange(0, 25))]
        current = target[:]
        rng.shuffle(current)
        moves = youtube.plan_moves(current, target)
        order = current[:]
        for video_id, position in moves:
            order.remove(video_id)
            order.insert(position, video_id)
        assert order == target
        assert len(moves) == len(target) - lis_length([target.index(v) for v in current])


def test_apply_reorders_snapshots_and_restores(setup):
    fake = setup(list("abcde"), list("eabdc"))
    assert apply(fake) == 0
    assert fake.videos() == list("eabdc")
    data = store.read_json(snapshots()[0])
    assert [i["video_id"] for i in data["items"]] == list("abcde")
    assert data["code"] == fake.code and data["completed"] is True
    assert cli.main(["restore", PL]) == 0
    assert fake.videos() == list("abcde")


def test_excluded_removed_duplicates_and_strangers_kept_at_end(setup, capsys):
    fake = setup(list("axbazc"), list("cba"), excluded=["x"])
    store.write_json(store.playlist_file(PL), {"tracks": [{"video_id": "x", "title": "Gone Song"}]})
    assert apply(fake, "--dry-run") == 0
    assert "Gone Song" in capsys.readouterr().out and fake.writes == 0
    assert apply(fake) == 0
    assert fake.videos() == list("cbaaz")

    assert cli.main(["restore", PL]) == 0
    assert fake.videos() == list("axbazc")  # x is re-inserted where it was


def test_restore_keeps_videos_added_later(setup):
    fake = setup(list("abc"), list("cba"))
    assert apply(fake) == 0
    fake.add_item(PL, "n")
    assert cli.main(["restore", PL]) == 0
    assert fake.videos() == list("abcn")


def test_wrong_code_refuses(setup, capsys):
    fake = setup(list("ab"), list("ba"))
    assert cli.main(["apply", PL, "nope"]) == 1
    assert fake.writes == 0
    assert "approve this exact proposal" in capsys.readouterr().err


def test_edited_proposal_and_draft_refuse(setup):
    fake = setup(list("abc"), list("cba"))
    path = store.playlist_dir(PL) / "proposal.json"
    store.write_json(path, {**store.read_json(path), "excluded": ["a"], "order": ["c", "b"]})
    assert apply(fake) == 1 and fake.writes == 0
    fake = setup(list("abc"), list("cba"), draft=True)
    assert apply(fake) == 1 and fake.writes == 0


def test_stale_proposal_refuses(setup, monkeypatch, capsys):
    fake = setup(list("ab"), list("ba"))
    monkeypatch.setattr(proposal, "is_stale", lambda p: ["rulings"])
    assert apply(fake) == 1 and fake.writes == 0
    err = capsys.readouterr().err
    assert "rulings" in err and "segue order" in err


def test_missing_track_refuses_before_writing(setup):
    fake = setup(list("abc"), list("cbad"), excluded=["a"])
    assert apply(fake) == 1
    assert fake.writes == 0 and not snapshots()


def accept(*video_ids):
    """Mark tracks as accepted suggestions, as the suggest stage does."""
    data = store.read_json(store.playlist_file(PL))
    for track in data["tracks"]:
        if track["video_id"] in video_ids:
            track.update(added=True, title=f"New {track['video_id']}")
    store.write_json(store.playlist_file(PL), data)


def test_accepted_tracks_are_inserted_counted_and_ordered(setup, capsys):
    fake = setup(list("abc"), list("ncbma"))
    accept("n", "m")
    assert apply(fake, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "2 additions" in out and "New n [n]" in out and fake.writes == 0
    units = int(out.split(" quota units")[0].split()[-1])
    assert apply(fake, "--max-units", str(units - 50)) == 1 and fake.writes == 0
    assert apply(fake, "--max-units", str(units)) == 0
    assert fake.videos() == list("ncbma")
    assert fake.writes * 50 == units

    capsys.readouterr()
    assert cli.main(["restore", PL]) == 0
    assert fake.videos()[:3] == list("abc") and sorted(fake.videos()[3:]) == ["m", "n"]
    out = capsys.readouterr().out
    assert "does not remove them" in out and "New m [m]" in out


def test_missing_track_that_was_not_accepted_still_refuses(setup, capsys):
    fake = setup(list("abc"), list("ncbda"))
    accept("n")
    assert apply(fake) == 1
    assert fake.writes == 0 and not snapshots()
    assert "segue ingest" in capsys.readouterr().err


def test_dry_run_and_max_units_write_nothing(setup):
    fake = setup(list("abc"), list("cb"), excluded=["a"])
    assert apply(fake, "--dry-run") == 0
    assert apply(fake, "--new", "Copy", "--dry-run") == 0
    assert apply(fake, "--max-units", "50") == 1  # one removal and one move
    assert fake.writes == 0 and not snapshots()


def test_new_inserts_in_order(setup):
    fake = setup(list("abc"), list("cab"))
    assert apply(fake, "--new", "Copy") == 0
    assert fake.videos("PLnew") == list("cab")
    assert fake.videos() == list("abc")


@pytest.mark.parametrize("extra", [[], ["--new", "Copy"]])
def test_read_back_mismatch_is_detected(setup, capsys, extra):
    fake = setup(list("abc"), list("cab"), broken=True)
    assert apply(fake, *extra) == 1
    assert "MISMATCH" in capsys.readouterr().err


def test_resumed_apply_keeps_the_original_snapshot(setup, capsys):
    fake = setup(list("abcdex"), list("edcba"), excluded=["x"], quota=2)
    assert apply(fake) == 1
    assert "after 2 of 5 changes" in capsys.readouterr().err
    assert store.read_json(snapshots()[0])["completed"] is False
    fake.quota = None
    assert apply(fake) == 0
    assert fake.videos() == list("edcba")
    first, second = snapshots()
    assert store.read_json(second)["original"] == first.name
    assert store.read_json(second)["completed"] is True

    fake.quota = fake.writes + 1
    assert cli.main(["restore", PL]) == 1
    fake.quota = None
    assert cli.main(["restore", PL]) == 0
    assert sorted(fake.videos()) == list("abcdex") and fake.videos() == list("abcdex")


def test_rearranged_order_is_snapshotted_after_restore(setup):
    fake = setup(list("abcde"), list("edcba"), quota=2)
    assert apply(fake) == 1
    fake.quota = None
    assert cli.main(["restore", PL]) == 0
    items = fake.lists[PL]
    items.insert(0, items.pop(2))  # the owner rearranges on YouTube
    rearranged = fake.videos()
    assert apply(fake) == 0
    latest = youtube.latest_snapshot(PL)
    assert [i["video_id"] for i in store.read_json(latest)["items"]] == rearranged
    assert youtube.original_snapshot(latest) == latest
    assert cli.main(["restore", PL]) == 0
    assert fake.videos() == rearranged


def test_resumed_apply_prints_both_undo_commands(setup, capsys):
    fake = setup(list("abcde"), list("edcba"), quota=1)
    assert apply(fake) == 1
    fake.quota = 2
    capsys.readouterr()
    assert apply(fake) == 1
    err = capsys.readouterr().err
    assert "undo this run" in err and "undo everything" in err


def test_manual_sort_error_deletes_nothing(setup, capsys):
    fake = setup(list("xabc"), list("cba"), excluded=["x"])
    content = json.dumps({"error": {"errors": [{"reason": "manualSortRequired"}]}}).encode()
    fake.move_error = youtube._translate(SimpleNamespace(content=content, resp=SimpleNamespace(status=400)))
    assert apply(fake) == 1
    assert fake.videos() == list("xabc")
    assert "sort order to Manual" in capsys.readouterr().err
    fake.move_error = None
    assert apply(fake) == 0
    assert fake.videos() == list("cba")
    assert fake.log.index("delete") == len(fake.log) - 1  # deletions come last


def test_restore_lists_videos_it_cannot_reinsert(setup, capsys):
    fake = setup(list("axbc"), list("cba"), excluded=["x"])
    assert apply(fake) == 0
    fake.unavailable = {"x"}
    assert cli.main(["restore", PL]) == 0
    assert fake.videos() == list("abc")
    out = capsys.readouterr().out
    assert "could NOT be re-added" in out and "[x]" in out


def test_connection_failure_stops_cleanly(setup, capsys):
    fake = setup(list("abc"), list("cba"))

    class Request:
        def execute(self):
            raise ConnectionResetError("reset")

    with pytest.raises(youtube.YouTubeError) as caught:
        youtube.YouTubeClient(None)._execute(Request())
    fake.move_error = caught.value
    assert apply(fake) == 1
    err = capsys.readouterr().err
    assert "after 0 of" in err and "again to continue" in err and "segue restore" in err


def test_new_skips_unavailable_and_resumes(setup, capsys):
    fake = setup(list("abcd"), list("dcba"), quota=3)
    fake.unavailable = {"c"}
    assert apply(fake, "--new", "Copy") == 1
    assert "PLnew" in capsys.readouterr().err
    fake.quota = None
    assert apply(fake, "--new", "Copy") == 0
    assert fake.videos("PLnew") == list("dba")
    assert "[c]" in capsys.readouterr().out


def test_added_flag_is_cleared_after_apply(setup):
    fake = setup(list("ab"), list("nba"))
    accept("n")
    assert apply(fake) == 0
    assert not any("added" in t for t in store.load_playlist(PL)["tracks"])
    fake.lists[PL] = [i for i in fake.lists[PL] if i["video_id"] != "n"]  # owner deletes it
    assert apply(fake) == 1 and "n" not in fake.videos()


def test_stale_read_back_is_retried(setup):
    fake = setup(list("abc"), list("cab"))
    real, calls = fake.list_items, []

    def lagging(playlist_id):
        calls.append(playlist_id)
        items = real(playlist_id)
        return items[::-1] if len(calls) in (2, 3) else items

    fake.list_items = lagging
    assert apply(fake) == 0
    assert len(calls) == 4


def test_aborted_write_is_retried(monkeypatch):
    from googleapiclient.errors import HttpError

    monkeypatch.setattr(youtube.time, "sleep", lambda seconds: None)
    failures = [HttpError(SimpleNamespace(status=409, reason="Conflict"), b"{}")]

    class Request:
        def execute(self):
            if failures:
                raise failures.pop()
            return {"id": "ok"}

    assert youtube.YouTubeClient(None)._execute(Request()) == {"id": "ok"}


def test_restore_of_an_older_snapshot_readds_what_later_applies_removed(setup):
    fake = setup(list("abcx"), list("cbax"))
    assert apply(fake) == 0
    first = youtube.latest_snapshot(PL)
    fake = setup(fake.videos(), list("abc"), excluded=["x"])
    assert apply(fake) == 0
    assert cli.main(["restore", PL, "--snapshot", str(first)]) == 0
    assert fake.videos() == list("abcx")


def test_client_requests_match_the_installed_api():
    """Builds real requests from the bundled API description without sending them."""
    from googleapiclient.discovery import build

    real = build("youtube", "v3", developerKey="unused", static_discovery=True)
    sent = []
    pages = [
        {"items": [{"id": "i1", "contentDetails": {"videoId": "a"}}], "nextPageToken": "next"},
        {"items": [{"id": "i2", "contentDetails": {"videoId": "b"}}]},
    ]

    class Client(youtube.YouTubeClient):
        def _execute(self, request):
            sent.append(request)
            return pages.pop(0) if request.method == "GET" else {"id": "PLnew"}

    client = Client(real)
    assert client.list_items(PL) == [{"item_id": "i1", "video_id": "a"}, {"item_id": "i2", "video_id": "b"}]
    client.move_item(PL, "i1", "a", 3)
    assert client.create_playlist("Copy") == "PLnew"
    client.add_item(PL, "a")
    client.delete_item("i1")
    assert [r.method for r in sent] == ["GET", "GET", "PUT", "POST", "POST", "DELETE"]
    assert "pageToken=next" in sent[1].uri
    assert json.loads(sent[2].body)["snippet"]["position"] == 3


@pytest.mark.parametrize(
    "status, reason, kind",
    [
        (403, "quotaExceeded", youtube.QuotaExceeded),
        (403, "insufficientPermissions", youtube.YouTubeError),
        (404, "videoNotFound", youtube.VideoUnavailable),
    ],
)
def test_error_translation(status, reason, kind):
    content = json.dumps({"error": {"errors": [{"reason": reason}]}}).encode()
    error = SimpleNamespace(content=content, resp=SimpleNamespace(status=status))
    assert type(youtube._translate(error)) is kind


def test_video_details_batches_and_parses_durations():
    from googleapiclient.discovery import build

    real = build("youtube", "v3", developerKey="unused", static_discovery=True)
    sent = []

    class Client(youtube.YouTubeClient):
        def _execute(self, request):
            sent.append(request)
            item = {"id": f"v{len(sent)}", "snippet": {"title": "T", "channelTitle": "C", "tags": ["x"]},
                    "contentDetails": {"duration": "PT1H2M3S"}}
            return {"items": [item]}

    found = Client(real).video_details([f"id{i}" for i in range(51)])
    assert len(sent) == 2 and "contentDetails" in sent[0].uri
    assert found["v1"] == {"title": "T", "channel": "C", "duration": 3723, "tags": ["x"]}
    assert youtube._seconds("PT45S") == 45 and youtube._seconds("P0D") == 0


def test_dry_run_names_tracks_and_apply_prints_units(setup, capsys):
    fake = setup(list("abc"), list("cab"))
    store.update_track("c", {"artist": "Band", "title": "Song"})
    assert apply(fake, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "move Band - Song [c] to position 1" in out and "50 quota units" in out
    assert apply(fake) == 0
    assert "used 50 quota units." in capsys.readouterr().out
    assert apply(fake, "--new", "Copy") == 0
    assert "used 200 quota units." in capsys.readouterr().out
