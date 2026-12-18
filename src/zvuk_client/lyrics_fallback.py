"""Opt-in synchronized lyrics and local vocal activity based karaoke estimates."""

from __future__ import annotations

import asyncio
import json
import re
import ssl
import sys
from array import array
from collections import OrderedDict
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from ssl import SSLContext
from time import monotonic

import httpx

from ._recording import normalized, same_duration
from .lyrics import Line, Lyrics, cached_lines, parse_lrc


class LyricsFallback:
    """Optional LRCLIB lookup with a dedicated, unauthenticated transport."""

    def __init__(
        self,
        *,
        ssl_context: SSLContext | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._ssl = ssl_context
        self._transport = transport
        self._cache: OrderedDict[tuple[str, str, str, str, float], tuple[float, Lyrics | None]] = (
            OrderedDict()
        )
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        """Release the dedicated transport."""
        async with self._lock:
            self._cache.clear()
            if self._transport is not None:
                await self._transport.aclose()
                self._transport = None

    async def resolve(
        self,
        lyrics: Lyrics | None,
        *,
        track_id: str,
        artist: str,
        title: str,
        duration: float,
        album: str = "",
        enabled: bool = False,
    ) -> Lyrics | None:
        """Keep native timing and never contact LRCLIB without explicit consent."""
        if enabled is not True or (
            lyrics and (lyrics.instrumental or lyrics.synced or lyrics.timeline or lyrics.yrc)
        ):
            return lyrics
        if (
            not normalized(artist)
            or not normalized(title)
            or not isinstance(duration, (int, float))
            or isinstance(duration, bool)
            or not 1 <= duration <= 3600
            or any(len(field) > 512 for field in (artist, title, album))
        ):
            return lyrics
        key = (track_id, artist, title, album, duration)
        async with self._lock:
            if key in self._cache:
                expires, found = self._cache[key]
                if expires > monotonic():
                    self._cache.move_to_end(key)
                    return deepcopy(found) or lyrics
            try:
                async with asyncio.timeout(8):
                    found = await self._fetch(artist, title, album, duration)
            except (httpx.HTTPError, OSError, ValueError, RecursionError):
                return lyrics
            self._cache[key] = (monotonic() + (21600 if found else 300), found)
            self._cache.move_to_end(key)
            if len(self._cache) > 64:
                self._cache.popitem(last=False)
            return deepcopy(found) or lyrics

    async def _fetch(self, artist: str, title: str, album: str, duration: float) -> Lyrics | None:
        if self._transport is None:
            context = self._ssl or await asyncio.to_thread(ssl.create_default_context)
            self._transport = httpx.AsyncHTTPTransport(verify=context, trust_env=False)
        # A raw request avoids ambient cookies, redirects and INFO logs of the URL.
        params = dict(artist_name=artist, track_name=title, duration=str(round(duration)))
        if album:
            params["album_name"] = album
        request = httpx.Request(
            "GET",
            "https://lrclib.net/api/get",
            params=params,
            headers={"User-Agent": "zvuk-client", "Accept-Encoding": "identity"},
            extensions={"timeout": httpx.Timeout(6).as_dict()},
        )
        response = await self._transport.handle_async_request(request)
        try:
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                return None
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > 512 * 1024:
                    return None
                body.extend(chunk)
            data = json.loads(body)
        finally:
            await response.aclose()
        if (
            not isinstance(data, dict)
            or data.get("instrumental") is not False
            or normalized(artist) != normalized(data.get("artistName"))
            or normalized(title) != normalized(data.get("trackName"))
            or (album and normalized(album) != normalized(data.get("albumName")))
            or not same_duration(duration, data.get("duration"))
        ):
            return None
        synced = data.get("syncedLyrics")
        if not isinstance(synced, str) or synced.count("[") > 1000:
            return None
        timeline = parse_lrc(synced)
        if (
            not any(text for _, text in timeline)
            or timeline[-1][0] > duration
            or sum(len(text) for _, text in timeline) > 256 * 1024
        ):
            return None
        plain = "\n".join(text for _, text in timeline if text)
        return Lyrics(plain, synced, False, "lrclib", timeline)


def _activity(vocals: bytes, sample_rate: int) -> bytes:
    """Mean rectified amplitude per 20 ms, downsampled to 8 bits."""
    samples = memoryview(vocals).cast("h")
    if sys.byteorder != "little":
        pcm = array("h", samples)
        pcm.byteswap()
        samples = memoryview(pcm)
    width = sample_rate // 50
    # Subsample to avoid a Python loop over millions of samples at high rates.
    envelope = bytearray()
    for pos in range(0, len(samples) - width + 1, width):
        frame = samples[pos : pos + width : 3]
        envelope.append(sum(map(abs, frame)) // len(frame) // 129)
    return bytes(envelope)


@lru_cache(maxsize=1024)
def _estimated(
    fingerprint: bytes,
    text: str,
    offset: int,
    envelope: bytes,
) -> tuple[tuple[str, float, float], ...]:
    """Align words with separated bursts where possible, else weight voiced frames."""
    tokens = re.findall(r"\S+\s*", text)
    if not tokens or not envelope:
        return ()
    threshold = max(1, max(envelope) // 10)
    voiced = [i + offset for i, amplitude in enumerate(envelope) if amplitude >= threshold]
    if len(voiced) < len(tokens) * 2:
        return ()
    edges = [i for i in range(1, len(voiced)) if voiced[i] - voiced[i - 1] > 4]
    if len(edges) != len(tokens) - 1:
        weights = [len(t.strip()) for t in tokens]
        total = sum(weights)
        count = 0
        edges = []
        for weight in weights[:-1]:
            count += weight
            edges.append(round(count * len(voiced) / total))
    indices = [0, *edges, len(voiced)]
    result = []
    for i, token in enumerate(tokens):
        if indices[i + 1] <= indices[i]:
            return ()
        result.append((token, voiced[indices[i]] / 50, (voiced[indices[i + 1] - 1] + 1) / 50))
    return tuple(result)


def karaoke_lines(
    lyrics: Lyrics | None,
    duration: int | None,
    *,
    vocals: bytes | None = None,
    sample_rate: int = 16000,
    estimated: bool = False,
) -> list[Line]:
    """Label native timings and optionally estimate words on a local mono PCM16LE vocal stem.

    With no stem, estimated=True allows a rough split using line duration alone.
    Estimates are heuristic. Use a worker thread for long stems.
    """
    lines = cached_lines(lyrics, duration)
    for line in lines:
        line["timing"] = (
            "synced" if line["words"] else "line" if line["start"] is not None else "plain"
        )
    if (
        not duration
        or not 0 < duration <= 3600
        or not any(row["timing"] == "line" for row in lines)
    ):
        return lines
    if vocals is None:
        if estimated is True:
            _estimate_from_lines(lines, duration)
        return lines
    if (
        not vocals
        or len(vocals) % 2
        or not 8000 <= sample_rate <= 96000
        or sample_rate % 50
        or abs(len(vocals) / (2 * sample_rate) - duration) > 0.5
    ):
        return lines
    envelope = _activity(vocals, sample_rate)
    signature = sha256(vocals)
    signature.update(f"activity-v1:{sample_rate}:{duration}:{lines}".encode())
    fingerprint = signature.digest()
    for index, row in enumerate(lines):
        start = row["start"]
        end = lines[index + 1]["start"] if index + 1 < len(lines) else duration
        if row["timing"] != "line" or end is None or not 0 <= start < end <= duration:
            continue
        first = round(start * 50)
        words = _estimated(fingerprint, row["text"], first, envelope[first : round(end * 50)])
        if words:
            row["words"] = [
                dict(text=text, start=max(begin, start), end=min(stop, end))
                for text, begin, stop in words
            ]
            row["timing"] = "estimated"
    return lines


def _estimate_from_lines(lines: list[Line], duration: int) -> None:
    remaining = 6000
    for index, row in enumerate(lines):
        start = row["start"]
        end = lines[index + 1]["start"] if index + 1 < len(lines) else duration
        if row["timing"] != "line" or end is None or not 0 <= start < end <= duration:
            continue
        tokens = re.findall(r"\S+\s*", row["text"])
        if not tokens or len(tokens) > remaining:
            continue
        # Bound instrumental gaps, especially after the last line.
        interval = min(end - start, len(tokens) * 1.5) / len(tokens)
        row["words"] = [
            dict(text=t, start=start + i * interval, end=start + (i + 1) * interval)
            for i, t in enumerate(tokens)
        ]
        remaining -= len(tokens)
        row["timing"] = "estimated"
