"""Sync APIs must share the same requests, response models and write guards."""

from __future__ import annotations

import asyncio
import inspect
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from zvuk_client import Client, OperationError, PersonalAuthError, SyncClient, Track, operations

from .test_api import TOKEN, mock
from .test_tiny_stream import CDN, api
from .test_typed_client import SONG, reply


def test_script_reuses_loop_and_closes_it():
    loops = []

    def handler(req):
        loops.append(asyncio.get_running_loop())
        if req.url.path.endswith("/profile"):
            return httpx.Response(200, json={"result": {"token": "guest"}})
        return reply(getTracks=[SONG])

    with SyncClient(transport=httpx.MockTransport(handler)) as client:
        track = client.get_track(42)
        assert isinstance(track, Track) and track.title == "Hells Bells"
        assert client.get_tracks([42, 42]) == (track, track)
        assert len(set(loops)) == 1 and not loops[0].is_closed()
        with ThreadPoolExecutor(1) as pool, pytest.raises(OperationError):
            pool.submit(client.get_track, 42).result()
        assert len(loops) == 3
    assert loops[0].is_closed()
    client.close()
    with pytest.raises(OperationError) as err:
        client.get_track(42)
    assert err.value.code == "client_closed"


def test_operations_guards_and_lazy_iteration():
    calls = []
    with SyncClient(transport=mock(calls)) as client:
        assert all(callable(getattr(client.api, op.method)) for op in operations.values())
        assert not inspect.iscoroutinefunction(client.api.playlist_page)
        rows = client.playlist_tracks(18, page_size=30)
        assert calls == []
        assert next(rows).id == "1"
        assert len(calls) == 1
        assert len(list(rows)) == 146
        assert (
            client.api.playlist_page(ids=[18], limit=3, offset=0)["getPlaylists"][0]["id"] == "18"
        )
        with pytest.raises(PersonalAuthError):
            client.like_track(42)
    with SyncClient(TOKEN, transport=mock([])) as client:
        with pytest.raises(OperationError) as e:
            client.execute("readAllNotifications")
        assert e.value.code == "confirmation_required"


def test_sync_audio_and_account():
    def media(req):
        assert "x-auth-token" not in req.headers
        return httpx.Response(200, content=b"audio", headers={"Content-Type": "audio/mpeg"})

    with SyncClient(
        TOKEN, transport=api([], {"stream": CDN}), media_transport=httpx.MockTransport(media)
    ) as client:
        assert client.account.validate()
        stream = client.tracks.stream(42, source="tiny")
        assert stream.url == CDN and CDN not in repr(stream)
        assert stream.source == "tiny" and stream.quality == "high"
        assert list(stream.iter_bytes(chunk_size=2)) == [b"au", b"di", b"o"]
        assert client.get_direct_stream_url(42) == CDN
    with pytest.raises(OperationError):
        list(stream.iter_bytes())


@pytest.mark.parametrize("explicit", [True, False])
def test_partial_audio_closes_response(explicit):
    closed = []

    class Media(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"au"
            yield b"dio"

        async def aclose(self):
            closed.append(True)

    def media(req):
        return httpx.Response(200, stream=Media(), headers={"Content-Type": "audio/mpeg"})

    with SyncClient(
        TOKEN, transport=api([], {"stream": CDN}), media_transport=httpx.MockTransport(media)
    ) as client:
        stream = client.tracks.stream(42, source="tiny")
        chunks = stream.iter_bytes(chunk_size=2)
        assert next(chunks) == b"au"
        assert not closed
        if explicit:
            chunks.close()
            assert closed == [True]
    assert closed == [True]
    chunks.close()
    assert closed == [True]


async def test_sync_in_running_loop_fails_before_network():
    with pytest.raises(OperationError) as error:
        SyncClient(language="ru")
    assert error.value.code == "sync_in_async" and "await" in str(error.value)
    async with Client(transport=mock([], reply(getTracks=[SONG]))) as client:
        assert (await client.get_track("42")).title == "Hells Bells"
