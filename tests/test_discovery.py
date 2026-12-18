import json

import httpx
import pytest

from zvuk_client import Client, OperationError

from .test_zvuk_personal import TOKEN, USER, body, data, session


async def test_grid_join_cache_and_safe_navigation():
    urls = []

    def reply(request):
        if request.url.path.endswith("profile"):
            return httpx.Response(200, json={"result": {"token": "guest"}})
        urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "result": {
                    "page": {
                        "sections": [
                            {"header": {"title": "Hits"}},
                            {
                                "data": [
                                    {"id": 2, "type": "playlist"},
                                    {"id": 3, "type": "track"},
                                    {"id": 4, "type": "track"},
                                    {"id": 5, "type": "situation_mood"},
                                ]
                            },
                        ]
                    },
                    "playlists": {"2": {"id": 2, "title": "Mix"}},
                    "tracks": {"4": {"id": 4, "title": "Title", "artist_names": ["Artist"]}},
                    "situation_moods": {
                        "5": {
                            "id": 5,
                            "title": "Rock",
                            "action": {"url": "/sapi/grid?name=rock_grid"},
                        }
                    },
                }
            },
        )

    async with Client(transport=httpx.MockTransport(reply)) as client:
        d = client.catalogue.discover
        block = (await d.grid("main"))["sections"][0]
        assert block["title"] == "Hits"
        assert [r["id"] for r in block["items"]] == ["2", "4", "rock_grid"]
        assert block["items"][1]["artists"] == ["Artist"]
        block["items"].clear()
        assert (await d.grid("main"))["sections"][0]["items"]
        with pytest.raises(OperationError):
            await d.grid("https://invalid")
        assert urls == ["https://zvuk.com/sapi/grid?name=zvuk_grid_main"]


async def test_radio_and_related():
    def reply(r):
        if r.method == "GET":
            return httpx.Response(200, json={"result": {"token": "guest"}})
        q = json.loads(r.content)["query"]
        station = {"name": "Test", "id": "37", "source": ["https://media.example.org/stream.mp3"]}
        return httpx.Response(
            200,
            json=data(
                **(
                    {"relatedTracks": [{"id": 8}]}
                    if "relatedTracks" in q
                    else {
                        "getRadioStations" if "getRadioStations(" in q else "radioStations": [
                            station
                        ]
                    }
                )
            ),
        )

    async with Client(transport=httpx.MockTransport(reply)) as c:
        d = c.catalogue.discover
        assert (await d.related("1"))[0]["id"] == "8"
        assert "source" not in (await d.stations())[0]
        assert (await d.station("37"))["source"][0].endswith(".mp3")
        with pytest.raises(OperationError):
            await d.station("42")


async def test_wave_feedback_and_filters():
    event = {"trackId": "8", "trackDuration": 210, "playDuration": 20, "isSkipped": True}
    async with session(
        data(personalWaveContent=[{"id": 7, "canonicalTrackId": 1}]), data(hidden_collection={})
    ) as (account, calls):
        track = (
            await account.flow(
                options={"mood": 0.3, "genres": ["rock"], "vocal": 0}, feedback=event
            )
        )["tracks"][0]
        assert track["canonical_id"] == "1"
        assert body(calls[1])["variables"] == {
            "options": {
                "mood": "energy:0.5,fun:0.3",
                "genre": [{"name": "rock", "type": "LVL1"}],
                "vocal": 0,
            },
            "contentInput": event,
        }
        with pytest.raises(OperationError):
            await account.flow(options={"energy": 1.1})
        with pytest.raises(OperationError):
            await account.flow(feedback=dict(event, playDuration=-1))
        assert len(calls) == 3


async def test_gigamix_is_explicit_and_paged():
    async with session(
        data(
            getGenerativePlaylist={
                "playlistName": "Metal",
                "cursor": "next",
                "tracks": [{"id": 12}],
            }
        ),
        data(getGenerativePlaylistPagination={"tracks": [{"id": 13}]}),
    ) as (account, calls):
        with pytest.raises(OperationError):
            await account.gigamix("rock")
        assert not calls
        page = await account.gigamix("rock", confirm=True)
        assert page["title"] == "Metal" and page["tracks"][0]["id"] == "12"
        assert (await account.gigamix(cursor=page["cursor"]))["tracks"][0]["id"] == "13"
        assert body(calls[-1])["variables"]["cursor"] == "next"


