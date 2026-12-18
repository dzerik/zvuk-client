"""Public music objects preserve identity, order and verified account writes."""

from __future__ import annotations

import httpx
import pytest

from zvuk_client import Artist, Client, OperationError, PersonalAuthError, Track

from .test_api import TOKEN, mock

ARTIST = {"id": 5, "title": "AC/DC"}
ALBUM = {
    "id": 13,
    "title": "Back in Black",
    "artists": [ARTIST],
    "image": {"src": "https://cdn-image.zvuk.com/13.jpg"},
}
SONG = {
    "id": 42,
    "title": "Hells Bells",
    "artists": [ARTIST],
    "release": ALBUM,
    "duration": 312,
    "hasFlac": True,
}
LIST = {"id": 18, "title": "Rock", "tracks": [{"id": 42}, {"id": "42"}], "isPublic": False}


def reply(**data):
    return httpx.Response(200, json={"data": data})


async def test_typed_music_and_duplicate_ids():
    calls = []
    data = reply(
        getTracks=[SONG],
        getArtists=[{**ARTIST, "popularTracks": [SONG]}],
        getReleases=[{**ALBUM, "tracks": [SONG]}],
        getPlaylists=[LIST],
    )
    async with Client(transport=mock(calls, data)) as client:
        song = await client.get_track(42)
        assert isinstance(song, Track) and song.id == "42"
        assert song.artists == (Artist("5", "AC/DC"),)
        assert song.has_flac is True and song.duration == 312
        assert song.release.title == "Back in Black" and song.cover.endswith("/13.jpg")
        assert await client.get_tracks([42, "42"]) == (song, song)
        artist = await client.get_artist(5, with_popular_tracks=True)
        assert artist.popular_tracks == (song,)
        assert calls[-1][1]["variables"]["withPopTracks"] is True
        assert (await client.get_release(13)).tracks == (song,)
        playlist = await client.get_playlist(18)
        assert playlist.track_ids == ("42", "42") and not playlist.is_public
        with pytest.raises(OperationError):
            await client.get_track(999)


async def test_music_search_preserves_mixed_ranking():
    data = reply(
        quickSearch={
            "content": [
                dict(ARTIST, __typename="Artist"),
                dict(SONG, __typename="Track"),
                dict(LIST, __typename="Playlist"),
                dict(ALBUM, __typename="Release"),
                {"__typename": "Episode"},
            ]
        }
    )
    calls = []
    async with Client(transport=mock(calls, data)) as client:
        results = await client.search(" AC/DC ", limit=5)
        assert results.items == (
            results.artists[0],
            results.tracks[0],
            results.playlists[0],
            results.releases[0],
        )
        assert calls[-1][1]["variables"] == {"query": "AC/DC", "limit": 5}
        with pytest.raises(OperationError):
            await client.search("  ")
        with pytest.raises(OperationError):
            await client.search("artist", limit=True)
        assert len(calls) == 1


@pytest.mark.parametrize(
    "method,group,field",
    [
        ("like_track", "collection", "addItem"),
        ("unlike_track", "collection", "removeItem"),
        ("hide_track", "hidden_collection", "addItem"),
        ("unhide_track", "hidden_collection", "removeItem"),
    ],
)
async def test_track_actions_check_account_and_send_one_mutation(method, group, field):
    calls = []
    async with Client(transport=mock(calls)) as guest:
        with pytest.raises(PersonalAuthError):
            await getattr(guest, method)(42)
    async with Client(TOKEN, transport=mock(calls, reply(**{group: {field: True}}))) as user:
        await getattr(user, method)(42)
    assert len(calls) == 1
    assert calls[0][0] == TOKEN and calls[0][1]["variables"] == {"id": "42", "type": "track"}
    assert field in calls[0][1]["query"]
