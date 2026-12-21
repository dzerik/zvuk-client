"""Read encoded audio without forwarding credentials, cookies or arbitrary redirects."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager
from ssl import SSLContext
from typing import Any
from urllib.parse import urljoin

import httpx
import m3u8

from ._http import is_identity, tls_verify
from ._i18n import Localized
from ._probe import PROBE_SIZE, AudioInfo, identify, metadata_offset
from .errors import OperationError, TransportError

Span = tuple[int, int | None]
_MAX_MANIFEST = 1024 * 1024


def allowed(url: str) -> bool:
    try:
        value = httpx.URL(url)
    except httpx.InvalidURL:
        return False
    return (
        value.scheme == "https"
        and not value.userinfo
        and not value.fragment
        and value.port is None
        and value.host.endswith((".zvuk.com", ".zvooq.com"))
        and "\\" not in url
        and not any(ord(c) < 33 for c in url)
    )


def _expected(response: httpx.Response, span: Span | None, language: str) -> int | None:
    error = OperationError("range_mismatch", language=language)
    if not is_identity(response):
        raise error
    length = response.headers.get("content-length")
    if length is not None and not re.fullmatch(r"[0-9]{1,19}", length):
        raise error
    size = int(length) if length is not None else None
    if span is None:
        if response.status_code != 200 or "content-range" in response.headers or size == 0:
            raise error
        return size
    match = re.fullmatch(
        r"bytes ([0-9]{1,19})-([0-9]{1,19})/([0-9]{1,19}|\*)",
        response.headers.get("content-range", ""),
        re.I,
    )
    if response.status_code != 206 or not match:
        raise error
    first, last = map(int, match.group(1, 2))
    total = int(match[3]) if match[3] != "*" else None
    if (
        first != span[0]
        or last < first
        or (total is not None and last >= total)
        or (span[1] is not None and last != span[1])
        or (span[1] is None and total is not None and last != total - 1)
        or size not in (None, last - first + 1)
    ):
        raise error
    return last - first + 1


class Media(Localized):
    def __init__(
        self,
        language: str,
        ssl_context: SSLContext | None,
        transport: httpx.AsyncBaseTransport | None,
    ):
        super().__init__(language)
        self._ssl = ssl_context
        self._transport = transport

    async def aclose(self) -> None:
        if self._transport is not None:
            await self._transport.aclose()

    @asynccontextmanager
    async def _open(self, url: str, span: Span | None = None) -> AsyncIterator[httpx.Response]:
        if self._transport is None:
            # AsyncClient logs the complete signed URL at INFO. The raw transport
            # has neither request logging nor a cookie jar.
            self._transport = httpx.AsyncHTTPTransport(
                verify=tls_verify(self._ssl), trust_env=False
            )
        headers = {"Accept-Encoding": "identity"}
        if span is not None:
            headers["Range"] = f"bytes={span[0]}-{span[1] if span[1] is not None else ''}"
        for _ in range(5):
            if not allowed(url):
                break
            request = httpx.Request(
                "GET", url, headers=headers, extensions={"timeout": httpx.Timeout(15).as_dict()}
            )
            response = await self._transport.handle_async_request(request)
            response.request = request
            async with aclosing(response):
                if response.has_redirect_location:
                    url = urljoin(url, response.headers["location"])
                    continue
                if not response.is_success:
                    raise TransportError(
                        "http_error", status=response.status_code, language=self.language
                    )
                yield response
                return
        raise OperationError("invalid_media_url", language=self.language)

    def _audio_size(self, response: httpx.Response, span: Span | None) -> int | None:
        mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if (
            mime.startswith("text/")
            or mime in {"application/json", "application/xml"}
            or mime.endswith(("+json", "+xml"))
        ):
            raise OperationError("invalid_response", language=self.language)
        return _expected(response, span, self.language)

    async def _file(
        self, url: str, span: Span | None, chunk_size: int
    ) -> AsyncGenerator[bytes, None]:
        async with self._open(url, span) as response:
            size = self._audio_size(response, span)
            seen = 0
            async for chunk in response.aiter_bytes(chunk_size):
                seen += len(chunk)
                if size is not None and seen > size:
                    raise OperationError("range_mismatch", language=self.language)
                yield chunk
            if not seen or size is not None and seen != size:
                raise OperationError("range_mismatch", language=self.language)

    async def probe(self, url: str, hls: bool) -> AudioInfo:
        try:
            return await self._inspect(url, hls)
        except (TransportError, OperationError):
            raise
        except httpx.TimeoutException:
            code = "timeout"
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            code = "connection_failed"
        # Raising outside the exception handler keeps signed links out of __context__.
        raise TransportError(code, language=self.language)

    async def _sample(
        self, response: httpx.Response, span: Span | None
    ) -> tuple[bytes, int | None]:
        size = self._audio_size(response, span)
        data = await anext(response.aiter_bytes(PROBE_SIZE), b"")
        if not data or (size is not None and len(data) != min(size, PROBE_SIZE)):
            raise OperationError("range_mismatch", language=self.language)
        return data, size

    async def _inspect(self, url: str, hls: bool) -> AudioInfo:
        address, part = (await self._parts(url))[0] if hls else (url, None)
        async with self._open(address, part) as response:
            data, size = await self._sample(response, part)
        if hls:
            return identify(data, None)
        info = identify(data, size)
        if not info.codec and size and size > len(data):
            offset = metadata_offset(data)
            if offset and offset < size:
                span = (offset, min(offset + PROBE_SIZE, size) - 1)
                async with self._open(url, span) as response:
                    if response.status_code == 206:
                        index, _ = await self._sample(response, span)
                        return identify(index, size, mp4_index=info.container == "mp4")
        return info

    async def _manifest(self, url: str) -> tuple[str, Any]:
        data = bytearray()
        async with self._open(url) as response:
            url = str(response.url)
            length = _expected(response, None, self.language)
            if length and length > _MAX_MANIFEST:
                raise OperationError("unsupported_hls", language=self.language)
            async for chunk in response.aiter_bytes(16384):
                if len(data) + len(chunk) > _MAX_MANIFEST:
                    raise OperationError("unsupported_hls", language=self.language)
                data.extend(chunk)
        if data.startswith(b"#EXTM3U") and (length is None or length == len(data)):
            try:
                playlist = await asyncio.to_thread(m3u8.loads, data.decode("utf-8"))
            except Exception:
                # The parser can include a signed URI in its exception text.
                pass
            else:
                if not playlist.session_keys and not any(
                    k and k.method != "NONE" for k in playlist.keys
                ):
                    return url, playlist
        raise OperationError("unsupported_hls", language=self.language)

    async def _parts(self, url: str) -> list[tuple[str, Span | None]]:
        error = OperationError("unsupported_hls", language=self.language)
        for _ in range(4):
            url, playlist = await self._manifest(url)
            if not playlist.is_variant:
                break
            if not playlist.playlists:
                raise error
            best = max(playlist.playlists, key=lambda p: p.stream_info.bandwidth or 0)
            audio = [
                m
                for m in playlist.media
                if m.type == "AUDIO" and m.uri and m.group_id == best.stream_info.audio
            ]
            uri = max(audio, key=lambda m: m.default == "YES").uri if audio else best.uri
            url = urljoin(url, uri)
        else:
            raise error
        if not playlist.is_endlist or not playlist.segments:
            raise error
        parts: list[tuple[str, Span | None]] = []
        init = None
        for segment in playlist.segments:
            if not segment.uri or segment.gap_tag or segment.parts:
                raise error
            for item in (segment.init_section, segment):
                if not item:
                    continue
                if item is not segment:
                    signature = (item.uri, item.byterange)
                    if init == signature:
                        continue
                    init = signature
                if not item.uri:
                    raise error
                address = urljoin(url, item.uri)
                if not allowed(address):
                    raise OperationError("invalid_media_url", language=self.language)
                span = None
                if item.byterange:
                    match = re.fullmatch(r"([0-9]{1,19})(?:@([0-9]{1,19}))?", item.byterange)
                    if not match or int(match[1]) == 0:
                        raise error
                    if match[2] is not None:
                        offset = int(match[2])
                    elif (
                        parts
                        and parts[-1][0] == address
                        and (prior := parts[-1][1])
                        and prior[1] is not None
                    ):
                        offset = prior[1] + 1
                    else:
                        raise error
                    span = (offset, offset + int(match[1]) - 1)
                parts.append((address, span))
        return parts

    async def read(
        self, url: str, hls: bool, span: Span | None, chunk_size: int
    ) -> AsyncGenerator[bytes, None]:
        try:
            parts = await self._parts(url) if hls else [(url, span)]
            for address, byte_range in parts:
                async with aclosing(self._file(address, byte_range, chunk_size)) as chunks:
                    async for chunk in chunks:
                        yield chunk
            return
        except (TransportError, OperationError):
            raise
        except httpx.TimeoutException:
            code = "timeout"
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            code = "connection_failed"
        raise TransportError(code, language=self.language)
