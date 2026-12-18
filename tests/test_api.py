"""Public SDK contracts with no real network, accounts or speakers."""

import json
from pathlib import Path

import httpx
import pytest
from graphql import OperationDefinitionNode, parse

from zvuk_client import Client, OperationError, PersonalAuthError, PersonalError, Track, operations

from .test_zvuk_personal import TOKEN, USER


def mock(calls, response=None, *, omitted=()):
    def handle(request):
        token = request.headers.get("x-auth-token")
        if request.url.path == "/api/tiny/profile":
            assert token in (None, TOKEN)
            return httpx.Response(200, json={"result": USER if token else {"token": "guest"}})
        assert request.url == "https://zvuk.com/api/v1/graphql"
        payload = json.loads(request.content)
        assert TOKEN not in str(payload)
        calls.append((token, payload))
        if response is not None:
            return response
        v = payload["variables"]
        tracks = [
            {
                "id": str(i % 12 + 1),
                "title": f"№{i}",
                "artists": [{"id": "5", "title": "AC/DC"}],
                "duration": 300,
                "release": {
                    "id": "13",
                    "title": "A",
                    "image": {"src": "https://cdn-image.zvuk.com/a.jpg"},
                },
            }
            for i in range(v["offset"], min(147, v["offset"] + v["limit"]))
            if i not in omitted
        ]
        return httpx.Response(
            200,
            json={"data": {"getPlaylists": [{"id": "18", "trackCount": 147, "tracks": tracks}]}},
        )

    return httpx.MockTransport(handle)


def test_documents_and_methods_correspond():
    assert len(operations) == 155
    assert sum(o.kind == "mutation" for o in operations.values()) == 24
    roots = set()
    for name, op in operations.items():
        doc = parse(
            (Path(__file__).parents[1] / "src/zvuk_client/operations" / op.filename).read_text()
        )
        (definition,) = [d for d in doc.definitions if isinstance(d, OperationDefinitionNode)]
        assert definition.name.value == name
        assert op.kind == definition.operation.value
        assert op.write == (
            op.kind == "mutation"
            or name
            in {
                "synthesisPlaylistBuild",
                "startOnboarding",
                "getGenerativePlaylist",
                "remakeGenerativePlaylist",
            }
        )
        assert callable(getattr(Client().api, op.method))
        roots.update((op.kind, f.name.value) for f in definition.selection_set.selections)
    assert len(roots) == 65


@pytest.mark.parametrize("token", [TOKEN, None])
async def test_whole_playlist_preserves_duplicates_and_order(token):
    calls = []
    async with Client(token=token, transport=mock(calls)) as client:
        tracks = [t async for t in client.playlist_tracks("18", page_size=48)]
    assert len(tracks) == 147 and isinstance(tracks[0], Track)
    assert tracks[0].id == tracks[12].id and tracks[-1].title == "№146"
    assert tracks[0].artists[0].title == "AC/DC" and tracks[0].cover.endswith("/a.jpg")
    assert [p["variables"]["offset"] for _, p in calls] == [0, 48, 96, 144]
    assert all(t == (token or "guest") for t, _ in calls)
    assert all("query playlistPage(" in p["query"] for _, p in calls)


async def test_local_checks_and_write_guards_before_any_request():
    def deny(_):
        pytest.fail("No network expected")

    async with Client(transport=httpx.MockTransport(deny)) as client:
        for name, v in [
            ("../search", {}),
            ("getPlaylistTracks", {}),
            ("getPlaylistTracks", {"id": None}),
            ("getPlaylistTracks", {"id": "7", "offset": True}),
            ("getPlaylistTracks", {"id": "7", "unknown": 1}),
            ("getStream", {"ids": [None]}),
            ("getStream", {"ids": "1"}),
            ("search", {"limit": 2**32}),
        ]:
            with pytest.raises(OperationError):
                await client.execute(name, v)
        with pytest.raises(PersonalAuthError):
            await client.api.read_all_notifications(confirm=True)
        with pytest.raises(PersonalAuthError):
            _ = client.account
    async with Client(token=TOKEN, transport=httpx.MockTransport(deny)) as client:
        for name, values in [
            ("readAllNotifications", {}),
            ("synthesisPlaylistBuild", {"firstAuthorId": "1", "secondAuthorId": "2"}),
        ]:
            with pytest.raises(OperationError):
                await client.execute(name, values)
        with pytest.raises(OperationError):
            await client.execute("readAllNotifications", confirm=1)


async def test_null_and_omission_are_distinct():
    calls = []
    async with Client(
        transport=mock(calls, httpx.Response(200, json={"data": {"search": {}}}))
    ) as client:
        await client.api.search(query="AC/DC", track_cursor=None)
    assert calls[0][1]["variables"] == {"query": "AC/DC", "trackCursor": None}


async def test_no_retry_or_guest_fallback_on_mutation():
    calls = []
    async with Client(
        token=TOKEN, transport=mock(calls, httpx.Response(503, text=TOKEN))
    ) as client:
        with pytest.raises(PersonalError) as err:
            await client.api.read_all_notifications(confirm=True)
    assert TOKEN not in str(err.value)
    assert len(calls) == 1 and calls[0][0] == TOKEN


async def test_malformed_playlist_is_not_a_valid_end():
    async with Client(
        transport=mock([], httpx.Response(200, json={"data": {"playlistTracks": None}}))
    ) as client:
        with pytest.raises(OperationError):
            await anext(client.playlist_tracks("1"))


def test_track_does_not_expose_untrusted_urls():
    track = Track.from_graphql(
        {"id": "5", "title": "test", "release": {"image": {"src": "https://example.org/a.jpg"}}}
    )
    assert track.cover is None


async def test_generic_operations_keep_opaque_ids_without_reflecting_token():
    data = {"profiles": [{"id": "uuid-id", "values": [TOKEN, {"name": TOKEN}]}]}
    async with Client(
        token=TOKEN, transport=mock([], httpx.Response(200, json={"data": data}))
    ) as client:
        value = await client.api.get_profiles(ids=["uuid-id"])
    assert value["profiles"][0]["id"] == "uuid-id"
    assert TOKEN not in str(value)


async def test_sparse_playlist_advances_over_missing_positions():
    calls = []
    missing = {33, 43, 122}
    async with Client(transport=mock(calls, omitted=missing)) as client:
        titles = [t.title async for t in client.playlist_tracks("18", page_size=48)]
    assert titles == [f"№{i}" for i in range(147) if i not in missing]
    assert [p["variables"]["offset"] for _, p in calls] == [0, 48, 96, 144]


async def test_hidden_entire_middle_page():
    async with Client(transport=mock([], omitted=range(48, 96))) as client:
        titles = [t.title async for t in client.playlist_tracks("18", page_size=48)]
    assert len(titles) == 99 and titles[48] == "№96"
