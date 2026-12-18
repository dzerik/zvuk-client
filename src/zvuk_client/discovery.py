"""Public catalogue shelves and live stations. No personal session required."""

from __future__ import annotations

import asyncio
import re
from collections import OrderedDict
from copy import deepcopy
from time import monotonic
from typing import TYPE_CHECKING, Any

from . import zvuk_catalogue as cat
from ._i18n import Localized
from .errors import OperationError, api_call

if TYPE_CHECKING:
    from .zvuk_client import ZvukClient

Json = dict[str, Any]
_CHILD = r"[a-z0-9_]{1,48}_grid"
_TYPES = ("artist", "release", "playlist", "track", "situation_mood")


async def document(name: str) -> str:
    from ._executor import _load

    return await asyncio.to_thread(_load, name + ".graphql")


def _item(ref: Json, result: Json) -> Json | None:
    kind = ref.get("type")
    if kind not in _TYPES:
        return None
    key = str(ref.get("id", ""))
    row = cat.obj(cat.obj(result.get(kind + "s")).get(key))
    if kind == "situation_mood" and ref.get("action"):
        row = ref
    if not row or not key or row.get("enabled") is False or str(row.get("id")) != key:
        return None
    if kind == "situation_mood":
        match = re.fullmatch(
            r"/sapi/grid\?name=(" + _CHILD + r")", cat.text(cat.obj(row.get("action")).get("url"))
        )
        if not match:
            return None
        image = cat.text(cat.obj(row.get("image")).get("src")).replace(
            "http://zvooq.com/", "https://zvooq.com/"
        )
        return {**cat.card(row, "grid"), "id": match[1], "cover_url": cat.cover(image)}
    if not cat.valid_id(key):
        return None
    if kind == "track":
        item = cat.flat_track(row)
        item.update(cat.artwork(row))
    else:
        item = cat.card(row, kind)
    if names := [v for v in cat.rows(row.get("artist_names")) if isinstance(v, str)]:
        item["artists"] = names
    return item


def _sections(result: Json) -> list[Json]:
    sections = []
    title = ""
    for raw in cat.rows(cat.obj(result.get("page")).get("sections"))[:40]:
        block = cat.obj(raw)
        if block.get("enabled") is False:
            continue
        title = cat.text(cat.obj(block.get("header")).get("title")) or title
        contents = [
            item
            for ref in cat.rows(block.get("data"))[:100]
            if (item := _item(cat.obj(ref), result))
        ]
        if contents:
            sections.append({"title": title, "items": contents})
            title = ""
    return sections


class Discovery(Localized):
    def __init__(self, client: ZvukClient):
        super().__init__(client.language)
        self.client = client
        self._cache: OrderedDict[str, tuple[float, Json]] = OrderedDict()
        self._locks = [asyncio.Lock() for _ in range(8)]

    @api_call
    async def grid(self, section: str = "main") -> Json:
        """Return ordered shelves. Only follow known grid names, never response URLs."""
        if section in ("main", "new", "genres"):
            url = "https://zvuk.com/sapi/grid?name=zvuk_grid_" + section
        elif section == "editorial":
            url = (
                "https://zvuk.com/api/tiny/grid/content?name=editorial_playlist&ranker_enabled=true"
            )
        elif isinstance(section, str) and re.fullmatch(_CHILD, section):
            url = "https://zvuk.com/sapi/grid?name=" + section
        else:
            raise OperationError("invalid_section")
        async with self._locks[hash(section) % len(self._locks)]:
            cached = self._cache.get(section)
            if cached and monotonic() < cached[0]:
                return deepcopy(cached[1])
            response = await self.client._request("GET", url, auth=True)
            data = cat.obj(cat.obj(response.json()).get("result"))
            if section == "editorial":
                ids = [
                    str(r["id"])
                    for r in cat.items(cat.obj(data.get("page")).get("data"))
                    if r.get("type") == "playlist"
                ][:50]
                cards = await self.client.get_cards("playlist", ids) if ids else []
                sections = [{"title": "", "items": cards}] if cards else []
            else:
                sections = _sections(data)
            page = {"sections": sections}
            if sections:
                self._cache[section] = (monotonic() + 60, deepcopy(page))
                self._cache.move_to_end(section)
                if len(self._cache) > 24:
                    self._cache.popitem(last=False)
            return page

    @api_call
    async def related(self, track_id: str) -> list[Json]:
        if not cat.valid_id(track_id):
            raise OperationError("invalid_section")
        data = await self.client._graphql(
            await document("getRelatedTracks"), {"id": str(track_id), "limit": 30}, strict=True
        )
        return [cat.flat_track(row) for row in cat.items(data.get("relatedTracks"))]

    @api_call
    async def stations(self, *, offset: int = 0, limit: int = 50) -> list[Json]:
        if not (
            type(offset) is int
            and 0 <= offset <= 10000
            and type(limit) is int
            and 1 <= limit <= 100
        ):
            raise OperationError("invalid_section")
        data = await self.client._graphql(
            await document("getRadioStationsList"), {"offset": offset, "limit": limit}, strict=True
        )
        return [self._radio(row) for row in cat.items(data.get("radioStations"))]

    @staticmethod
    def _radio(row: Json) -> Json:
        logo = cat.obj(row.get("radioLogoColored"))
        return {
            "type": "station",
            "id": str(row["id"]),
            "title": cat.text(row.get("name")),
            "cover_url": cat.cover(logo.get("png")),
        }

    @api_call
    async def station(self, station_id: str) -> Json:
        """Resolve sources at play time, separately from finite recordings."""
        if not cat.valid_id(station_id):
            raise OperationError("invalid_section")
        data = await self.client._graphql(
            await document("getRadioStation"), {"ids": [str(station_id)]}, strict=True
        )
        row = cat.by_id(data.get("getRadioStations"), str(station_id))
        if not row:
            raise OperationError("invalid_section")
        return {
            **self._radio(row),
            "source": [
                url
                for url in cat.rows(row.get("source"))
                if isinstance(url, str) and url.startswith("https://")
            ],
        }
