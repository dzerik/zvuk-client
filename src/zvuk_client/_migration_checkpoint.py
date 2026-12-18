"""Persist one reviewed migration per account, including uncertain writes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .errors import OperationError
from .zvuk_personal import PersonalZvuk


def digest(report: dict[str, Any]) -> str:
    """Fingerprint a serialized review for accidental edits and safe resumption."""
    return hashlib.sha256(json.dumps(report, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _checkpoint(db: sqlite3.Connection, owner: str, checksum: str) -> None:
    scope = digest({"owner": owner, "plan": checksum})
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS migration (id INTEGER PRIMARY KEY, scope TEXT)")
        db.execute("INSERT OR IGNORE INTO migration VALUES (1, ?)", (scope,))
        if db.execute("SELECT scope FROM migration WHERE id=1").fetchone() != (scope,):
            raise OperationError("migration_checkpoint")
        db.execute("CREATE TABLE IF NOT EXISTS actions (id INTEGER PRIMARY KEY, done INTEGER)")


def _completed(db: sqlite3.Connection, step: int) -> None:
    with db:
        db.execute("INSERT OR REPLACE INTO actions VALUES (?, 1)", (step,))


def _claim(db: sqlite3.Connection, step: int, exists: bool) -> bool:
    """Commit intent before the request. Never replay an ambiguous response."""
    if exists:
        _completed(db, step)
        return False
    with db:
        if db.execute("INSERT OR IGNORE INTO actions VALUES (?, 0)", (step,)).rowcount:
            return True
        if db.execute("SELECT done FROM actions WHERE id=?", (step,)).fetchone() != (1,):
            raise OperationError("migration_pending", step=step + 1)
    return False


async def _present(
    account: PersonalZvuk, cards: list[dict[str, Any]], playlist: dict[str, Any]
) -> bool:
    for row in cards:
        if row.get("owned") and row["title"] == playlist["title"]:
            existing = await account.playlist(row["id"])
            if existing.get("edit_ids") == playlist["tracks"]:
                return True
    return False


async def apply_migration(
    report: dict[str, Any],
    account: PersonalZvuk,
    *,
    checkpoint: Path,
    confirm: bool = False,
) -> dict[str, int]:
    """Apply one reviewed report with explicit confirmation and a durable checkpoint."""
    if confirm is not True:
        raise OperationError("confirmation_required")
    if not isinstance(report, dict) or report.get("format") != 1:
        raise OperationError("invalid_migration")
    plan = json.loads(json.dumps(report))
    checksum = plan.pop("digest", None)
    if checksum != digest(plan):
        raise OperationError("invalid_migration")
    owner = await account.validate()
    result = dict(likes_added=0, playlists_created=0, skipped=0)
    with closing(sqlite3.connect(checkpoint)) as db:
        _checkpoint(db, owner, checksum)
        likes = set((await account.collection())["tracks"]) if plan["likes"] else set()
        cards = (await account.playlists())["playlists"] if plan["playlists"] else []
        for step, tid in enumerate(plan["likes"]):
            if not _claim(db, step, tid in likes):
                result["skipped"] += 1
                continue
            await account.set_collection("track", tid, True)
            _completed(db, step)
            result["likes_added"] += 1
        for step, playlist in enumerate(plan["playlists"], start=len(plan["likes"])):
            if not _claim(db, step, await _present(account, cards, playlist)):
                result["skipped"] += 1
                continue
            await account.create_playlist(playlist["title"], playlist["tracks"])
            _completed(db, step)
            result["playlists_created"] += 1
    return result
