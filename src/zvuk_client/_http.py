"""Shared HTTP settings for catalogue, account and streaming requests."""

from collections.abc import Awaitable, Callable
from ssl import SSLContext
from typing import Literal

import httpx


def tls_verify(context: SSLContext | None) -> SSLContext | Literal[True]:
    """Keep HTTPX certificate verification on unless given a custom TLS context."""
    if isinstance(context, SSLContext):
        return context
    return True


def is_identity(response: httpx.Response) -> bool:
    # Headers.get joins repeated fields with commas, so lists are rejected too.
    return response.headers.get("content-encoding", "identity").strip().lower() == "identity"


async def _request_identity(request: httpx.Request) -> None:
    request.headers["Accept-Encoding"] = "identity"


async def _check_encoding(response: httpx.Response) -> None:
    if not is_identity(response):
        raise httpx.DecodingError("Unsupported Content-Encoding", request=response.request)


def identity_hooks() -> dict[str, list[Callable[..., Awaitable[None]]]]:
    """Also cover manually built requests and reject compression before HTTPX reads a body."""
    return {"request": [_request_identity], "response": [_check_encoding]}
