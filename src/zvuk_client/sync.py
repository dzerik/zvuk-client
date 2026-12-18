"""Blocking interfaces for scripts. Use Client inside an existing event loop."""

from __future__ import annotations

from collections.abc import Collection, Generator
from datetime import datetime
from ssl import SSLContext
from types import TracebackType
from typing import Literal, Self

import httpx

from ._generated import SyncOperations
from ._i18n import normalize
from ._rate import RateLimit
from ._sync_base import Blocking, BlockingLoop, blocking
from .audio import AudioStream, Quality, RequestedQuality, StreamSource, Tracks
from .client import Client, PlaylistRow, Track
from .discovery import Discovery
from .login import DeviceLogin
from .zvuk_client import ZvukClient
from .zvuk_personal import PersonalZvuk


class SyncAudioStream(Blocking[AudioStream]):
    """Progressive or segmented audio read through the parent SyncClient."""

    probe = blocking(AudioStream.probe)

    @property
    def track_id(self) -> str:
        """Track identifier."""
        return self._async.track_id

    @property
    def url(self) -> str:
        """Short-lived link. Do not log or persist it."""
        return self._async.url

    @property
    def source(self) -> StreamSource:
        """Endpoint used for the initial link and any renewals."""
        return self._async.source

    @property
    def quality(self) -> Quality:
        """Requested or negotiated service quality."""
        return self._async.quality

    @property
    def format(self) -> Literal["mp3", "flac", "hls"]:
        """Service format. Use probe() for the actual container and codec."""
        return self._async.format

    @property
    def is_preview(self) -> bool:
        """Whether the service offered a short preview."""
        return self._async.is_preview

    @property
    def duration(self) -> int | None:
        """Full track duration in seconds when available."""
        return self._async.duration

    @property
    def expires_at(self) -> datetime | None:
        """Expiration time supplied by the service."""
        return self._async.expires_at

    def iter_bytes(
        self, *, start: int = 0, end: int | None = None, chunk_size: int = 65536
    ) -> Generator[bytes, None, None]:
        """Read encoded audio in order, with inclusive byte offsets for files."""
        return self._loop.iterate(
            self._async.iter_bytes(start=start, end=end, chunk_size=chunk_size)
        )


class SyncTracks(Blocking[Tracks]):
    """Resolve and inspect streams on the client's event loop."""

    def stream(
        self,
        track_id: str | int,
        *,
        quality: RequestedQuality = "auto",
        allow_preview: bool = False,
        source: StreamSource = "graphql",
    ) -> SyncAudioStream:
        """Resolve a full stream or an explicitly permitted preview."""
        result = self._loop.call(
            self._async.stream,
            track_id,
            quality=quality,
            allow_preview=allow_preview,
            source=source,
        )
        return SyncAudioStream(result, self._loop)

    def playable(
        self,
        track_id: str | int,
        *,
        supported: Collection[tuple[str, str]],
        allow_preview: bool = False,
    ) -> SyncAudioStream:
        """Choose audio supported by the target player."""
        result = self._loop.call(
            self._async.playable, track_id, supported=supported, allow_preview=allow_preview
        )
        return SyncAudioStream(result, self._loop)

    def clear_cache(self) -> None:
        """Forget temporary signed links."""
        self._loop.check()
        self._async.clear_cache()


class SyncLogin(Blocking[DeviceLogin]):
    """Device sign-in using the same session and timeouts as DeviceLogin."""

    start = blocking(DeviceLogin.start)
    poll = blocking(DeviceLogin.poll)
    wait = blocking(DeviceLogin.wait)
    revoke = blocking(DeviceLogin.revoke)

    def cancel(self) -> None:
        """Invalidate the pending challenge."""
        self._loop.check()
        self._async.cancel()


