"""Static checks for public signatures. Run mypy on this file."""

from typing import Any, assert_type

from zvuk_client import (
    Artist,
    Client,
    Playlist,
    Release,
    SearchResults,
    SyncAudioStream,
    SyncClient,
    Track,
)


def use_script() -> None:
    with SyncClient() as s:
        assert_type(s.get_track("1"), Track)
        assert_type(s.get_release("1"), Release)
        assert_type(s.get_artist("1"), Artist)
        assert_type(s.get_playlist("1"), Playlist)
        assert_type(s.search("AC/DC", limit=3), SearchResults)
        assert_type(s.api.get_tracks(ids=[1]), dict[str, Any])
        assert_type(s.tracks.stream("42"), SyncAudioStream)
        assert_type(s.login.wait(), str)
        assert_type(s.account.validate(), str)
        s.like_track(1)
        for track in s.playlist_tracks(1):
            assert_type(track, Track)
        assert_type(s.get_direct_stream_url(1, quality="flac"), str)


async def use_client() -> None:
    async with Client() as c:
        assert_type(await c.get_track(1), Track)
        async for track in c.playlist_tracks(1):
            assert_type(track, Track)
        assert_type(await c.get_playlist("18"), Playlist)
        assert_type(await c.get_release("13"), Release)
        assert_type(await c.search("AC/DC"), SearchResults)
