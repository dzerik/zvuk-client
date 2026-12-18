"""Explicit device identity for applications that persist a Zvuk session."""

from __future__ import annotations

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import httpx

from .errors import OperationError, ZvukError


class DeviceLimitExceeded(ZvukError):
    """The service rejected this device. Never rotate IDs to retry it."""


def _validate(value: str, language: str | None = None) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", value):
        raise OperationError("invalid_device_id", language=language)
    return value


def load_device_id(path: str | os.PathLike[str], *, initial: str | None = None) -> str:
    """Load an ID or atomically create one using initial (or a new UUID) on first use."""
    target = Path(path)
    try:
        return _validate(target.read_text(encoding="utf-8").rstrip("\r\n"))
    except FileNotFoundError:
        pass
    value = str(uuid4()) if initial is None else _validate(initial)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A competing process may win. Never overwrite an existing identity.
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write((value + "\n").encode())
            tmp.close()
            try:
                os.link(name, target)
            except FileExistsError:
                pass
        finally:
            name.unlink(missing_ok=True)
    return _validate(target.read_text(encoding="utf-8").rstrip("\r\n"))


def headers(device_id: str | None, language: str) -> dict[str, str]:
    return {} if device_id is None else {"X-Device-Id": _validate(device_id, language)}


def check_limit(body: object) -> None:
    if not isinstance(body, dict):
        return
    errors = body.get("errors")
    for item in [body, body.get("error"), *(errors if isinstance(errors, list) else [])]:
        if isinstance(item, dict):
            item = item.get("message")
        if isinstance(item, str) and item.strip().casefold() == "device id limit exceeded":
            raise DeviceLimitExceeded("device_limit")


def check_failure(response: httpx.Response) -> None:
    if response.is_error:
        try:
            check_limit(response.json())
        except (ValueError, RecursionError):
            pass
