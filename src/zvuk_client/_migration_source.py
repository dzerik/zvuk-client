"""Read the current user's own playlists and liked tracks through the optional SDK."""

from __future__ import annotations

from typing import Any

from .errors import OperationError


def _reference(track: Any) -> str:
    album = getattr(track, "album_id", None)
    if track.id is None:
        raise ValueError
    return f"{track.id}:{album}" if album else str(track.id)


def _track(key: str, data: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"id": key}
    if not data:
        return row
    if data.title:
        row["title"] = data.title
    row["artists"] = [artist.name for artist in data.artists if artist.name]
    if data.albums:
        album_id = key.partition(":")[2]
        album = next((a for a in data.albums if str(a.id) == album_id), data.albums[0])
        if album.title:
            row["album"] = album.title
    for field in ("version", "explicit", "duration_ms"):
        if (value := getattr(data, field, None)) is not None:
            row[field] = value
    return row


def export_yandex(client: Any) -> dict[str, Any]:
    """Read an initialized, authorized synchronous yandex_music.Client, excluding tokens."""
    try:
        likes = [_reference(t) for t in client.users_likes_tracks().tracks]
        keys = dict.fromkeys(likes)
        playlists = []
        for summary in client.users_playlists_list():
            playlist = client.users_playlists(summary.kind)
            if playlist.track_count is not None and playlist.track_count != len(playlist.tracks):
                raise ValueError
            refs = [_reference(t) for t in playlist.tracks]
            keys.update(dict.fromkeys(refs))
            playlists.append(dict(id=str(summary.kind), title=playlist.title, tracks=refs))

        ordered = list(keys)
        rows = {}
        for offset in range(0, len(ordered), 100):
            batch = ordered[offset : offset + 100]
            found = {str(t.id): t for t in client.tracks(batch) if t is not None}
            for key in batch:
                rows[key] = _track(key, found.get(key.partition(":")[0]))
        return {
            "likes": [rows[k] for k in likes],
            "playlists": [{**p, "tracks": [rows[k] for k in p["tracks"]]} for p in playlists],
        }
    except Exception:
        # SDK errors can include the request, environment or account identifiers.
        raise OperationError("yandex_read") from None