class SyncAccount(Blocking[PersonalZvuk]):
    """Personal calls use the same validated profile and mutation checks."""

    validate = blocking(PersonalZvuk.validate)
    profile = blocking(PersonalZvuk.profile)
    social_counts = blocking(PersonalZvuk.social_counts)
    collection = blocking(PersonalZvuk.collection)
    history_page = blocking(PersonalZvuk.history_page)
    listening_history = blocking(PersonalZvuk.listening_history)
    hidden = blocking(PersonalZvuk.hidden)
    podcasts = blocking(PersonalZvuk.podcasts)
    listened_episodes = blocking(PersonalZvuk.listened_episodes)
    lyrics = blocking(PersonalZvuk.lyrics)
    spoken_stream = blocking(PersonalZvuk.spoken_stream)
    stream = blocking(PersonalZvuk.stream)
    gigamix = blocking(PersonalZvuk.gigamix)
    atlas = blocking(PersonalZvuk.atlas)
    flow = blocking(PersonalZvuk.flow)
    get_tracks = blocking(PersonalZvuk.get_tracks)
    get_cards = blocking(PersonalZvuk.get_cards)
    playlists = blocking(PersonalZvuk.playlists)
    recommendations = blocking(PersonalZvuk.recommendations)
    playlist = blocking(PersonalZvuk.playlist)
    set_collection = blocking(PersonalZvuk.set_collection)
    set_hidden = blocking(PersonalZvuk.set_hidden)
    set_playlist_public = blocking(PersonalZvuk.set_playlist_public)
    create_playlist = blocking(PersonalZvuk.create_playlist)
    rename_playlist = blocking(PersonalZvuk.rename_playlist)
    add_tracks = blocking(PersonalZvuk.add_tracks)
    update_playlist = blocking(PersonalZvuk.update_playlist)
    delete_playlist = blocking(PersonalZvuk.delete_playlist)


class SyncDiscovery(Blocking[Discovery]):
    """Discovery sections and stations."""

    grid = blocking(Discovery.grid)
    related = blocking(Discovery.related)
    stations = blocking(Discovery.stations)
    station = blocking(Discovery.station)


class SyncCatalogue(Blocking[ZvukClient]):
    """Guest catalogue in the original dictionary format."""

    @property
    def discover(self) -> SyncDiscovery:
        """Browse curated music and radio."""
        return SyncDiscovery(self._async.discover, self._loop)

    get_token = blocking(ZvukClient.get_token)
    catalogue = blocking(ZvukClient.catalogue)
    search = blocking(ZvukClient.search)
    quick_search = blocking(ZvukClient.quick_search)
    get_tracks = blocking(ZvukClient.get_tracks)
    get_cards = blocking(ZvukClient.get_cards)
    get_discography = blocking(ZvukClient.get_discography)
    get_artist = blocking(ZvukClient.get_artist)
    get_release = blocking(ZvukClient.get_release)
    get_playlist = blocking(ZvukClient.get_playlist)
    get_discover = blocking(ZvukClient.get_discover)
    get_radio = blocking(ZvukClient.get_radio)
    dominant_cover_color = blocking(ZvukClient.dominant_cover_color)
    search_first_deeplink = blocking(ZvukClient.search_first_deeplink)
    resolve_link = blocking(ZvukClient.resolve_link)


class SyncClient(Blocking[Client]):
    """One blocking client per thread. Close it with a with block or close()."""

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
        loop = BlockingLoop(normalize(language))
        client = Client(
            token,
            language=language,
            rate_limit=rate_limit,
            device_id=device_id,
            ssl_context=ssl_context,
            transport=transport,
            media_transport=media_transport,
        )
        super().__init__(client, loop)
        self.api = SyncOperations(client.api, loop)
        self.tracks = SyncTracks(client.tracks, loop)
        self.login = SyncLogin(client.login, loop)
        self.catalogue = SyncCatalogue(client.catalogue, loop)

    @property
    def account(self) -> SyncAccount:
        """Return the personal interface or raise auth_required."""
        self._loop.check()
        return SyncAccount(self._async.account, self._loop)

    @property
    def language(self) -> str:
        """Normalized client language."""
        return self._async.language

    def __enter__(self) -> Self:
        self._loop.check()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Release network connections and close the private event loop once."""
        self._loop.close(self._async.aclose)

    execute = blocking(Client.execute)
    get_track = blocking(Client.get_track)
    get_tracks = blocking(Client.get_tracks)
    get_artist = blocking(Client.get_artist)
    get_release = blocking(Client.get_release)
    get_playlist = blocking(Client.get_playlist)
    search = blocking(Client.search)
    like_track = blocking(Client.like_track)
    unlike_track = blocking(Client.unlike_track)
    hide_track = blocking(Client.hide_track)
    unhide_track = blocking(Client.unhide_track)
    get_direct_stream_url = blocking(Client.get_direct_stream_url)

    def playlist_rows(
        self, playlist_id: str | int, *, page_size: int = 48, offset: int = 0
    ) -> Generator[PlaylistRow, None, None]:
        """Read a playlist lazily with explicit gaps."""
        return self._loop.iterate(
            self._async.playlist_rows(playlist_id, page_size=page_size, offset=offset)
        )

    def playlist_tracks(
        self, playlist_id: str | int, *, page_size: int = 48, offset: int = 0
    ) -> Generator[Track, None, None]:
        """Read available tracks in playlist order, including duplicates."""
        return self._loop.iterate(
            self._async.playlist_tracks(playlist_id, page_size=page_size, offset=offset)
        )
