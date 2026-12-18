"""Resolve a permitted track version and stream it in bounded chunks."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import AsyncGenerator, Collection
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from ssl import SSLContext
from typing import Any, Literal, get_args

import httpx

from . import _tiny as tiny
from . import zvuk_catalogue as catalog
from ._generated import Operations
from ._i18n import Localized
from ._media import Media, allowed
from ._probe import AudioInfo as AudioInfo
from .errors import OperationError, TransportError, api_call
from .zvuk_personal import PersonalAuthError, PersonalZvuk, TrackUnavailable, _full_mp3, _id

Quality = Literal["high", "mid", "flac", "hls", "preview"]
RequestedQuality = Literal["auto", "high", "mid", "flac", "hls", "preview"]
StreamSource = Literal["graphql", "tiny"]
Key = tuple[str, RequestedQuality, bool, StreamSource]


@dataclass(frozen=True, slots=True)
class AudioStream:
    """Short-lived link. Duration is the full track length in seconds, even for previews."""

    track_id: str
    url: str = field(repr=False)
    quality: Quality
    duration: int | None
    expires_at: datetime | None
    _key: Key = field(repr=False, compare=False)
    _owner: Tracks = field(repr=False, compare=False)
    _info: AudioInfo | None = field(default=None, repr=False, compare=False)

    @property
    def source(self) -> StreamSource:
        """Endpoint that supplied the link. Retained when refreshing it."""
        return self._key[3]

    @property
    def format(self) -> Literal["mp3", "flac", "hls"]:
        """Selected service variant. Use probe() to identify the actual audio."""
        if self.quality == "flac":
            return "flac"
        return "hls" if self.quality == "hls" else "mp3"

    @property
    def is_preview(self) -> bool:
        return self.quality == "preview"

    async def probe(self) -> AudioInfo:
        """Inspect a bounded sample without consuming a subsequent iter_bytes() call."""
        _, info = await self._owner._probe(self)
        return info

    def iter_bytes(
        self, *, start: int = 0, end: int | None = None, chunk_size: int = 65536
    ) -> AsyncGenerator[bytes, None]:
        """Read encoded audio. Byte offsets are inclusive and apply to files only."""
        return self._owner._read(self, start, end, chunk_size)


def _expiry(data: dict[str, Any]) -> datetime | None:
    expire = data.get("expire")
    if isinstance(expire, str):
        try:
            dt = datetime.fromisoformat(expire)
            if dt.tzinfo is not None:
                return dt.astimezone(UTC)
        except (ValueError, OverflowError):
            pass
    delta = data.get("expireDelta")
    if type(delta) is int and 0 <= delta <= 31536000:
        return datetime.now(UTC) + timedelta(seconds=delta)
    return None


def _select(
    track: dict[str, Any], quality: RequestedQuality, preview: bool, personal: bool
) -> tuple[Quality, str, datetime | None]:
    sources = catalog.obj(track.get("stream"))
    sample = sources.get("preview")
    if personal:
        mp3 = _full_mp3(sources, quality, accept=allowed)
        if mp3:
            return ("high" if mp3[0] == "high" else "mid"), mp3[1], _expiry(sources)
        flac = sources.get("flac")
        if (
            quality in ("auto", "flac")
            and isinstance(flac, str)
            and flac != sample
            and flac != sources.get("flacdrm")
            and allowed(flac)
        ):
            return "flac", flac, _expiry(sources)
        v3 = catalog.obj(track.get("streamV3"))
        hls = v3.get("hls")
        if quality in ("auto", "hls") and isinstance(hls, str) and hls != sample and allowed(hls):
            return "hls", hls, _expiry(v3)
    if preview and quality in ("auto", "preview") and isinstance(sample, str) and allowed(sample):
        return "preview", sample, _expiry(sources)
    raise TrackUnavailable("track_unavailable")


class Tracks(Localized):
    """Client-scoped resolver. Signed links never go to disk."""

    def __init__(
        self,
        api: Operations,
        account: PersonalZvuk | None,
        language: str,
        ssl_context: SSLContext | None,
        transport: httpx.AsyncBaseTransport | None,
    ):
        super().__init__(language)
        self._api = api
        self._account = account
        self._media = Media(language, ssl_context, transport)
        self._cache: OrderedDict[Key, tuple[float, AudioStream]] = OrderedDict()
        self._locks = tuple(asyncio.Lock() for _ in range(16))
        self._closed = False

    def clear_cache(self) -> None:
        """Forget all resolved links for this client."""
        self._cache.clear()

    async def aclose(self) -> None:
        self._closed = True
        self.clear_cache()
        await self._media.aclose()

    @api_call
    async def stream(
        self,
        track_id: str | int,
        *,
        quality: RequestedQuality = "auto",
        allow_preview: bool = False,
        source: StreamSource = "graphql",
    ) -> AudioStream:
        """Choose a full track by default. A preview must be explicitly permitted."""
        tid = _id(track_id)
        if quality not in get_args(RequestedQuality) or type(allow_preview) is not bool:
            raise OperationError("invalid_quality")
        if source not in get_args(StreamSource):
            raise OperationError("invalid_stream_source")
        if source == "tiny":
            if allow_preview or quality in ("preview", "hls"):
                raise OperationError("invalid_quality")
            if quality == "auto":
                quality = "high"
        if not allow_preview and quality == "preview":
            raise OperationError("invalid_quality")
        if self._account is None and not allow_preview:
            raise PersonalAuthError("auth_required")
        return await self._resolve((tid, quality, allow_preview, source))

    @api_call
    async def playable(
        self,
        track_id: str | int,
        *,
        supported: Collection[tuple[str, str]],
        allow_preview: bool = False,
    ) -> AudioStream:
        """Prefer lossless, high, mid, then HLS. Match (container, codec) from bytes."""
        tid = _id(track_id)
        if self._closed:
            raise OperationError("client_closed")
        if (
            type(allow_preview) is not bool
            or not isinstance(supported, Collection)
            or not supported
            or not all(
                isinstance(pair, tuple)
                and len(pair) == 2
                and all(isinstance(item, str) and item for item in pair)
                for pair in supported
            )
        ):
            raise OperationError("invalid_quality")
        if self._account is None and not allow_preview:
            raise PersonalAuthError("auth_required")
        track = await self._track(tid, "auto")
        order: tuple[Quality, ...] = ("flac", "high", "mid", "hls", "preview")
        for quality in order:
            try:
                stream = self._candidate(
                    track, quality, allow_preview, (tid, quality, allow_preview, "graphql")
                )
                stream, info = await self._probe(stream)
            except TrackUnavailable:
                continue
            except TransportError as exc:
                if exc.status not in (401, 403, 404, 410):
                    raise
                continue
            except OperationError as exc:
                if exc.code not in (
                    "invalid_response",
                    "range_mismatch",
                    "unsupported_hls",
                    "invalid_media_url",
                ):
                    raise
                continue
            if info.container and info.codec and (info.container, info.codec) in supported:
                return replace(stream, _info=info)
        raise TrackUnavailable("track_unavailable")

    async def _direct(self, tid: str, quality: RequestedQuality, key: Key) -> AudioStream:
        """Resolve only a specifically requested, permitted progressive audio stream."""
        if self._account is None:
            raise PersonalAuthError("auth_required")
        if quality not in ("mid", "high", "flac"):
            raise OperationError("invalid_quality")
        if not self._account._verified:
            await self._account.validate()
        body = await self._account._request(tiny.STREAM.path, id=tid, quality=quality)
        result = catalog.obj(body.get("result"))
        url = result.get("stream")
        if (
            not isinstance(url, str)
            or not allowed(url)
            or str(result.get("id", tid)) != tid
            or result.get("quality", quality) != quality
            or result.get("preview") in (True, url)
            or result.get("is_preview")
            or result.get("isPreview")
            or result.get("drm")
            or url == result.get("flacdrm")
        ):
            raise TrackUnavailable("track_unavailable")
        duration = result.get("duration")
        return AudioStream(
            tid,
            url,
            quality,
            duration if type(duration) is int and duration > 0 else None,
            _expiry(result),
            key,
            self,
        )

    async def _track(self, tid: str, quality: RequestedQuality) -> dict[str, Any]:
        data = await self._api.get_stream(
            ids=[tid],
            quality="sq",
            encode_type="fp",
            use_hls_v2=self._account is not None and quality in ("auto", "hls"),
        )
        track = catalog.by_id(data.get("mediaContents"), tid)
        if not track or track.get("__typename", "Track") != "Track":
            raise TrackUnavailable("track_unavailable")
        return track

    def _candidate(
        self, track: dict[str, Any], quality: RequestedQuality, preview: bool, key: Key
    ) -> AudioStream:
        level, url, expires = _select(track, quality, preview, self._account is not None)
        duration = track.get("duration")
        return AudioStream(
            key[0],
            url,
            level,
            duration if type(duration) is int and duration > 0 else None,
            expires,
            key,
            self,
        )

    @api_call
    async def _resolve(self, key: Key, stale: AudioStream | None = None) -> AudioStream:
        tid, quality, preview, source = key
        async with self._locks[hash(tid) % len(self._locks)]:
            if self._closed:
                raise OperationError("client_closed")
            now = time.monotonic()
            if self._account and not self._account._verified:
                self.clear_cache()
            if cached := self._cache.get(key):
                until, stream = cached
                if until > now and (stale is None or stream.url != stale.url):
                    self._cache.move_to_end(key)
                    if stale is None or stream.quality == stale.quality:
                        return stream
                else:
                    del self._cache[key]
            if stale is not None:
                # A reader must not change encoding, quality or preview policy mid-request.
                quality, preview = stale.quality, stale.is_preview
                for alias, (_, item) in list(self._cache.items()):
                    if item.url == stale.url:
                        del self._cache[alias]
            if source == "tiny":
                stream = await self._direct(tid, quality, key)
            else:
                track = await self._track(tid, quality)
                stream = self._candidate(track, quality, preview, key)
            expires = stream.expires_at
            ttl = 60.0
            if expires is not None:
                ttl = min(ttl, (expires - datetime.now(UTC)).total_seconds() - 5)
            if ttl > 0 and not self._closed:
                self._cache[key] = (now + ttl, stream)
                if len(self._cache) > 64:
                    self._cache.popitem(last=False)
            return stream

    @api_call
    async def _probe(self, stream: AudioStream) -> tuple[AudioStream, AudioInfo]:
        if self._closed:
            raise OperationError("client_closed")
        if stream.expires_at and stream.expires_at <= datetime.now(UTC):
            stream = await self._renew(stream)
        if stream._info:
            return stream, stream._info
        hls = stream.format == "hls"
        try:
            return stream, await self._media.probe(stream.url, hls)
        except TransportError as exc:
            if exc.status not in (401, 403, 410):
                raise
        stream = await self._resolve(stream._key, stream)
        return stream, await self._media.probe(stream.url, hls)

    async def _renew(self, stream: AudioStream) -> AudioStream:
        """Keep a player's format constraint when the signed link changes."""
        replacement = await self._resolve(stream._key, stream)
        if previous := stream._info:
            info = await self._media.probe(replacement.url, replacement.format == "hls")
            if (previous.container, previous.codec) != (info.container, info.codec):
                raise TrackUnavailable("track_unavailable", language=self.language)
            return replace(replacement, _info=info)
        return replacement

    async def _read(
        self, stream: AudioStream, start: int, end: int | None, chunk_size: int
    ) -> AsyncGenerator[bytes, None]:
        if self._closed:
            raise OperationError("client_closed", language=self.language)
        if (
            type(start) is not int
            or not 0 <= start < 2**63
            or end is not None
            and (type(end) is not int or not start <= end < 2**63)
            or type(chunk_size) is not int
            or not 1 <= chunk_size <= 4 * 1024 * 1024
        ):
            raise OperationError("invalid_range", language=self.language)
        span = (start, end) if start or end is not None else None
        if span and stream.format == "hls":
            raise OperationError("invalid_range", language=self.language)
        emitted = False
        if stream.expires_at and stream.expires_at <= datetime.now(UTC):
            stream = await self._renew(stream)
        for attempt in range(2):
            try:
                async with aclosing(
                    self._media.read(stream.url, stream.format == "hls", span, chunk_size)
                ) as chunks:
                    async for chunk in chunks:
                        emitted = True
                        yield chunk
                return
            except TransportError as exc:
                if emitted or attempt or exc.status not in (401, 403, 410):
                    raise
            stream = await self._renew(stream)
