"""Migration public contracts using local catalogue and account implementations."""

from __future__ import annotations

import json

import pytest

from zvuk_client import OperationError, PersonalZvuk, ZvukClient
from zvuk_client.migration import plan_migration

SONG = {
    "id": "1",
    "title": "Песня",
    "artists": ["Артист"],
    "album": "Первый",
    "duration_ms": 100100,
}
PLAYLIST = {"id": "42", "title": "Дорога", "tracks": [SONG, SONG]}
SOURCE = {"likes": [SONG], "playlists": [PLAYLIST]}
CARD = {
    "id": 12,
    "title": "Песня",
    "artists": [{"title": "АРТИСТ"}],
    "album": {"title": "Первый"},
    "duration": 100,
}


class Catalogue(ZvukClient):
    def __init__(self, *rows):
        self.rows = rows
        self.queries = []

    async def search(self, query, limit=8):
        self.queries.append(query)
        return {"tracks": [{"id": str(row["id"])} for row in self.rows]}

    async def get_tracks(self, ids):
        return [row for row in self.rows if str(row["id"]) in ids]


async def test_review_uses_guest_catalogue_once_and_preserves_input_order():
    catalogue = Catalogue(
        CARD | {"id": 10, "title": "Песня (Live)"},
        CARD | {"id": 11, "duration": 105},
        CARD | {"id": 13, "artists": [{"title": "Кавер"}]},
        CARD | {"id": 14, "album": {"title": "Remastered"}},
        CARD,
    )
    report = await plan_migration(SOURCE, catalogue)
    assert catalogue.queries == ["Артист Песня"]
    track = report["tracks"]["1"]
    assert track["status"] == "matched"
    assert track["selected"] == "12"
    assert track["source"]["title"] == "Песня"
    assert {row["id"] for row in track["candidates"]} == {"10", "11", "12", "13", "14"}
    assert report["likes"] == ["12"]
    assert report["playlists"] == [{"id": "42", "title": "Дорога", "tracks": ["12", "12"]}]
    assert json.loads(json.dumps(report)) == report


async def test_manual_choices_are_verified_and_ambiguous_or_incomplete_rows_are_not_written():
    source = {
        "likes": [SONG, SONG, SONG | {"id": "2", "version": "Live"}, {"id": "3"}],
        "playlists": [PLAYLIST, {"id": "43", "title": "Пустой", "tracks": []}],
    }
    catalogue = Catalogue(
        CARD,
        CARD | {"id": 15},
        CARD | {"id": 16, "title": "Песня (LIVE)"},
    )
    report = await plan_migration(source, catalogue)
    assert report["tracks"]["1"]["status"] == "ambiguous"
    assert report["tracks"]["1"]["selected"] is None
    assert report["tracks"]["2"]["selected"] == "16"
    assert report["tracks"]["3"]["status"] == "incomplete"
    assert report["likes"] == ["16"]
    assert report["playlists"] == [{"id": "43", "title": "Пустой", "tracks": []}]
    assert report["omitted_playlists"] == ["42"]
    manual = await plan_migration(source, catalogue, overrides={"1": "15", "2": None})
    assert manual["likes"] == ["15"]
    assert manual["tracks"]["1"]["status"] == "manual"
    assert manual["tracks"]["2"]["status"] == "skipped"
    assert manual["playlists"][0]["tracks"] == ["15", "15"]
    with pytest.raises(OperationError):
        await plan_migration(source, catalogue, overrides={"1": "4444"})


@pytest.mark.parametrize(
    ("source", "overrides"),
    [
        ({}, None),
        ({"likes": "incompatible"}, None),
        ({"likes": [SONG, SONG | {"album": "Another"}]}, None),
        ({"likes": [SONG | {"artists": "Artist"}]}, None),
        ({"likes": [SONG | {"duration_ms": -100}]}, None),
        ({"likes": [SONG | {"duration_ms": True}]}, None),
        ({"playlists": [PLAYLIST, PLAYLIST]}, None),
        ({"playlists": [PLAYLIST | {"title": " "}]}, None),
        (SOURCE, {"unknown": "12"}),
        (SOURCE, {"1": True}),
        (SOURCE, ["12"]),
    ],
)
async def test_bad_input_rejected_before_metadata_leaves_the_process(source, overrides):
    catalogue = Catalogue(CARD)
    with pytest.raises(OperationError) as error:
        await plan_migration(source, catalogue, overrides=overrides)
    assert error.value.code == "invalid_migration"
    assert not catalogue.queries


