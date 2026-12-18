"""Public client and typed models for common catalogue operations."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from ssl import SSLContext
from types import TracebackType
from typing import Any, Self

import httpx

from ._generated import Operations, operations
from ._i18n import Localized, using_language
from ._rate import RateLimit
from ._tiny import DirectQuality
from .audio import Tracks
from .errors import OperationError, api_call
from .login import DeviceLogin
from .zvuk_catalogue import valid_id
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


def _cover(raw: dict[str, Any]) -> str | None:
    image = raw.get("image")
    return _public_image(image.get("src")) if isinstance(image, dict) else None


def _rows(raw: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = raw.get(key)
    if rows is None:
        return []
    if not isinstance(rows, list) or not all(
        isinstance(item, dict) or item is None for item in rows
    ):
        raise OperationError("invalid_artists" if key == "artists" else "invalid_response")
    return [item for item in rows if item]


def _artists(raw: dict[str, Any]) -> tuple[Artist, ...]:
    return tuple(Artist.from_graphql(a, details=False) for a in _rows(raw, "artists"))


def _by_id(data: dict[str, Any], field: str, expected: str) -> dict[str, Any]:
    for row in _rows(data, field):
        if _identifier(row) == expected:
            return row
    raise OperationError("item_not_found")


def _music_id(value: str | int) -> str:
    if not valid_id(value):
        raise OperationError("invalid_id")
    return str(value)


@dataclass(frozen=True, slots=True)
class Artist:
    id: str
    title: str
    cover: str | None = None
    popular_tracks: tuple[Track, ...] = ()
    releases: tuple[Release, ...] = ()

    @classmethod
    def from_graphql(cls, raw: Any, *, details: bool = True) -> Self:
        """Read an artist. Related tracks contain shallow artist references."""
        return cls(
            _identifier(raw),
            _title(raw),
            _cover(raw),
            tuple(Track.from_graphql(t) for t in _rows(raw, "popularTracks")) if details else (),
            tuple(Release.from_graphql(a) for a in _rows(raw, "releases")) if details else (),
        )


@dataclass(frozen=True, slots=True)
class Track:
    id: str
    title: str
    artists: tuple[Artist, ...]
    duration: int | float | None
    cover: str | None
    canonical_id: str | None = None

    release: Release | None = None
    explicit: bool | None = None
    has_flac: bool | None = None

    @classmethod
    def from_graphql(cls, raw: Any) -> Self:
        """Read a track, retaining both playback ID and canonical ID."""
        track_id = _identifier(raw)
        release = raw.get("release")
        duration = raw.get("duration")
        album = None
        if (
            isinstance(release, dict)
            and release.get("id") is not None
            and isinstance(release.get("title"), str)
        ):
            album = Release.from_graphql(release, details=False)
        return cls(
            track_id,
            _title(raw),
            _artists(raw),
            duration if type(duration) in (float, int) else None,
            _cover(release) if isinstance(release, dict) else _cover(raw),
            str(raw["canonicalTrackId"])
            if str(raw.get("canonicalTrackId", "")).isdecimal()
            else None,
            album,
            raw.get("explicit") if isinstance(raw.get("explicit"), bool) else None,
            raw.get("hasFlac") if isinstance(raw.get("hasFlac"), bool) else None,
        )


@dataclass(frozen=True, slots=True)
class Release:
    """An album, single or other release. Details may include ordered tracks."""

    id: str
    title: str
    artists: tuple[Artist, ...] = ()
    cover: str | None = None
    tracks: tuple[Track, ...] = ()

    @classmethod
    def from_graphql(cls, raw: Any, *, details: bool = True) -> Self:
        """Decode a release without expanding nested tracks recursively."""
        return cls(
            _identifier(raw),
            _title(raw),
            _artists(raw),
            _cover(raw),
            tuple(Track.from_graphql(t) for t in _rows(raw, "tracks")) if details else (),
        )


@dataclass(frozen=True, slots=True)
class Playlist:
    """Playlist metadata. Use playlist_rows for pagination and missing positions."""

    id: str
    title: str
    cover: str | None = None
    is_public: bool | None = None
    track_ids: tuple[str, ...] = ()
    description: str | None = None

    @classmethod
    def from_graphql(cls, raw: Any) -> Self:
        """Keep duplicates in the order returned by Zvuk."""
        return cls(
            _identifier(raw),
            _title(raw),
            _cover(raw),
            raw.get("isPublic") if isinstance(raw.get("isPublic"), bool) else None,
            tuple(_identifier(t) for t in _rows(raw, "tracks")),
            raw.get("description") if isinstance(raw.get("description"), str) else None,
        )


@dataclass(frozen=True, slots=True)
class SearchResults:
    """Music results in service order with typed views of each category."""

    items: tuple[Track | Artist | Release | Playlist, ...]

    @property
    def tracks(self) -> tuple[Track, ...]:
        """Tracks in rank order."""
        return tuple(v for v in self.items if isinstance(v, Track))

    @property
    def artists(self) -> tuple[Artist, ...]:
        """Artists in rank order."""
        return tuple(v for v in self.items if isinstance(v, Artist))

    @property
    def releases(self) -> tuple[Release, ...]:
        """Albums and singles in rank order."""
        return tuple(v for v in self.items if isinstance(v, Release))

    @property
    def playlists(self) -> tuple[Playlist, ...]:
        """Playlists in rank order."""
        return tuple(v for v in self.items if isinstance(v, Playlist))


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
        rate_limit: float | RateLimit | None = None,
        device_id: str | None = None,
        ssl_context: SSLContext | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        media_transport: httpx.AsyncBaseTransport | None = None,
    ):
        super().__init__(language)
        budget = (
            rate_limit
            if isinstance(rate_limit, RateLimit)
            else RateLimit(rate_limit, language=self.language)
        )
        self.catalogue = ZvukClient(
            language=self.language,
            device_id=device_id,
            ssl_context=ssl_context,
            transport=transport,
            rate_limit=budget,
        )
        self._account = (
            PersonalZvuk(
                token,
                language=self.language,
                device_id=device_id,
                ssl_context=ssl_context,
                transport=transport,
                rate_limit=budget,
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
            rate_limit=budget,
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

    @api_call
    async def get_track(self, track_id: str | int) -> Track:
        """Return one track or raise item_not_found."""
        return (await self.get_tracks([track_id]))[0]

    @api_call
    async def get_tracks(self, ids: Sequence[str | int]) -> tuple[Track, ...]:
        """Resolve up to 100 tracks in request order, retaining duplicates."""
        if (
            isinstance(ids, (str, bytes))
            or not isinstance(ids, Sequence)
            or not 1 <= len(ids) <= 100
        ):
            raise OperationError("invalid_pagination")
        keys = [_music_id(value) for value in ids]
        data = await self.api.get_tracks(ids=list(dict.fromkeys(keys)))
        found = {_identifier(row): Track.from_graphql(row) for row in _rows(data, "getTracks")}
        if not all(key in found for key in keys):
            raise OperationError("item_not_found")
        return tuple(found[key] for key in keys)

    @api_call
    async def get_artist(
        self,
        artist_id: str | int,
        *,
        with_popular_tracks: bool = False,
        with_releases: bool = False,
    ) -> Artist:
        """Look up an artist and optionally request popular tracks and releases."""
        key = _music_id(artist_id)
        data = await self.api.get_artists(
            ids=[key], with_pop_tracks=with_popular_tracks, with_releases=with_releases
        )
        return Artist.from_graphql(_by_id(data, "getArtists", key))

    @api_call
    async def get_release(self, release_id: str | int) -> Release:
        """Look up a release, including its available tracks."""
        key = _music_id(release_id)
        return Release.from_graphql(
            _by_id(await self.api.get_releases(ids=[key]), "getReleases", key)
        )

    @api_call
    async def get_playlist(self, playlist_id: str | int) -> Playlist:
        """Look up a playlist and the ordered IDs returned with its metadata."""
        key = _music_id(playlist_id)
        return Playlist.from_graphql(
            _by_id(await self.api.get_playlists(ids=[key]), "getPlaylists", key)
        )

    @api_call
    async def search(self, query: str, *, limit: int = 10) -> SearchResults:
        """Quick music search. Use api.quick_search for the entire response."""
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise OperationError("invalid_search")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise OperationError("invalid_search_limit")
        data = await self.api.quick_search(query=query.strip(), limit=limit)
        result = data.get("quickSearch")
        if not isinstance(result, dict) or not isinstance(result.get("content"), list):
            raise OperationError("missing_search")
        items: list[Track | Artist | Release | Playlist] = []
        for row in _rows(result, "content"):
            match row.get("__typename"):
                case "Artist":
                    items.append(Artist.from_graphql(row))
                case "Track":
                    items.append(Track.from_graphql(row))
                case "Release":
                    items.append(Release.from_graphql(row))
                case "Playlist":
                    items.append(Playlist.from_graphql(row))
        return SearchResults(tuple(items))

    @api_call
    async def like_track(self, track_id: str | int) -> None:
        """Save a track to the current user's library."""
        await self.account.set_collection("track", _music_id(track_id), True)

    @api_call
    async def unlike_track(self, track_id: str | int) -> None:
        """Remove a track from the current user's library."""
        await self.account.set_collection("track", _music_id(track_id), False)

    @api_call
    async def hide_track(self, track_id: str | int) -> None:
        """Hide a track from recommendations."""
        await self.account.set_hidden("track", _music_id(track_id), True)

    @api_call
    async def unhide_track(self, track_id: str | int) -> None:
        """Remove a track from the hidden list."""
        await self.account.set_hidden("track", _music_id(track_id), False)

    async def get_direct_stream_url(
        self, track_id: str | int, *, quality: DirectQuality = "high"
    ) -> str:
        """Request a short-lived personal URL from Tiny. Keep it out of logs."""
        return (await self.tracks.stream(track_id, quality=quality, source="tiny")).url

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
