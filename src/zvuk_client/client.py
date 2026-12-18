"""Public client and typed models for common catalogue operations."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from ssl import SSLContext
from types import TracebackType
from typing import Any, Self

import httpx

from ._generated import Operations, operations
from ._i18n import Localized, using_language
from .audio import Tracks
from .errors import OperationError
from .login import DeviceLogin
from .zvuk_client import ZvukClient
from .zvuk_personal import PersonalAuthError, PersonalZvuk, _public_image


def _identifier(obj: Any) -> str:
    if (
        not isinstance(obj, dict)
        or type(obj.get("id")) not in (int, str)
        or not str(obj["id"]).strip()
    ):
        raise OperationError("missing_id")
    return str(obj["id"])


def _title(obj: dict[str, Any]) -> str:
    if not isinstance(obj.get("title"), str):
        raise OperationError("missing_title")
    return obj["title"]


@dataclass(frozen=True, slots=True)
class Artist:
    id: str
    title: str


@dataclass(frozen=True, slots=True)
class Track:
    id: str
    title: str
    artists: tuple[Artist, ...]
    duration: int | float | None
    cover: str | None
    canonical_id: str | None = None

    @classmethod
    def from_graphql(cls, raw: Any) -> Self:
        track_id = _identifier(raw)
        artists = raw.get("artists") or []
        if not isinstance(artists, list):
            raise OperationError("invalid_artists")
        release = raw.get("release")
        image = release.get("image") if isinstance(release, dict) else None
        src = image.get("src") if isinstance(image, dict) else None
        duration = raw.get("duration")
        return cls(
            track_id,
            _title(raw),
            tuple(Artist(_identifier(a), _title(a)) for a in artists),
            duration if type(duration) in (float, int) else None,
            _public_image(src),
            str(raw["canonicalTrackId"])
            if str(raw.get("canonicalTrackId", "")).isdecimal()
            else None,
        )


@dataclass(frozen=True, slots=True)
class PlaylistRow:
    """Raw page coordinates, including explicit placeholders and empty records.

    Some pages omit entries entirely. An absolute slot cannot then be inferred.
    """

    offset: int
    page_index: int
    track: Track | None


class Client(Localized):
    """Independent public catalogue and authenticated account sessions."""

    def __init__(
        self,
        token: str | None = None,
        *,
        language: str = "en",
        device_id: str | None = None,
        ssl_context: SSLContext | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        media_transport: httpx.AsyncBaseTransport | None = None,
    ):
        super().__init__(language)
        self.catalogue = ZvukClient(
            language=self.language,
            device_id=device_id,
            ssl_context=ssl_context,
            transport=transport,
        )
        self._account = (
            PersonalZvuk(
                token,
                language=self.language,
                device_id=device_id,
                ssl_context=ssl_context,
                transport=transport,
            )
            if token is not None
            else None
        )
        self.api = Operations(self.catalogue, self._account, operations)
        self.tracks = Tracks(self.api, self._account, self.language, ssl_context, media_transport)
        self.login = DeviceLogin(
            device_id=device_id,
            language=self.language,
            ssl_context=ssl_context,
            transport=transport,
        )

    @property
    def account(self) -> PersonalZvuk:
        if self._account is None:
            raise PersonalAuthError("auth_required", language=self.language)
        return self._account

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        try:
            try:
                try:
                    await self.login.aclose()
                finally:
                    await self.tracks.aclose()
            finally:
                await self.catalogue.aclose()
        finally:
            if self._account is not None:
                await self._account.aclose()

    async def execute(
        self, name: str, variables: Mapping[str, Any] | None = None, *, confirm: bool = False
    ) -> dict[str, Any]:
        return await self.api.execute(name, variables, confirm=confirm)

    async def playlist_tracks(
        self, playlist_id: str | int, *, page_size: int = 48, offset: int = 0
    ) -> AsyncIterator[Track]:
        """Iterate all playlist pages, retaining duplicates in source order."""
        async for row in self.playlist_rows(playlist_id, page_size=page_size, offset=offset):
            if row.track is not None:
                yield row.track

    async def playlist_rows(
        self, playlist_id: str | int, *, page_size: int = 48, offset: int = 0
    ) -> AsyncIterator[PlaylistRow]:
        """Read each returned slot, including explicit gaps."""
        if (
            type(page_size) is not int
            or not 1 <= page_size <= 100
            or type(offset) is not int
            or offset < 0
        ):
            raise OperationError("invalid_pagination", language=self.language)
        total: int | None = None
        while total is None or offset < total:
            data = await self.api.playlist_page(ids=[playlist_id], limit=page_size, offset=offset)
            # Do not keep a locale bound across yield in the caller's task.
            with using_language(self.language):
                rows = data.get("getPlaylists")
                if (
                    not isinstance(rows, list)
                    or len(rows) != 1
                    or _identifier(rows[0]) != str(playlist_id)
                ):
                    raise OperationError("playlist_not_found")
                count = rows[0].get("trackCount")
                page = rows[0].get("tracks")
                if (
                    type(count) is not int
                    or count < 0
                    or not isinstance(page, list)
                    or len(page) > page_size
                ):
                    raise OperationError("invalid_playlist_page")
                total = count if total is None else min(total, count)
                tracks = [
                    Track.from_graphql(item) if item not in (None, {}) else None for item in page
                ]
            for i, track in enumerate(tracks):
                yield PlaylistRow(offset, i, track)
            # Zvuk omits unavailable rows but counts their positions in offset.
            offset += page_size