async def test_explicit_and_clean_editions_are_distinct():
    source = {"likes": [SONG | {"explicit": True}]}
    report = await plan_migration(source, Catalogue(CARD | {"explicit": False}))
    assert report["likes"] == []
    assert report["tracks"]["1"]["status"] == "unmatched"


class Account(PersonalZvuk):
    def __init__(self):
        self.uid = "876"
        self.likes = set()
        self.lists = []
        self.writes = []
        self.calls = 0

    async def validate(self):
        self.calls += 1
        return self.uid

    async def collection(self):
        return {"tracks": list(self.likes)}

    async def playlists(self):
        return {"playlists": self.lists}

    async def playlist(self, pid, offset=0):
        return next(row for row in self.lists if row["id"] == pid)

    async def set_collection(self, kind, tid, enabled):
        self.writes.append((kind, tid, enabled))
        self.likes.add(tid)

    async def create_playlist(self, title, track_ids):
        pid = str(10 + len(self.lists))
        self.writes.append(("create", title, track_ids))
        self.lists.append(dict(id=pid, title=title, owned=True, edit_ids=track_ids))
        return {"id": pid}


async def test_apply_requires_explicit_true_and_checks_the_review_before_any_writes(tmp_path):
    from zvuk_client.migration import apply_migration

    account = Account()
    checkpoint = tmp_path / "state.sqlite"
    report = await plan_migration(SOURCE, Catalogue(CARD))
    for options in ({}, {"confirm": 1}, {"confirm": "true"}):
        with pytest.raises(OperationError) as error:
            await apply_migration(report, account, checkpoint=checkpoint, **options)
        assert error.value.code == "confirmation_required"
    with pytest.raises(OperationError):
        await apply_migration(
            report | {"likes": ["100"]}, account, checkpoint=checkpoint, confirm=True
        )
    assert not account.calls and not account.writes and not checkpoint.exists()
    result = await apply_migration(report, account, checkpoint=checkpoint, confirm=True)
    assert result == {"likes_added": 1, "playlists_created": 1, "skipped": 0}
    assert account.writes == [("track", "12", True), ("create", "Дорога", ["12", "12"])]
    assert checkpoint.is_file()


async def test_resume_reconciles_lost_reply_and_never_replays_a_completed_write(tmp_path):
    from zvuk_client.migration import apply_migration

    class Interrupted(Account):
        async def create_playlist(self, title, track_ids):
            await super().create_playlist(title, track_ids)
            raise TimeoutError("server already committed")

    account = Interrupted()
    report = await plan_migration(SOURCE, Catalogue(CARD))
    state = tmp_path / "transfer.sqlite"
    with pytest.raises(TimeoutError):
        await apply_migration(report, account, checkpoint=state, confirm=True)
    total = await apply_migration(report, account, checkpoint=state, confirm=True)
    assert total["skipped"] == 2
    account.likes.clear()
    account.lists.clear()
    await apply_migration(report, account, checkpoint=state, confirm=True)
    assert len(account.writes) == 2
    changed = await plan_migration({"likes": [SONG]}, Catalogue(CARD))
    with pytest.raises(OperationError) as error:
        await apply_migration(changed, account, checkpoint=state, confirm=True)
    assert error.value.code == "migration_checkpoint"
    account.uid = "1234"
    with pytest.raises(OperationError) as error:
        await apply_migration(report, account, checkpoint=state, confirm=True)
    assert error.value.code == "migration_checkpoint"
    assert len(account.writes) == 2


async def test_uncertain_write_is_not_replayed_blindly(tmp_path):
    from zvuk_client.migration import apply_migration

    class Interrupted(Account):
        async def set_collection(self, kind, tid, enabled):
            self.writes.append((kind, tid, enabled))
            raise TimeoutError("no response")

    account = Interrupted()
    report = await plan_migration(SOURCE, Catalogue(CARD))
    state = tmp_path / "uncertain.sqlite"
    with pytest.raises(TimeoutError):
        await apply_migration(report, account, checkpoint=state, confirm=True)
    with pytest.raises(OperationError) as error:
        await apply_migration(report, account, checkpoint=state, confirm=True)
    assert error.value.code == "migration_pending"
    account.likes.add("12")
    await apply_migration(report, account, checkpoint=state, confirm=True)
    assert account.writes == [("track", "12", True), ("create", "Дорога", ["12", "12"])]


