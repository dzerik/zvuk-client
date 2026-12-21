"""Authenticated Zvuk API with an isolated session for each user."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from ssl import SSLContext
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx

from . import _tiny as tiny
from . import device, recommendations
from . import zvuk_catalogue as catalog
from . import zvuk_personal_queries as query
from . import zvuk_social as social
from ._http import identity_hooks, tls_verify
from ._i18n import Localized
from ._rate import RateLimit
from .errors import PersonalError as PersonalError
from .errors import TransportError, api_call

# Виртуальные плейлисты раздела «Для вас».
_FOR_YOU = ("3", "4", "6", "11", "12", "13", "14", "15")
_MAX_IDS = 2000
_INVALID = "invalid_response"
_AUTH = "auth_required"
Json = dict[str, Any]


class TrackUnavailable(PersonalError):
    """The requested track was returned but has no playable stream."""


class PersonalAuthError(PersonalError):
    """The service rejected the token or returned an anonymous profile."""


def _id(value: Any) -> str:
    if not catalog.valid_id(value):
        raise PersonalError("invalid_id")
    return str(value)


def _change_id(value: Any, enabled: bool) -> str:
    content_id = _id(value)
    if type(enabled) is not bool or not int(content_id):
        raise PersonalError("invalid_change")
    return content_id


def _rows(value: Any) -> list:
    if not isinstance(value, list):
        raise PersonalError(_INVALID)
    return value


def _profile_id(result: Any) -> str:
    """Require consistent, explicit identity fields across both profile representations."""
    flags = set()
    profiles = [result]
    if "profile" in catalog.obj(result):
        profiles.append(result["profile"])
    for profile in profiles:
        for key in ("is_anonymous", "is_registered"):
            if key in catalog.obj(profile):
                if type(profile[key]) is not bool:
                    raise PersonalError(_INVALID)
                flags.add(not profile[key] if key == "is_anonymous" else profile[key])
    # Гостевой ответ может содержать id или profile со значением null.
    if flags == {False}:
        raise PersonalAuthError(_AUTH)
    if flags != {True} or not all(isinstance(p, dict) for p in profiles):
        raise PersonalError(_INVALID)
    ids = {_id(p["id"]) for p in profiles if "id" in p}
    if len(ids) != 1:
        raise PersonalError(_INVALID)
    user_id = ids.pop()
    if not int(user_id):
        raise PersonalError(_INVALID)
    return user_id


def _title(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
        raise PersonalError("invalid_title")
    return value.strip()


def _items(ids: list[str]) -> list[Json]:
    if not isinstance(ids, list) or len(ids) > _MAX_IDS:
        raise PersonalError("playlist_too_large")
    return [{"type": "track", "item_id": _id(i)} for i in ids]


def _snapshot(rows: Any, *, history: bool = False) -> list[str]:
    """Extract a collection snapshot, excluding unrelated content from history."""
    ids: dict[str, None] = {}
    for row in _rows(rows):
        if not isinstance(row, dict):
            raise PersonalError(_INVALID)
        if history:
            row = catalog.obj(row.get("mediaContent"))
            if not catalog.valid_id(row.get("id")):
                continue
        ids[_id(row.get("id"))] = None
    return list(ids)[: 100 if history else _MAX_IDS]


def _editable(row: Json, ids: list[str | None]) -> bool:
    """Reject full replacements based on partial or malformed track lists."""
    return (
        type(row.get("trackCount")) is int
        and row["trackCount"] == len(ids) <= _MAX_IDS
        and all(ids)
        and bool(catalog.text(row.get("title")).strip())
        and type(row.get("isPublic")) is bool
    )


def _track_ids(row: Json) -> list[str | None]:
    # Пропуски занимают исходные позиции даже при отсутствии карточек в каталоге.
    return [
        str(t["id"]) if catalog.valid_id(catalog.obj(t).get("id")) else None
        for t in _rows(row.get("tracks"))
    ]


def _public_image(src: Any) -> str | None:
    url = catalog.cover(src)
    if not url:
        return None
    try:
        parts = urlsplit(url)
        params = parse_qsl(parts.query, keep_blank_values=True)
        hashes = [value for key, value in params if key == "hash"]
        if hashes and (
            parts.hostname != "cdn-image.zvuk.com"
            or parts.path != "/pic"
            or len(hashes) != 1
            or not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", hashes[0])
        ):
            return None
        if (
            (parts.hostname != "zvuk.com" and not (parts.hostname or "").endswith(".zvuk.com"))
            or parts.username is not None
            or parts.port not in (443, None)
            or parts.fragment
            or any(k not in {"type", "id", "size", "format", "v", "hash"} for k, _ in params)
        ):
            return None
    except ValueError:
        return None
    return url


def _full_mp3(
    stream: Json, quality: str = "auto", *, accept: Callable[[str], bool] | None = None
) -> tuple[str, str] | None:
    for key in ("high", "mid"):
        url = stream.get(key)
        if (
            quality in ("auto", key)
            and isinstance(url, str)
            and url
            and url != stream.get("preview")
            and (accept is None or accept(url))
        ):
            return key, url
    return None


class PersonalZvuk(Localized):
    """Manage a single personal token without retrying writes or switching identities."""

    def __init__(
        self,
        token: str,
        *,
        language: str = "en",
        rate_limit: float | RateLimit | None = None,
        device_id: str | None = None,
        ssl_context: SSLContext | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        super().__init__(language)
        self._rate = (
            rate_limit
            if isinstance(rate_limit, RateLimit)
            else RateLimit(rate_limit, language=self.language)
        )
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
            raise PersonalAuthError(_AUTH, language=self.language)
        self._token = token
        self._owner: str | None = None
        self._profile: Json = {}
        self._verified = False
        self._atlas: httpx.AsyncClient | None = None
        self._transport = transport
        self._ssl_context = ssl_context
        self._http = httpx.AsyncClient(
            event_hooks=identity_hooks(),
            base_url=tiny.BASE_URL,
            headers={"User-Agent": catalog.USER_AGENT, **device.headers(device_id, self.language)},
            follow_redirects=False,
            transport=transport,
            verify=tls_verify(ssl_context),
            timeout=10,
            trust_env=False,
        )

    async def aclose(self) -> None:
        try:
            if self._atlas is not None:
                await self._atlas.aclose()
        finally:
            await self._http.aclose()

    def _redact(self, value: Any) -> Any:
        """Keep opaque GraphQL identifiers, remove echoed authentication data."""
        if isinstance(value, dict):
            return {k: self._redact(v) for k, v in value.items() if self._token not in k}
        if isinstance(value, list):
            return [self._redact(v) for v in value]
        if isinstance(value, str) and self._token in value:
            return None
        return value

    def _fields(self, obj: Json) -> Json:
        # Не пропускать отражённый заголовок даже в разрешённых текстовых полях.
        for key, value in obj.items():
            if isinstance(value, str) and self._token in value:
                obj[key] = None
        if "id" in obj and not catalog.valid_id(obj["id"]):
            obj["id"] = None
        if "src" in obj:
            obj["src"] = _public_image(obj["src"])
        return obj

    async def _request(
        self, path: str, *, payload: Json | None = None, raw: bool = False, **params: str
    ) -> Json:
        # Исключения транспорта и декодера могут содержать заголовки и тело.
        # Создаём свои уже вне except, чтобы не сохранять исходное исключение.
        status = 0
        body = None
        try:
            async with asyncio.timeout(12):
                request = self._http.build_request(
                    "POST" if payload is not None else "GET",
                    path,
                    json=payload,
                    params=params,
                    headers={tiny.AUTH_HEADER: self._token},
                )
                await self._rate.wait(personal=True)
                response = await self._http.send(request)
                status = response.status_code
                device.check_failure(response)
                self._rate.observe(response, personal=True)
                if 200 <= status < 300:
                    if raw:
                        body = self._redact(response.json())
                    else:
                        body = response.json(object_hook=self._fields)
        except TransportError:
            raise
        except (
            TimeoutError,
            httpx.HTTPError,
            httpx.InvalidURL,
            ValueError,
            OSError,
            RecursionError,
        ):
            pass
        device.check_limit(body)
        errors = catalog.obj(body).get("errors")
        if status == 401 or any(
            catalog.obj(catalog.obj(err).get("extensions")).get("code")
            in ("UNAUTHENTICATED", "TOKEN_EXPIRED", "INVALID_TOKEN")
            for err in catalog.rows(errors)
        ):
            self._verified = False
            raise PersonalAuthError("token_expired")
        if status == 0:
            raise PersonalError("connection_failed")
        if not 200 <= status < 300:
            raise PersonalError("http_error", status=status)
        if not isinstance(body, dict) or errors or body.get("error"):
            raise PersonalError(_INVALID)
        return body

    async def _open_session(self) -> None:
        """Initialize a dedicated cookie jar before sending credentials to the fixed API."""
        try:
            request = self._http.build_request("GET", tiny.PROFILE.path)
            await self._rate.wait(personal=True)
            response = await self._http.send(request)
            redirect = response.next_request
            if redirect is not None:
                url = redirect.url
                if (url.scheme, url.host, url.port) != ("https", "zvuk.com", None) or url.userinfo:
                    raise PersonalError(_INVALID)
                await self._rate.wait(personal=True)
                response = await self._http.send(redirect)
            device.check_failure(response)
            self._rate.observe(response, personal=True)
            if response.is_success:
                return
            raise PersonalError("session_failed", status=response.status_code)
        except TransportError:
            raise
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, OSError):
            pass
        raise PersonalError("session_failed")

    @api_call
    async def validate(self) -> str:
        self._verified = False
        self._profile = {}
        if self._owner is None:
            await self._open_session()
        body = await self._request(tiny.PROFILE.path)
        user_id = _profile_id(body.get("result"))
        if self._owner is not None and self._owner != user_id:
            raise PersonalError(_INVALID)
        self._profile = social.profile(body["result"], user_id)
        self._owner = user_id
        self._verified = True
        return user_id

    @api_call
    async def profile(self) -> Json:
        if not self._verified:
            await self.validate()
        return self._profile.copy()

    @api_call
    async def social_counts(self) -> dict[str, int | None]:
        if not self._verified or self._owner is None:
            await self.validate()
        owner = _id(self._owner)
        return social.counts(await self._graphql(query.SOCIAL, id=owner), owner)

    async def _graphql(self, operation: str, *, raw: bool = False, **variables: Any) -> Json:
        if not self._verified:
            await self.validate()
        body = await self._request(
            "v1/graphql", raw=raw, payload={"query": operation, "variables": variables}
        )
        data = body.get("data")
        if not isinstance(data, dict):
            raise PersonalError(_INVALID)
        return data

    @api_call
    async def collection(self) -> dict[str, list[str]]:
        data = await self._graphql(query.COLLECTION)
        collection = catalog.obj(data.get("collection"))
        result = {
            key: _snapshot(collection.get(key))
            for key in ("tracks", "artists", "releases", "playlists")
        }
        result["history"] = _snapshot(data.get("listeningHistory"), history=True)
        return result

    @api_call
    async def history_page(self, *, offset: int = 0, limit: int = 100) -> Json:
        """Advance by the count of all media events, even on music-free pages."""
        if (
            type(offset) is not int
            or type(limit) is not int
            or not (0 <= offset <= 2147483547 and 1 <= limit <= 100)
        ):
            from .errors import OperationError

            raise OperationError("invalid_pagination")
        data = await self._graphql(query.HISTORY_PAGE, limit=limit, offset=offset)
        events = _rows(data.get("listeningHistory"))[:limit]
        items = []
        for event in events:
            track = catalog.obj(catalog.obj(event).get("mediaContent"))
            if track.get("__typename") == "Track" and catalog.valid_id(track.get("id")):
                items.append(
                    {
                        "track_id": str(track["id"]),
                        "played_at": catalog.text(event.get("lastListeningDttm")) or None,
                    }
                )
        return {"items": items, "next_offset": offset + limit if len(events) == limit else None}

    @api_call
    async def listening_history(self) -> list[str]:
        """Return listening history including repeated tracks."""
        data = await self._graphql(query.HISTORY)
        tracks = [
            catalog.obj(row).get("mediaContent")
            for row in _rows(data.get("listeningHistory"))[:100]
        ]
        return [
            str(track["id"])
            for track in catalog.items(tracks)
            if track.get("__typename", "Track") == "Track"
        ]

    @api_call
    async def hidden(self) -> dict[str, list[str]]:
        data = await self._graphql(query.HIDDEN)
        entries = catalog.obj(data.get("hidden_collection"))
        return {key: _snapshot(entries.get(key)) for key in ("tracks", "artists")}

    @api_call
    async def podcasts(self) -> Json:
        """List podcast subscriptions up to the collection snapshot limit."""
        cards: dict[str, Json] = {}
        cursors: set[str] = set()
        cursor = None
        for _ in range(0, _MAX_IDS, catalog.PLAYLIST_LIMIT):
            data = await self._graphql(query.PODCASTS, count=catalog.PLAYLIST_LIMIT, cursor=cursor)
            collection = catalog.obj(data.get("paginatedCollection"))
            podcasts = catalog.obj(collection.get("podcasts"))
            for row in catalog.items(_rows(podcasts.get("items"))[: catalog.PLAYLIST_LIMIT]):
                cards[str(row["id"])] = social.podcast(row)
            page = catalog.obj(podcasts.get("page"))
            if page.get("hasNextPage") is not True:
                break
            cursor = catalog.text(page.get("endCursor"))
            if not cursor or len(cursor) > 1024 or cursor in cursors:
                raise PersonalError(_INVALID)
            cursors.add(cursor)
        return {"podcasts": list(cards.values())}

    @api_call
    async def listened_episodes(self) -> Json:
        data = await self._graphql(query.LISTENED)
        states = _rows(catalog.obj(data.get("getPlayState")).get("episodes"))
        ids: dict[str, None] = {}
        for state in states:
            item = state.get("id") if isinstance(state, dict) else state
            if catalog.valid_id(item):
                ids[str(item)] = None
                if len(ids) == _MAX_IDS:
                    break
        ordered = list(ids)
        episodes: list[Json] = []
        for start in range(0, len(ordered), catalog.PLAYLIST_LIMIT):
            page = ordered[start : start + catalog.PLAYLIST_LIMIT]
            details = await self._graphql(query.EPISODES, ids=page)
            rows = catalog.items(_rows(details.get("getEpisodes")))
            found = {str(r["id"]): r for r in rows}
            episodes.extend(social.episode(found[i]) for i in page if i in found)
        return {"episodes": episodes}

    @api_call
    async def lyrics(self, track_id: str) -> Json:
        tid = _id(track_id)
        if not self._verified:
            await self.validate()
        body = await self._request(tiny.LYRICS.path, **tiny.LyricsParams(track_id=tid))
        if "result" not in body or (
            body["result"] is not None and not isinstance(body["result"], dict)
        ):
            raise PersonalError(_INVALID)
        row = catalog.obj(body["result"])
        return {
            "lyrics": catalog.text(row.get("lyrics")),
            "type": catalog.text(row.get("type")) or None,
            "translation": catalog.text(row.get("translation")) or None,
        }

    @api_call
    async def spoken_stream(self, content_id: str, kind: str) -> tuple[str, Json]:
        """Resolve only the requested episode or chapter, never a same-ID track."""
        cid = _id(content_id)
        if kind not in {"chapter", "episode"}:
            raise PersonalError(_INVALID)
        result = await self._graphql(query.SPOKEN_STREAM, ids=[cid])
        row = catalog.by_id(result.get("mediaContents"), cid)
        if row.get("__typename") != kind.title():
            raise PersonalError(_INVALID)
        stream = catalog.obj(row.get("stream"))
        url = stream.get("high") or stream.get("mid")
        duration = catalog.duration(row.get("duration"))
        if not duration or not isinstance(url, str) or not url.startswith("https://"):
            raise PersonalError("track_unavailable")
        return url, {
            "id": cid,
            "kind": kind,
            "title": catalog.text(row.get("title")),
            "duration": duration,
        }

    @api_call
    async def stream(self, track_id: str) -> tuple[str, Json]:
        """Resolve a single authorised MP3 without exposing its URL as metadata."""
        tid = _id(track_id)
        result = await self._graphql(query.STREAM, ids=[tid])
        track = catalog.by_id(result.get("mediaContents"), tid)
        stream = catalog.obj(track.get("stream"))
        source = _full_mp3(stream)
        url = source[1] if source else None
        if (
            "stream" in track
            and not url
            and (track["stream"] is None or isinstance(track["stream"], dict))
        ):
            raise TrackUnavailable("track_unavailable")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise PersonalError("track_unavailable")
        from .audio import _expiry

        metadata = catalog.flat_track(track)
        if expires := _expiry(stream):
            metadata["expires_at"] = expires.isoformat()
        return url, metadata

    @api_call
    async def gigamix(
        self,
        prompt: str | None = None,
        *,
        cursor: str | None = None,
        remake: bool = False,
        confirm: bool = False,
    ) -> Json:
        """Generate an experimental playlist or read its next page."""
        return await recommendations.gigamix(self, prompt, cursor, remake, confirm)

    @api_call
    async def atlas(
        self,
        island: str | None = None,
        *,
        wave: bool = False,
        cursor: str | None = None,
        confirm: bool = False,
    ) -> Json:
        """Read the taste map from atlas.zvuk.com or explicitly start an island wave."""
        return await recommendations.atlas(self, island, wave, cursor, confirm)

    @api_call
    async def flow(self, *, options: Json | None = None, feedback: Json | None = None) -> Json:
        data = await self._graphql(catalog.WAVE, **recommendations.wave(options, feedback))
        tracks = _rows(data.get("personalWaveContent"))
        try:
            hidden = catalog.obj((await self._graphql(query.HIDDEN)).get("hidden_collection"))
        except PersonalAuthError:
            raise
        except PersonalError:
            # При недоступном списке остаётся персональная выдача самого Звука.
            hidden = {}
        skip_tracks = {str(r["id"]) for r in catalog.items(hidden.get("tracks"))}
        skip_artists = {str(r["id"]) for r in catalog.items(hidden.get("artists"))}
        return {
            "tracks": [
                catalog.flat_track(t)
                for t in catalog.items(tracks)
                if str(t["id"]) not in skip_tracks
                and not any(str(a["id"]) in skip_artists for a in catalog.items(t.get("artists")))
            ],
            "cursor": len(tracks),
        }

    async def _tracks(self, ids: list[str]) -> dict[str, Json]:
        if not ids:
            return {}
        data = await self._graphql(query.TRACKS, ids=list(dict.fromkeys(ids)))
        return {str(t["id"]): t for t in catalog.items(_rows(data.get("getTracks")))}

    @api_call
    async def get_tracks(self, ids: list[str]) -> list[Json]:
        if len(_rows(ids)) > catalog.PLAYLIST_LIMIT:
            raise PersonalError("too_many_tracks")
        ordered = [_id(i) for i in ids]
        found = await self._tracks(ordered)
        return [catalog.normalize_track(found[i]) for i in ordered if i in found]

    @api_call
    async def get_cards(self, kind: str, ids: list[str]) -> list[Json]:
        if len(_rows(ids)) > catalog.PLAYLIST_LIMIT or kind not in (
            "artist",
            "release",
            "playlist",
            "track",
        ):
            raise PersonalError("invalid_catalogue_page")
        ordered = [_id(i) for i in ids]
        if not ordered:
            return []
        if kind == "track":
            return [
                {
                    **t,
                    "id": str(t["id"]),
                    "type": "track",
                    "pt": "track",
                    "artists": [a["title"] for a in t["artists"]],
                }
                for t in await self.get_tracks(ordered)
            ]
        if kind == "playlist":
            return await self._playlist_cards(ordered)
        field = "get" + kind.title() + "s"
        operation = f"query Cards($ids:[ID!]!) {{ {field}(ids:$ids) {{ id title image {{ src palette }} }} }}"
        data = await self._graphql(operation, ids=ordered)
        cards = {str(t["id"]): catalog.card(t, kind) for t in catalog.items(_rows(data.get(field)))}
        return [cards[i] for i in ordered if i in cards]

    def _card(self, row: Json) -> Json:
        user = row.get("userId")
        owned = catalog.valid_id(user) and str(user) == self._owner
        card = {**catalog.card(row, "playlist"), "owned": owned}
        count = row.get("trackCount")
        if type(count) is int and count >= 0:
            card["total"] = count
        return card

    async def _playlist_cards(self, ids: list[str]) -> list[Json]:
        data = await self._graphql(query.PLAYLISTS, ids=ids)
        cards = {
            str(t["id"]): self._card(t)
            for t in catalog.items(_rows(data.get("getPlaylists")))
            if t.get("isDeleted", False) is False
        }
        return [cards[i] for i in ids if i in cards]

    @api_call
    async def playlists(self) -> Json:
        data = await self._graphql(query.PLAYLIST_IDS)
        rows = _rows(catalog.obj(data.get("collection")).get("playlists"))
        ids = list(dict.fromkeys(_id(catalog.obj(t).get("id")) for t in rows))
        cards = []
        for start in range(0, len(ids), catalog.PLAYLIST_LIMIT):
            cards.extend(await self._playlist_cards(ids[start : start + catalog.PLAYLIST_LIMIT]))
        return {"playlists": cards}

    @api_call
    async def recommendations(self) -> Json:
        return {"playlists": await self._playlist_cards(list(_FOR_YOU))}

    async def _playlist(self, playlist_id: str, *, tracks: bool, write: bool = False) -> Json:
        pid = _id(playlist_id)
        data = await self._graphql(query.PLAYLIST if tracks else query.PLAYLISTS, ids=[pid])
        rows = _rows(data.get("getPlaylists"))
        if len(rows) != 1 or _id(catalog.obj(rows[0]).get("id")) != pid:
            raise PersonalError(_INVALID)
        row = rows[0]
        if row.get("isDeleted", False) is not False:
            raise PersonalError("playlist_deleted")
        if write and not self._card(row)["owned"]:
            raise PersonalError("playlist_not_owned")
        return row

    @api_call
    async def playlist(self, playlist_id: str, offset: int = 0) -> Json:
        if type(offset) is not int or offset < 0:
            raise PersonalError("invalid_playlist_offset")
        row = await self._playlist(playlist_id, tracks=True)
        card = self._card(row)
        ids = _track_ids(row)
        page = ids[offset : offset + catalog.PLAYLIST_LIMIT]
        found = await self._tracks([i for i in page if i is not None])
        end = offset + len(page)
        if card["owned"] and _editable(row, ids) and all(i in found for i in page):
            card["edit_ids"] = ids
        return {
            **card,
            "is_public": row.get("isPublic") if type(row.get("isPublic")) is bool else None,
            "tracks": [
                {**catalog.flat_track(found[i]), "position": pos}
                for pos, i in enumerate(page, start=offset + 1)
                if i in found
            ],
            "playback_ids": [
                tid
                for pos, tid in enumerate(ids)
                if tid and (not offset <= pos < end or tid in found)
            ][:2000],
            "total": card.get("total", len(ids)),
            "offset": offset,
            "next_offset": end if end < len(ids) else None,
        }

    async def _mutate(
        self, operation: str, field: str, *, group: str = "playlist", **variables: Any
    ) -> Any:
        data = await self._graphql(operation, **variables)
        value = catalog.obj(data.get(group)).get(field)
        if field == "create":
            return _id(value)
        if value is not True:
            if group == "playlist":
                raise PersonalError("playlist_unconfirmed")
            raise PersonalError("change_unconfirmed")

    @api_call
    async def set_collection(self, kind: str, content_id: str, enabled: bool) -> None:
        if kind not in ("track", "artist", "release", "playlist", "podcast"):
            raise PersonalError("unsupported_collection_type")
        item = _change_id(content_id, enabled)
        await self._mutate(
            query.SAVE if enabled else query.UNSAVE,
            "addItem" if enabled else "removeItem",
            group="collection",
            id=item,
            type=kind,
        )

    @api_call
    async def set_hidden(self, kind: str, content_id: str, enabled: bool) -> None:
        if kind not in ("track", "artist"):
            raise PersonalError("unsupported_hidden_type")
        item = _change_id(content_id, enabled)
        await self._mutate(
            query.HIDE if enabled else query.UNHIDE,
            "addItem" if enabled else "removeItem",
            group="hidden_collection",
            id=item,
            type=kind,
        )

    @api_call
    async def set_playlist_public(self, playlist_id: str, enabled: bool) -> None:
        pid = _change_id(playlist_id, enabled)
        row = await self._playlist(pid, tracks=False, write=True)
        if row.get("isDeleted") is not False or type(row.get("isPublic")) is not bool:
            raise PersonalError(_INVALID)
        if row["isPublic"] != enabled:
            await self._mutate(query.VISIBILITY, "setPublic", id=pid, isPublic=enabled)

    @api_call
    async def create_playlist(self, title: str, track_ids: list[str]) -> Json:
        pid = await self._mutate(
            query.CREATE, "create", name=_title(title), items=_items(track_ids)
        )
        return {"id": pid}

    @api_call
    async def rename_playlist(self, playlist_id: str, title: str) -> None:
        name = _title(title)
        row = await self._playlist(playlist_id, tracks=False, write=True)
        await self._mutate(query.RENAME, "rename", id=str(row["id"]), name=name)

    @api_call
    async def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        items = _items(track_ids)
        if not items:
            raise PersonalError("no_tracks")
        row = await self._playlist(playlist_id, tracks=False, write=True)
        await self._mutate(query.ADD, "addItems", id=str(row["id"]), items=items)

    @api_call
    async def update_playlist(
        self, playlist_id: str, track_ids: list[str], *, expected_ids: list[str] | None = None
    ) -> None:
        items = _items(track_ids)
        row = await self._playlist(playlist_id, tracks=True, write=True)
        current = _track_ids(row)
        if not _editable(row, current):
            raise PersonalError(_INVALID)
        if expected_ids is not None and current != expected_ids:
            raise PersonalError("playlist_changed")
        await self._mutate(
            query.UPDATE,
            "update",
            id=str(row["id"]),
            items=items,
            name=row["title"],
            isPublic=row["isPublic"],
        )

    @api_call
    async def delete_playlist(self, playlist_id: str) -> None:
        row = await self._playlist(playlist_id, tracks=False, write=True)
        await self._mutate(query.DELETE, "delete", id=str(row["id"]))
