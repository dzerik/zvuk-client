"""Review a Yandex Music export against Zvuk and explicitly apply a saved plan."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
from math import ceil
from pathlib import Path
from typing import Any, NoReturn

import httpx

from ._cli_auth import Store
from ._i18n import tr, using_language
from ._migration_checkpoint import apply_migration as apply_migration
from ._migration_checkpoint import digest
from ._migration_source import export_yandex as export_yandex
from ._recording import normalized, same_duration
from .cli import _language
from .client import Client
from .errors import OperationError, ZvukError
from .zvuk_catalogue import valid_id
from .zvuk_client import ZvukClient

Json = dict[str, Any]


def _require(condition: object) -> None:
    if not condition:
        raise OperationError("invalid_migration")


def _source_id(row: Json) -> str:
    _require(isinstance(row, dict))
    value = row.get("id")
    _require(type(value) in (str, int) and 1 <= len(str(value).strip()) <= 256)
    return str(value).strip()


def _signature(track: Json, *, zvuk: bool = False) -> Json:
    """Retain only fields that describe this recording."""
    artists = track.get("artists", [])
    album = track.get("album", "")
    title = track.get("title", "")
    if not zvuk:
        ms = track.get("duration_ms", 0)
        _require(type(ms) is int and 0 <= ms < 10**11)
        _require(isinstance(artists, list) and all(normalized(name) for name in artists))
        _require(all(isinstance(value, str) for value in (album, title, track.get("version", ""))))
        _require(track.get("explicit") is None or type(track["explicit"]) is bool)
    if version := track.get("version"):
        title = f"{title} ({version})"
    return {
        "id": str(track["id"]) if zvuk else _source_id(track),
        "title": title,
        "artists": [a["title"] for a in artists] if zvuk else artists,
        "album": album.get("title", "") if zvuk else album,
        "duration": track["duration"] if zvuk else track.get("duration_ms", 0) / 1000,
        "explicit": track.get("explicit"),
    }


def _matches(source: Json, candidate: Json) -> bool:
    return (
        normalized(source["title"]) == normalized(candidate["title"])
        and sorted(map(normalized, source["artists"]))
        == sorted(map(normalized, candidate["artists"]))
        and same_duration(source["duration"], candidate["duration"])
        and (source["explicit"] is None or source["explicit"] == candidate["explicit"])
        and (not source["album"] or normalized(source["album"]) == normalized(candidate["album"]))
    )


async def _review(source: Json, catalogue: ZvukClient, overrides: Json) -> Json:
    record: Json = dict(source=source, candidates=[], selected=None)
    if source["id"] in overrides:
        selected = overrides[source["id"]]
        if selected is None:
            return dict(record, status="skipped")
        if not valid_id(selected):
            raise OperationError("invalid_migration")
        candidates = await catalogue.get_tracks([str(selected)])
        if len(candidates) != 1 or str(candidates[0]["id"]) != str(selected):
            raise OperationError("invalid_migration")
        return dict(
            record,
            status="manual",
            selected=str(selected),
            candidates=[_signature(candidates[0], zvuk=True)],
        )
    if not (normalized(source["title"]) and source["artists"] and source["duration"]):
        return dict(record, status="incomplete")
    query = " ".join([*source["artists"], source["title"]])
    hits = await catalogue.search(query, limit=15)
    ids = list(dict.fromkeys(str(t["id"]) for t in hits["tracks"]))
    candidates = [_signature(t, zvuk=True) for t in await catalogue.get_tracks(ids)] if ids else []
    matching = [candidate["id"] for candidate in candidates if _matches(source, candidate)]
    if {t["id"] for t in candidates} != set(ids):
        return dict(record, candidates=candidates, status="incomplete")
    if len(matching) == 1:
        return dict(record, candidates=candidates, selected=matching[0], status="matched")
    return dict(record, candidates=candidates, status="ambiguous" if matching else "unmatched")


def _library(source: Json) -> tuple[dict[str, Json], list[str], list[Json]]:
    """Validate all rows and conflicting identifiers before any network requests."""
    _require(isinstance(source, dict) and ("likes" in source or "playlists" in source))
    signatures: dict[str, Json] = {}

    def collect(rows: list[Json]) -> list[str]:
        _require(isinstance(rows, list))
        ids = []
        for row in rows:
            _require(isinstance(row, dict))
            signature = _signature(row)
            key = signature["id"]
            _require(signatures.setdefault(key, signature) == signature)
            ids.append(key)
        return ids

    likes = collect(source.get("likes", []))
    _require(isinstance(source.get("playlists", []), list))
    playlists = []
    seen = set()
    for row in source.get("playlists", []):
        pid = _source_id(row)
        title = row.get("title")
        _require(pid not in seen and isinstance(title, str) and title.strip() and "tracks" in row)
        seen.add(pid)
        playlists.append(dict(id=pid, title=title.strip(), tracks=collect(row["tracks"])))
    return signatures, likes, playlists


async def plan_migration(
    source: Json, catalogue: ZvukClient, *, overrides: Json | None = None
) -> Json:
    """Build a JSON review using guest catalogue reads only."""
    signatures, liked, lists = _library(source)
    if overrides is None:
        overrides = {}
    _require(isinstance(overrides, dict) and overrides.keys() <= signatures.keys())
    _require(all(value is None or valid_id(value) for value in overrides.values()))
    tracks = {key: await _review(row, catalogue, overrides) for key, row in signatures.items()}

    def resolve(keys: list[str]) -> list[str]:
        return [tid for key in keys if (tid := tracks[key]["selected"])]

    likes = list(dict.fromkeys(resolve(liked)))
    playlists = []
    omitted = []
    for playlist in lists:
        ids = resolve(playlist["tracks"])
        if not ids and playlist["tracks"]:
            omitted.append(playlist["id"])
        else:
            parts = max(1, ceil(len(ids) / 2000))
            for index in range(parts):
                suffix = f" ({index + 1}/{parts})" if parts > 1 else ""
                title = playlist["title"][: 100 - len(suffix)].rstrip() + suffix
                playlists.append(
                    dict(
                        id=playlist["id"],
                        title=title,
                        tracks=ids[index * 2000 : (index + 1) * 2000],
                    )
                )
    review = dict(
        format=1,
        tracks=tracks,
        likes=likes,
        playlists=playlists,
        omitted_playlists=omitted,
        source_order=dict(likes=liked, playlists=lists),
    )
    return {**review, "digest": digest(review)}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Never echo mistyped arguments, which may contain a token.
        self.print_usage(sys.stderr)
        self.exit(2)


def _json(path: Path) -> Json:
    with path.open(encoding="utf-8-sig") as file:
        data = json.load(file)
    _require(isinstance(data, dict))
    return data


def _output(path: Path | None, data: Json) -> None:
    if path is None:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8"
    ) as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def _authorized_export() -> Json:
    token = os.environ.get("YANDEX_MUSIC_TOKEN")
    if not token:
        raise OperationError("yandex_sdk")
    try:
        from yandex_music import Client as YandexClient
    except ImportError:
        raise OperationError("yandex_sdk") from None
    try:
        client = YandexClient(token).init()
    except Exception:
        raise OperationError("yandex_read") from None
    return export_yandex(client)


async def _preview(args: argparse.Namespace) -> Json:
    source = _json(args.input)
    overrides = _json(args.overrides) if args.overrides else None
    async with Client(language=args.language) as guest:
        return await plan_migration(source, guest.catalogue, overrides=overrides)


async def _apply(args: argparse.Namespace) -> Json:
    if not args.confirm:
        raise OperationError("confirmation_required")
    store = Store(local=args.local, profile=args.profile)
    if not store.explicit and not os.environ.get("ZVUK_TOKEN"):
        raise OperationError("write_auth_required")
    token, device = store.resolve()
    if not token:
        raise OperationError("write_auth_required")
    report = _json(args.apply)
    checkpoint = args.checkpoint or Path(f"{args.apply}.sqlite")
    async with Client(token, language=args.language, device_id=device) as client:
        return await apply_migration(report, client.account, checkpoint=checkpoint, confirm=True)


def main(argv: list[str] | None = None) -> int:
    """Export, preview or apply a reviewed plan. Only --apply --confirm allows writes."""
    language = _Parser(add_help=False, allow_abbrev=False)
    language.add_argument("--language", "--lang", choices=("en", "ru"), default=_language())
    locale, _ = language.parse_known_args(argv)
    parser = _Parser(prog="python -m zvuk_client.migration", allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--from-yandex",
        action="store_true",
        help=tr("Export via YANDEX_MUSIC_TOKEN", locale.language),
    )
    mode.add_argument(
        "--input", type=Path, help=tr("Preview from a local library JSON file", locale.language)
    )
    mode.add_argument(
        "--apply",
        type=Path,
        help=tr("Apply a saved review using ZVUK_TOKEN or an explicit profile", locale.language),
    )
    parser.add_argument(
        "--export", type=Path, help=tr("New export file (default stdout)", locale.language)
    )
    parser.add_argument(
        "--overrides", type=Path, help=tr("Source ID to Zvuk ID or null", locale.language)
    )
    parser.add_argument(
        "--report", type=Path, help=tr("New review file (default stdout)", locale.language)
    )
    parser.add_argument(
        "--confirm", action="store_true", help=tr("Allow the reviewed writes", locale.language)
    )
    parser.add_argument(
        "--checkpoint", type=Path, help=tr("Resume from this SQLite database", locale.language)
    )
    location = parser.add_mutually_exclusive_group()
    location.add_argument(
        "--profile",
        metavar="NAME",
        help=tr("Use the selected profile for --apply", locale.language),
    )
    location.add_argument(
        "--local",
        action="store_true",
        help=tr("Use .zvuk-client in the current directory", locale.language),
    )
    parser.add_argument("--language", "--lang", choices=["en", "ru"], default=locale.language)
    args = parser.parse_args(argv)
    with using_language(args.language):
        try:
            _require(
                args.apply
                or not (args.confirm or args.checkpoint or args.profile is not None or args.local)
            )
            _require(args.input or not (args.overrides or args.report))
            _require(args.from_yandex or not args.export)
            if args.from_yandex:
                _output(args.export, _authorized_export())
            elif args.input:
                _output(args.report, asyncio.run(_preview(args)))
            else:
                _output(None, asyncio.run(_apply(args)))
        except ZvukError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        except (httpx.HTTPError, OSError, ValueError, RecursionError, sqlite3.Error):
            print(OperationError("invalid_migration").message, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