async def test_fresh_checkpoint_skips_existing_likes_and_owned_exact_playlist_only(tmp_path):
    from zvuk_client.migration import apply_migration

    account = Account()
    account.likes.add("12")
    account.lists.extend(
        [
            dict(id="1", title="Дорога", owned=False, edit_ids=["12", "12"]),
            dict(id="2", title="Дорога", owned=True, edit_ids=["12"]),
        ]
    )
    report = await plan_migration(SOURCE, Catalogue(CARD))
    await apply_migration(report, account, checkpoint=tmp_path / "first", confirm=True)
    await apply_migration(report, account, checkpoint=tmp_path / "second", confirm=True)
    assert account.writes == [("create", "Дорога", ["12", "12"])]


async def test_long_playlists_expose_parts_before_confirmation():
    source = {"playlists": [PLAYLIST | {"title": "X" * 115, "tracks": [SONG] * 2002}]}
    report = await plan_migration(source, Catalogue(CARD))
    assert [len(row["tracks"]) for row in report["playlists"]] == [2000, 2]
    assert [row["title"] for row in report["playlists"]] == [
        "X" * 94 + " (1/2)",
        "X" * 94 + " (2/2)",
    ]


def test_yandex_reader_resolves_short_ids_by_identity_and_exports_no_account_data():
    from types import SimpleNamespace as Row

    from zvuk_client.migration import export_yandex

    class Yandex:
        def users_likes_tracks(self):
            return Row(tracks=[Row(id="1", album_id=4), Row(id="2"), Row(id="3")])

        def users_playlists_list(self):
            return [Row(kind=45)]

        def users_playlists(self, kind):
            assert kind == 45
            return Row(title="Список", track_count=2, tracks=[Row(id="2"), Row(id="1", album_id=4)])

        def tracks(self, ids):
            assert ids == ["1:4", "2", "3"]
            return [
                Row(
                    id=2, title="Другая", artists=[Row(name="Артист")], albums=[], duration_ms=12000
                ),
                Row(
                    id=1,
                    title="Песня",
                    artists=[Row(name="Артист")],
                    albums=[Row(id=7, title="Сборник"), Row(id=4, title="Первый")],
                    duration_ms=100100,
                    version="Live",
                    explicit=True,
                    token="hidden",
                ),
            ]

    source = export_yandex(Yandex())
    assert source["likes"][0] == dict(SONG, id="1:4", version="Live", explicit=True)
    assert source["likes"][2] == {"id": "3"}
    assert source["playlists"] == [
        {"id": "45", "title": "Список", "tracks": [source["likes"][1], source["likes"][0]]}
    ]
    assert "hidden" not in json.dumps(source)


def test_yandex_reader_sanitizes_source_failures():
    from zvuk_client.migration import export_yandex

    class Failing:
        def users_likes_tracks(self):
            raise RuntimeError("OAuth private")

    with pytest.raises(OperationError) as err:
        export_yandex(Failing())
    assert err.value.code == "yandex_read"
    assert "private" not in str(err.value)


def test_cli_preview_writes_only_the_review_and_requires_separate_confirmed_apply(
    tmp_path, monkeypatch, capsys
):
    from zvuk_client.migration import main

    source = tmp_path / "source.json"
    overrides = tmp_path / "overrides.json"
    report = tmp_path / "review.json"
    source.write_text(json.dumps(SOURCE))
    overrides.write_text(json.dumps({"1": None}))
    monkeypatch.setenv("ZVUK_TOKEN", "never-in-review")
    assert (
        main(["--input", str(source), "--overrides", str(overrides), "--report", str(report)]) == 0
    )
    assert json.loads(report.read_text())["likes"] == []
    assert "never-in-review" not in report.read_text()
    assert main(["--apply", str(report)]) != 0
    assert not list(tmp_path.glob("*.sqlite*"))
    monkeypatch.delenv("ZVUK_TOKEN")
    assert main(["--apply", str(report), "--confirm"]) != 0
    monkeypatch.delenv("YANDEX_MUSIC_TOKEN", raising=False)
    assert main(["--from-yandex", "--export", str(source)]) != 0
    assert json.loads(source.read_text()) == SOURCE
    assert "never-in-review" not in capsys.readouterr().err