async def test_atlas_isolated_cookie_no_redirect():
    island = "58ae76a0-db07-4d35-9b48-fb8ad08d4318"
    calls = []

    def reply(r):
        calls.append(r)
        if r.url.host == "zvuk.com":
            return httpx.Response(200, json={"result": USER})
        assert r.url.host == "atlas.zvuk.com" and "x-auth-token" not in r.headers
        assert TOKEN in r.headers["cookie"]
        if r.url.path.endswith("/map"):
            return httpx.Response(200, json={"islands": [{"id": island, "title": "Ambient"}]})
        return httpx.Response(302, headers={"location": "https://example.org"})

    async with Client(token=TOKEN, transport=httpx.MockTransport(reply)) as c:
        assert (await c.account.atlas())["islands"][0]["id"] == island
        with pytest.raises(OperationError):
            await c.account.atlas(island, wave=True)
        with pytest.raises(OperationError):
            await c.account.atlas(island)
        assert len([r for r in calls if r.url.host == "atlas.zvuk.com"]) == 2


async def test_empty_slots_preserve_indices_and_canonical_keys():
    from .test_api import mock

    response = httpx.Response(
        200,
        json=data(
            getPlaylists=[
                {
                    "id": "7",
                    "trackCount": 3,
                    "tracks": [{}, None, {"id": 11, "title": "Mix", "canonicalTrackId": 33}],
                }
            ]
        ),
    )
    async with Client(transport=mock([], response)) as c:
        rows = [row async for row in c.playlist_rows("7")]
        assert [r.page_index for r in rows] == [0, 1, 2]
        assert [r.track for r in rows[:2]] == [None, None]
        assert rows[2].track.canonical_id == "33"
        assert [t.id async for t in c.playlist_tracks("7")] == ["11"]


async def test_history_does_not_end_on_a_page_without_songs():
    async with session(
        data(listeningHistory=[{"mediaContent": {"id": 7, "__typename": "Episode"}}, {}]),
        data(
            listeningHistory=[
                {
                    "mediaContent": {"id": 7, "__typename": "Track"},
                    "lastListeningDttm": "2025-01-03T20:42:00Z",
                }
            ]
        ),
    ) as (account, calls):
        page = await account.history_page(limit=2)
        assert page == {"items": [], "next_offset": 2}
        page = await account.history_page(limit=2, offset=page["next_offset"])
        assert body(calls[-1])["variables"]["offset"] == 2
        assert page["items"] == [{"track_id": "7", "played_at": "2025-01-03T20:42:00Z"}]
        assert page["next_offset"] is None


async def test_rate_limit_blocks_later_requests_without_replaying_writes(monkeypatch):
    import asyncio

    async with session(
        httpx.Response(429, headers={"Retry-After": "4"}),
        data(hidden_collection={"tracks": [], "artists": []}),
    ) as (account, calls):
        from zvuk_client import PersonalError

        with pytest.raises(PersonalError):
            await account.hidden()
        waits = []

        async def stub(s):
            waits.append(s)

        monkeypatch.setattr(asyncio, "sleep", stub)
        await account.hidden()
        assert len(waits) == 1 and 3 <= waits[0] <= 4 and len(calls) == 3


async def test_atlas_does_not_change_personal_cookie_jar():
    island = "58ae76a0-db07-4d35-9b48-fb8ad08d4318"
    calls = []

    def reply(r):
        if r.url.host == "atlas.zvuk.com":
            calls.append(r.method)
            if r.method == "PUT":
                return httpx.Response(204)
            return httpx.Response(
                200,
                json={"tracks": [{"track_id": "71", "artist": "AC/DC"}], "next_cursor": "b"},
                headers={"Set-Cookie": "atlas_only=opaque; Domain=zvuk.com; Path=/; Secure"},
            )
        assert "atlas_only" not in r.headers.get("cookie", "")
        if r.method == "GET":
            return httpx.Response(200, json={"result": USER})
        return httpx.Response(200, json=data(hidden_collection={"tracks": [], "artists": []}))

    async with Client(token=TOKEN, transport=httpx.MockTransport(reply)) as c:
        page = await c.account.atlas(island, wave=True, confirm=True)
        assert page["tracks"][0]["id"] == "71" and page["cursor"] == "b"
        await c.account.atlas(island, wave=True, cursor="b")
        await c.account.hidden()
        assert calls == ["PUT", "GET", "GET"]
