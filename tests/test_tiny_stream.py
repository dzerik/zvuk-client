"""Authenticated Tiny audio retains the same media boundary as GraphQL."""

from __future__ import annotations

import httpx
import pytest

from zvuk_client import Client, OperationError, PersonalAuthError, TrackUnavailable

from .test_api import TOKEN, USER

CDN = "https://cdn66.zvuk.com/music?private=test"


def api(calls, *replies):
    pending = iter(replies)

    def serve(request):
        if request.url.path == "/api/tiny/profile":
            return httpx.Response(200, json={"result": USER})
        assert request.headers["x-auth-token"] == TOKEN
        if request.url.path == "/api/v1/graphql":
            return httpx.Response(
                200,
                json={
                    "data": {"mediaContents": [{"id": "42", "stream": {"high": CDN + "-graphql"}}]}
                },
            )
        assert request.url.path == "/api/tiny/track/stream"
        calls.append(dict(request.url.params))
        return httpx.Response(200, json={"result": next(pending)})

    return httpx.MockTransport(serve)


async def test_tiny_stream_renewal_uses_same_source_and_quality(caplog):
    urls, calls = [], []

    def media(req):
        assert "x-auth-token" not in req.headers
        urls.append(str(req.url))
        if len(urls) == 1:
            return httpx.Response(403)
        return httpx.Response(200, content=b"audio", headers={"Content-Type": "audio/mpeg"})

    caplog.set_level("INFO")
    async with Client(
        TOKEN,
        transport=api(calls, {"stream": CDN}, {"stream": CDN + "-new"}),
        media_transport=httpx.MockTransport(media),
    ) as c:
        first = await c.tracks.stream(42)
        track = await c.tracks.stream(42, source="tiny")
        assert track.source == "tiny" and first.source == "graphql" and track.url != first.url
        assert await c.get_direct_stream_url(42) == CDN
        assert [chunk async for chunk in track.iter_bytes()] == [b"audio"]
        assert calls == [{"id": "42", "quality": "high"}] * 2
        assert urls == [CDN, CDN + "-new"]
        assert CDN not in repr(track) + caplog.text


@pytest.mark.parametrize(
    "reply",
    [
        {"stream": "https://other.invalid/private"},
        {"stream": CDN, "preview": CDN},
        {"stream": CDN, "is_preview": True},
        {"stream": CDN, "quality": "mid"},
        {"stream": CDN, "drm": True},
        {"stream": CDN, "id": "24"},
        {},
        {"stream": False},
    ],
)
async def test_tiny_never_downgrades_or_uses_foreign_links(reply):
    async with Client(TOKEN, transport=api([], reply)) as c:
        with pytest.raises(TrackUnavailable):
            await c.tracks.stream("42", source="tiny", quality="flac")


async def test_tiny_is_explicit_and_personal_only():
    async with Client() as guest:
        with pytest.raises(PersonalAuthError):
            await guest.get_direct_stream_url(42)
    async with Client(TOKEN, transport=api([], {"stream": CDN, "quality": "flac"})) as c:
        for quality in ("preview", "hls"):
            with pytest.raises(OperationError):
                await c.tracks.stream(42, source="tiny", quality=quality)
        stream = await c.tracks.stream(42, source="tiny", quality="flac")
        assert stream.format == "flac" and not stream.is_preview
