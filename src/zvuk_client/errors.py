"""Public exceptions with stable codes and localizable messages."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Concatenate, ParamSpec, TypeVar

import httpx

from ._i18n import Localized, tr, using_language

_MESSAGES = {
    "sync_thread": "Use the synchronous client in the thread that created it.",
    "sync_in_async": "Use Client with await inside a running event loop.",
    "rate_limited": "Zvuk is limiting requests. Try again later.",
    "access_challenge": "Zvuk returned an access check instead of API data (HTTP {status}).",
    "invalid_rate_limit": "Set a finite positive request rate.",
    "invalid_stream_source": "Select graphql or tiny as the audio source.",
    "invalid_search_limit": "Choose a search limit from 1 to 50.",
    "item_not_found": "The requested music item was not returned by Zvuk.",
    "missing_session": "No saved session here. Use login with the same options.",
    "invalid_session": "Invalid session file. Use logout to remove it and login to sign in again.",
    "invalid_profile": "Use 1\u201348 letters (A\u2013Z), digits, underscores or hyphens. Start with a letter or digit.",
    "unsafe_session": "Check the session folder, file permissions and symbolic links.",
    "login_terminal": "Use an interactive UTF-8 terminal to display the QR code.",
    "yandex_read": "Could not read the Yandex Music library.",
    "yandex_sdk": "Install the migration extra and set YANDEX_MUSIC_TOKEN.",
    "migration_pending": "Write {step} is unconfirmed. Check your Zvuk library before resuming.",
    "migration_checkpoint": "This checkpoint belongs to a different plan or account.",
    "invalid_migration": "Check the library export, overrides and migration report.",
    "atlas_unavailable": "The taste map is unavailable for this profile.",
    "invalid_prompt": "Enter a playlist description of 1\u2013300 characters.",
    "invalid_section": "Unknown catalogue section.",
    "invalid_wave": "Invalid wave settings or playback feedback.",
    "login_failed": "Could not confirm the Zvuk sign-in.",
    "login_expired": "The sign-in code has expired. Start again.",
    "invalid_device_id": "Invalid Zvuk device ID.",
    "device_limit": "The Zvuk device limit has been reached.",
    "client_closed": "The client is closed.",
    "unsupported_hls": "Expected an unencrypted HLS recording.",
    "invalid_media_url": "Invalid Zvuk audio URL.",
    "range_mismatch": "The server did not return the requested audio bytes.",
    "invalid_range": "Invalid audio byte range or chunk size.",
    "invalid_quality": "Invalid audio quality.",
    "timeout": "Zvuk request timed out.",
    "zvuk_error": "Zvuk request failed.",
    "token_expired": "Your Zvuk session has expired.",
    "auth_required": "A signed-in Zvuk account is required.",
    "invalid_response": "Zvuk returned incomplete or inconsistent data.",
    "invalid_id": "Invalid Zvuk identifier.",
    "invalid_change": "Invalid change parameters.",
    "invalid_title": "The title must be between 1 and 100 characters long.",
    "playlist_too_large": "A playlist can contain up to 2,000 tracks.",
    "session_failed": "Could not open a Zvuk session.",
    "connection_failed": "Could not connect to Zvuk.",
    "http_error": "Zvuk rejected the request (HTTP {status}).",
    "track_unavailable": "This account cannot play the requested stream.",
    "too_many_tracks": "Too many tracks in a single request.",
    "invalid_catalogue_page": "Invalid catalogue page.",
    "playlist_deleted": "The playlist was deleted.",
    "playlist_not_owned": "You can only edit your own playlists.",
    "invalid_playlist_offset": "Invalid playlist offset.",
    "playlist_unconfirmed": "Zvuk did not confirm the playlist change.",
    "change_unconfirmed": "Zvuk did not confirm the change.",
    "unsupported_collection_type": "The collection does not support this item type.",
    "unsupported_hidden_type": "You can only hide tracks and artists.",
    "no_tracks": "Select at least one track.",
    "playlist_changed": "The playlist has changed. Open it again.",
    "invalid_variables": "Variables must be a JSON object.",
    "unknown_variable": "Unknown GraphQL variable.",
    "invalid_json": "Variables must be JSON serializable.",
    "unknown_operation": "Unknown GraphQL operation.",
    "write_auth_required": "Writing requires a user token.",
    "confirmation_required": "Pass confirm=True to allow changes.",
    "missing_variable": "Supply {name} ({type}).",
    "invalid_variable": "Invalid value for {name}. Expected {type}.",
    "missing_id": "Missing identifier in the Zvuk response.",
    "missing_title": "Missing title in the Zvuk response.",
    "invalid_artists": "Invalid artist list.",
    "invalid_pagination": "Page size must be 1–100 and offset must be non-negative.",
    "playlist_not_found": "Playlist not found.",
    "invalid_playlist_page": "Invalid playlist page.",
    "section_unavailable": "This section of Zvuk is unavailable.",
    "invalid_search": "Enter a search term of 1–200 characters.",
    "missing_spoken_id": "Provide a book or podcast ID.",
    "invalid_offset": "Invalid offset.",
    "guest_token_missing": "The guest profile did not include a token.",
    "invalid_redirect": "Invalid profile redirect.",
    "retries_exhausted": "Zvuk request retry limit reached.",
    "invalid_graphql_response": "Invalid GraphQL response.",
    "graphql_error": "Zvuk returned a GraphQL error.",
    "invalid_graphql_data": "Invalid GraphQL data.",
    "unknown_music_type": "Unknown music type.",
    "invalid_radio_offset": "Invalid radio offset.",
    "invalid_mood": "Mood and energy must be between 0 and 1.",
    "invalid_popularity": "Invalid popularity value.",
    "unknown_radio_source": "Unknown radio source.",
    "invalid_rest_response": "Invalid REST response.",
    "missing_search": "Search results are missing.",
    "read_only_cli": "The CLI only supports known read operations.",
    "profile_changed": "The active Zvuk account has changed.",
}


class ZvukError(Exception):
    """A safe, translatable SDK error. Branch on code rather than the text."""

    def __init__(self, code: str, *, language: str | None = None, **params: str | int):
        self.code = code
        self._params = params
        self.message = self.translate(language)
        super().__init__(self.message)

    def translate(self, language: str | None) -> str:
        """Render the message in another language without changing this error."""
        return tr(_MESSAGES.get(self.code, "Zvuk request failed."), language).format(**self._params)

    @property
    def status(self) -> int | None:
        """HTTP status, if a response was received."""
        value = self._params.get("status")
        return value if isinstance(value, int) else None


class PersonalError(ZvukError):
    """A safe account error containing no response body, headers or URLs."""


class OperationError(ZvukError, ValueError):
    """Invalid operation, arguments, or mismatching provider response."""


class TransportError(ZvukError, httpx.HTTPError):
    """Guest request failure without HTTP headers, response data or query strings."""


class RateLimitError(TransportError):
    """A request was rejected with HTTP 429. No automatic replay of writes."""

    @property
    def retry_after(self) -> int | None:
        """Suggested delay in seconds, when supplied by the service."""
        value = self._params.get("retry_after")
        return value if isinstance(value, int) else None


class PersonalRateLimitError(RateLimitError, PersonalError):
    """The service rate-limited an authenticated request."""


_S = TypeVar("_S", bound=Localized)
_P = ParamSpec("_P")
_R = TypeVar("_R")


def api_call(
    method: Callable[Concatenate[_S, _P], Awaitable[_R]],
) -> Callable[Concatenate[_S, _P], Awaitable[_R]]:
    """Bind the language for one async call and restore it even on cancellation."""

    @wraps(method)
    async def call(self: _S, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with using_language(self.language):
            try:
                return await method(self, *args, **kwargs)
            except ZvukError:
                raise
            except httpx.TimeoutException:
                failure: ZvukError = TransportError("timeout")
            except httpx.HTTPStatusError as exc:
                failure = TransportError("http_error", status=exc.response.status_code)
            except httpx.HTTPError:
                failure = TransportError("connection_failed")
            except json.JSONDecodeError:
                failure = OperationError("invalid_response")
            # Do not keep the original request or body on __context__.
            raise failure

    return call
