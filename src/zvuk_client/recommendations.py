"""Validation and response adapters for personalised recommendations."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import httpx

from . import zvuk_catalogue as cat
from ._http import identity_hooks, tls_verify
from .discovery import document
from .errors import OperationError

if TYPE_CHECKING:
    from .zvuk_personal import PersonalZvuk

Json = dict[str, Any]
_ISLAND = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_ATLAS = "https://atlas.zvuk.com"


def wave(options: Json | None, feedback: Json | None) -> Json:
    opts = {} if options is None else options
    if not isinstance(opts, dict) or opts.keys() - {
        "energy",
        "mood",
        "popular",
        "language",
        "vocal",
        "genres",
    }:
        raise OperationError("invalid_wave")
    for field in ("energy", "mood", "popular"):
        if field in opts and (type(opts[field]) not in (int, float) or not 0 <= opts[field] <= 1):
            raise OperationError("invalid_wave")
    if "language" in opts and opts["language"] not in ("russian", "foreign"):
        raise OperationError("invalid_wave")
    if "vocal" in opts and (type(opts["vocal"]) is not int or opts["vocal"] not in (0, 1)):
        raise OperationError("invalid_wave")
    settings: Json = {k: opts[k] for k in ("vocal", "language", "popular") if k in opts}
    settings["mood"] = f"energy:{opts.get('energy', 0.5):g},fun:{opts.get('mood', 0.5):g}"
    genres = opts.get("genres", [])
    if (
        not isinstance(genres, list)
        or len(genres) > 10
        or not all(isinstance(g, str) and re.fullmatch("[a-z0-9_]{1,48}", g) for g in genres)
    ):
        raise OperationError("invalid_wave")
    if genres:
        settings["genre"] = [{"name": g, "type": "LVL1"} for g in dict.fromkeys(genres)]
    result: Json = {"options": settings}
    if feedback is not None:
        if (
            not isinstance(feedback, dict)
            or feedback.keys() != {"trackId", "trackDuration", "playDuration", "isSkipped"}
            or not cat.valid_id(feedback["trackId"])
            or type(feedback["isSkipped"]) is not bool
            or any(type(feedback[k]) is not int for k in ("trackDuration", "playDuration"))
            or not 0 <= feedback["playDuration"] <= feedback["trackDuration"] <= 2147483647
        ):
            raise OperationError("invalid_wave")
        result["contentInput"] = dict(feedback)
    return result


def _input(value: Any, limit: int) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or not value.isprintable()
    ):
        raise OperationError("invalid_prompt")
    return value.strip()


async def gigamix(
    account: PersonalZvuk, prompt: str | None, cursor: str | None, remake: bool, confirm: bool
) -> Json:
    if cursor is not None:
        if prompt is not None or remake:
            raise OperationError("invalid_prompt")
        name = "getGenerativePlaylistPage"
        root = "getGenerativePlaylistPagination"
        variables: Json = {"cursor": _input(cursor, 2048), "limit": 30}
    else:
        if confirm is not True:
            raise OperationError("confirmation_required")
        root = name = "remakeGenerativePlaylist" if remake else "getGenerativePlaylist"
        variables = {"queryText": _input(prompt, 500)}
    body = await account._graphql(await document(name), raw=True, **variables)
    page = cat.obj(body.get(root))
    if not isinstance(page.get("tracks"), list):
        raise OperationError("invalid_response")
    return {
        "title": cat.text(page.get("playlistName")),
        "cursor": cat.text(page.get("cursor")) or None,
        "tracks": [cat.flat_track(t) for t in cat.items(page["tracks"])],
    }


async def atlas(
    account: PersonalZvuk, island: str | None, wave: bool, cursor: str | None, confirm: bool
) -> Json:
    if (
        (island is not None and not re.fullmatch(_ISLAND, cat.text(island)))
        or (wave and not island)
        or (cursor is not None and not wave)
    ):
        raise OperationError("invalid_section")
    if wave and cursor is None and confirm is not True:
        raise OperationError("confirmation_required")
    params = {"limit": "15"} if wave else {}
    if cursor is not None:
        params["cursor"] = _input(cursor, 2048)
    if not account._verified:
        await account.validate()
    if not re.fullmatch(r"[a-zA-Z0-9_~./+=%-]+", account._token):
        raise OperationError("atlas_unavailable")
    endpoint = (
        _ATLAS
        + "/api/v1/map"
        + (f"/islands/{island}" if island else "")
        + ("/wave" if wave else "")
    )
    headers = {
        "Cookie": f"auth={account._token}; in_webkit=true",
        "Referer": _ATLAS + "/map/" + str(account._owner),
        "Accept": "application/json",
    }
    # Keep cookies returned by Atlas out of the main account session.
    if account._atlas is None:
        account._atlas = httpx.AsyncClient(
            event_hooks=identity_hooks(),
            transport=account._transport,
            verify=tls_verify(account._ssl_context),
            trust_env=False,
            timeout=10,
        )

    if wave and not cursor:
        response = await account._atlas.send(
            httpx.Request("PUT", endpoint, headers=headers, json={}), follow_redirects=False
        )
        if not response.is_success:
            raise OperationError("atlas_unavailable")
    response = await account._atlas.send(
        httpx.Request("GET", endpoint, headers=headers, params=params), follow_redirects=False
    )
    if not response.is_success:
        raise OperationError("atlas_unavailable")
    data = cat.obj(account._redact(response.json()))
    if not isinstance(data.get("tracks" if island else "islands"), list):
        raise OperationError("atlas_unavailable")
    if not island:
        cards = []
        for raw in data["islands"]:
            row = cat.obj(raw)
            if re.fullmatch(_ISLAND, cat.text(row.get("id"))):
                covers = cat.rows(row.get("covers"))
                cover = cat.cover(cat.obj(covers[0]).get("cover_url")) if covers else None
                cards.append(
                    {
                        **cat.card(row, "island"),
                        "cover_url": cover,
                        "mood": cat.text(row.get("mood")),
                    }
                )
        return {"islands": cards}
    tracks = []
    for raw in data["tracks"]:
        row = cat.obj(raw)
        tid = row.get("id") or row.get("track_id")
        if not cat.valid_id(tid):
            continue
        track = cat.flat_track({**row, "id": tid})
        if artist := cat.text(row.get("artist")):
            track["artists"] = [artist]
        track["cover_url"] = cat.cover(row.get("cover_url")) or track["cover_url"]
        tracks.append(track)
    return {
        "tracks": tracks,
        "title": cat.text(data.get("title")),
        "cursor": cat.text(data.get("next_cursor")) or None,
    }
