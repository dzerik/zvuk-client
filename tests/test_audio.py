"""Public playback contracts, with separate account and audio transports."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from zvuk_client import Client, OperationError, TrackUnavailable, TransportError

from .test_api import TOKEN, mock

URL = "https://cdn66.zvuk.com/audio"
PREVIEW = URL + "/sample"


def source(*, hls=None, **fields):
    item = {
        "id": "42",
        "__typename": "Track",
        "duration": 208,
        "stream": fields,
        "streamV3": {"hls": hls},
    }
    return httpx.Response(200, json={"data": {"mediaContents": [item]}})


async def collect(stream, **kwargs):
    return b"".join([chunk async for chunk in stream.iter_bytes(**kwargs)])


async def test_guest_may_only_get_explicit_preview():
    api = mock([], source(high=URL, mid=PREVIEW, preview=PREVIEW))
    async with Client(transport=api) as client:
        sample = await client.tracks.stream(42, allow_preview=True)
        assert sample.is_preview and sample.quality == "preview" and sample.url == PREVIEW


async def test_signed_metadata_range_cache_and_close():
    calls = []
    expires = datetime.now(UTC) + timedelta(hours=1)
    api = mock(
        calls,
        source(high=URL + "?key=private", mid=PREVIEW, preview=PREVIEW, expire=expires.isoformat()),
    )

    def cdn(req):
        assert req.headers["range"] == "bytes=1-3"
        assert not {"x-auth-token", "x-device-id", "authorization", "cookie"}.intersection(
            req.headers
        )
        return httpx.Response(206, content=b"bcd", headers={"content-range": "bytes 1-3/8"})

    async with Client(TOKEN, transport=api, media_transport=httpx.MockTransport(cdn)) as client:
        streams = await asyncio.gather(*(client.tracks.stream("42") for _ in range(10)))
        assert len(calls) == 1
        stream = streams[0]
        assert "private" not in repr(stream)
        assert stream.duration == 208 and stream.expires_at == expires
        assert stream.format == "mp3" and stream.quality == "high" and not stream.is_preview
        assert [x async for x in stream.iter_bytes(start=1, end=3, chunk_size=2)] == [b"bc", b"d"]
        client.tracks.clear_cache()
        await client.tracks.stream(42)
        assert len(calls) == 2
    with pytest.raises(OperationError):
        await collect(stream)


async def test_no_implicit_preview_or_drm_even_from_cache():
    api = mock([], source(mid=PREVIEW, high=PREVIEW, preview=PREVIEW, flacdrm=URL + "/protected"))
    async with Client(TOKEN, transport=api) as client:
        assert (await client.tracks.stream(42, allow_preview=True)).is_preview
        with pytest.raises(TrackUnavailable):
            await client.tracks.stream(42)
        with pytest.raises(TrackUnavailable):
            await client.account.stream("42")
        with pytest.raises(TrackUnavailable):
            await client.tracks.stream(42, quality="flac")


async def test_flac_and_selected_quality():
    api = mock([], source(mid=URL, flac=URL + "/lossless"))
    async with Client(TOKEN, transport=api) as client:
        assert (await client.tracks.stream(42)).quality == "mid"
        assert (await client.tracks.stream(42, quality="flac")).format == "flac"
        with pytest.raises(TrackUnavailable):
            await client.tracks.stream(42, quality="high")


@pytest.mark.parametrize(
    "target",
    [
        "http://cdn.zvuk.com/file",
        "https://cdn.zvuk.com@invalid.com/a",
        "https://localhost/a",
        "https://cdn.zvuk.com:8080/a",
        "https://cdn.zvuk.com.evil/a",
    ],
)
async def test_cross_origin_redirect_rejected(target):
    def cdn(req):
        assert req.url.host == "cdn66.zvuk.com"
        return httpx.Response(302, headers={"Location": target})

    async with Client(
        TOKEN, transport=mock([], source(high=URL)), media_transport=httpx.MockTransport(cdn)
    ) as client:
        with pytest.raises(OperationError):
            await collect(await client.tracks.stream(42))


async def test_refresh_only_once_on_denial():
    calls = []

    def cdn(req):
        return httpx.Response(403)

    async with Client(
        TOKEN,
        transport=mock(calls, source(high=URL + "?sig=private")),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        stream = await client.tracks.stream(42)
        with pytest.raises(TransportError) as err:
            await collect(stream)
        assert err.value.status == 403 and "private" not in str(err.value)
        assert len(calls) == 2


@pytest.mark.parametrize(
    "status,header", [(200, ""), (206, "bytes 0-1/4"), (206, "bytes 1-3/4"), (206, "bytes 1-2/2")]
)
async def test_no_silent_range_corruption(status, header):
    def cdn(req):
        return httpx.Response(status, content=b"ok", headers={"Content-Range": header})

    async with Client(
        TOKEN, transport=mock([], source(high=URL)), media_transport=httpx.MockTransport(cdn)
    ) as client:
        with pytest.raises(OperationError):
            await collect(await client.tracks.stream(42), start=1, end=2)


async def test_hls_master_initialization_ranges_and_cookie_isolation():
    assets = {
        "/audio": "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=200000\nvod/index.m3u8\n",
        "/vod/index.m3u8": '#EXTM3U\n#EXT-X-MAP:URI="init"\n#EXTINF:3,\n#EXT-X-BYTERANGE:2@0\nfile\n#EXTINF:3,\n#EXT-X-BYTERANGE:2\nfile\n#EXT-X-ENDLIST\n',
        "/vod/init": "head",
    }

    def cdn(req):
        assert "cookie" not in req.headers
        if req.url.path == "/vod/file":
            r = req.headers["range"][6:]
            assert r in {"0-1", "2-3"}
            return httpx.Response(
                206,
                content=b"ab" if r == "0-1" else b"cd",
                headers={"Content-Range": f"bytes {r}/4"},
            )
        return httpx.Response(
            200, content=assets[req.url.path], headers={"Set-Cookie": "token=private"}
        )

    async with Client(
        TOKEN, transport=mock([], source(hls=URL)), media_transport=httpx.MockTransport(cdn)
    ) as client:
        stream = await client.tracks.stream(42)
        assert stream.format == "hls"
        assert await collect(stream) == b"headabcd"


@pytest.mark.parametrize(
    "manifest",
    [
        "garbage",
        "#EXTM3U\n#EXTINF:2,\nfile",
        '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key"\n#EXTINF:2,\nfile\n#EXT-X-ENDLIST',
    ],
)
async def test_unsupported_hls_never_fetches_key_or_partial_data(manifest):
    def cdn(req):
        assert str(req.url) == URL
        return httpx.Response(200, content=manifest)

    async with Client(
        TOKEN, transport=mock([], source(hls=URL)), media_transport=httpx.MockTransport(cdn)
    ) as client:
        with pytest.raises(OperationError):
            await collect(await client.tracks.stream(42))


async def test_guest_requires_explicit_preview():
    from zvuk_client import PersonalAuthError

    async with Client() as client:
        with pytest.raises(PersonalAuthError):
            await client.tracks.stream("42")


async def test_refresh_replaces_the_original_cached_resolution():
    calls = []

    async def api(req):
        url = URL + ("/new" if calls else "/old")
        return await mock(calls, source(high=url)).handle_async_request(req)

    def cdn(req):
        if req.url.path.endswith("/old"):
            return httpx.Response(410)
        return httpx.Response(200, content=b"audio")

    async with Client(
        TOKEN, transport=httpx.MockTransport(api), media_transport=httpx.MockTransport(cdn)
    ) as client:
        stream = await client.tracks.stream(42)
        assert await collect(stream) == b"audio"
        assert (await client.tracks.stream(42)).url == URL + "/new"
        assert len(calls) == 2


async def test_cache_respects_provider_ttl_and_upper_bound(monkeypatch):
    from types import SimpleNamespace

    from zvuk_client import audio

    now = 0
    monkeypatch.setattr(audio, "time", SimpleNamespace(monotonic=lambda: now))
    calls = []
    api = mock(calls, source(high=URL, expireDelta=90))
    async with Client(TOKEN, transport=api) as client:
        await client.tracks.stream(42)
        now = 59
        await client.tracks.stream(42)
        assert len(calls) == 1
        now = 61
        await client.tracks.stream(42)
        assert len(calls) == 2
    async with Client(TOKEN, transport=mock(calls, source(high=URL, expireDelta=3))) as client:
        await client.tracks.stream(42)
        await client.tracks.stream(42)
        assert len(calls) == 4


async def test_refresh_cannot_substitute_sample():
    calls = []

    async def api(req):
        item = source(preview=PREVIEW, mid=PREVIEW) if calls else source(high=URL)
        return await mock(calls, item).handle_async_request(req)

    async with Client(
        TOKEN,
        transport=httpx.MockTransport(api),
        media_transport=httpx.MockTransport(lambda req: httpx.Response(401)),
    ) as client:
        stream = await client.tracks.stream(42, allow_preview=True)
        with pytest.raises(TrackUnavailable):
            await collect(stream)


async def test_no_replay_after_first_hls_segment():
    calls = []

    def cdn(req):
        if str(req.url) == URL:
            return httpx.Response(
                200, content="#EXTM3U\n#EXTINF:1,\npart1\n#EXTINF:1,\npart2\n#EXT-X-ENDLIST"
            )
        if req.url.path == "/part1":
            return httpx.Response(200, content=b"part one")
        return httpx.Response(403)

    async with Client(
        TOKEN, transport=mock(calls, source(hls=URL)), media_transport=httpx.MockTransport(cdn)
    ) as client:
        stream = await client.tracks.stream(42)
        chunks = stream.iter_bytes()
        assert await anext(chunks) == b"part one"
        with pytest.raises(TransportError):
            await anext(chunks)
        assert len(calls) == 1


async def test_early_close_releases_http_response():
    class Body(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"abc"
            yield b"def"

        async def aclose(self):
            self.closed = True

    body = Body()
    async with Client(
        TOKEN,
        transport=mock([], source(high=URL)),
        media_transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=body)),
    ) as client:
        stream = await client.tracks.stream(42)
        reader = stream.iter_bytes(chunk_size=3)
        assert await anext(reader) == b"abc"
        await reader.aclose()
        assert body.closed


async def test_media_exception_hides_url_and_preserves_language():
    def cdn(req):
        raise httpx.ReadTimeout("private", request=req)

    async with Client(
        TOKEN,
        language="ru",
        transport=mock([], source(high=URL)),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        with pytest.raises(TransportError) as err:
            await collect(await client.tracks.stream(42))
        assert err.value.__context__ is None and err.value.code == "timeout"
        assert str(err.value) == err.value.translate("ru") and "private" not in str(err.value)


async def test_media_http_logging_does_not_expose_signed_link(caplog):
    import logging

    caplog.set_level(logging.INFO, logger="httpx")
    api = mock([], source(high=URL + "?signature=do-not-log"))
    cdn = httpx.MockTransport(lambda req: httpx.Response(200, content=b"audio"))
    async with Client(TOKEN, transport=api, media_transport=cdn) as client:
        assert await collect(await client.tracks.stream(42)) == b"audio"
    assert "do-not-log" not in caplog.text


async def test_auto_skips_unusable_high_source():
    api = mock([], source(high="https://invalid.example/file", mid=URL))
    async with Client(TOKEN, transport=api) as client:
        stream = await client.tracks.stream(42)
        assert stream.quality == "mid" and stream.url == URL


async def test_audio_does_not_deliver_html_error_page_with_success_status():
    api = mock([], source(high=URL))
    cdn = httpx.MockTransport(
        lambda req: httpx.Response(
            200, headers={"Content-Type": "text/html; charset=utf-8"}, content=b"<html>Login</html>"
        )
    )
    async with Client(TOKEN, transport=api, media_transport=cdn) as client:
        with pytest.raises(OperationError):
            await collect(await client.tracks.stream(42))


async def test_signed_url_expiry_before_first_read():
    calls = []

    async def api(req):
        expired = not calls
        when = datetime.now(UTC) + timedelta(seconds=-5 if expired else 120)
        item = source(high=URL + ("/expired" if expired else "/valid"), expire=when.isoformat())
        return await mock(calls, item).handle_async_request(req)

    def cdn(req):
        assert req.url.path.endswith("/valid")
        return httpx.Response(200, content=b"audio")

    async with Client(
        TOKEN, transport=httpx.MockTransport(api), media_transport=httpx.MockTransport(cdn)
    ) as client:
        assert await collect(await client.tracks.stream(42)) == b"audio"
        assert len(calls) == 2


@pytest.mark.parametrize(
    "kwargs", [{"start": -1}, {"end": True}, {"start": 10, "end": 9}, {"chunk_size": 0}]
)
async def test_invalid_span_rejected_before_fetch(kwargs):
    api = mock([], source(high=URL))
    cdn = httpx.MockTransport(lambda req: pytest.fail("Invalid range sent"))
    async with Client(TOKEN, transport=api, media_transport=cdn) as client:
        with pytest.raises(OperationError) as err:
            await collect(await client.tracks.stream(42), **kwargs)
        assert err.value.code == "invalid_range"
