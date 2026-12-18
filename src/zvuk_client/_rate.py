"""Per-session Retry-After deadlines. This helper never retries a request."""

from __future__ import annotations

import asyncio
import math
from email.utils import parsedate_to_datetime
from time import monotonic, time

import httpx

from .errors import (
    OperationError,
    PersonalError,
    PersonalRateLimitError,
    RateLimitError,
    TransportError,
)


class RateLimit:
    """Pace JSON requests on one event loop, including concurrent callers."""

    def __init__(self, rate_limit: float | None = None, *, language: str | None = None) -> None:
        if rate_limit is not None and (
            type(rate_limit) not in (int, float)
            or not 0 < rate_limit <= 1e9
            or not math.isfinite(1.0 / rate_limit)
        ):
            raise OperationError("invalid_rate_limit", language=language)
        self._interval = 1.0 / rate_limit if rate_limit else 0.0
        self._lock = asyncio.Lock()
        self._until = 0.0
        self._cooldown: tuple[float, int] = (0.0, 0)

    def observe(
        self,
        response: httpx.Response,
        *,
        personal: bool = False,
        last_attempt: bool = True,
        body: bytes | None = None,
    ) -> None:
        """Remember server cooldowns and classify unexpected API replies safely."""
        status = response.status_code
        if status in (429, 503):
            delay = _retry_after(response.headers.get("Retry-After", ""))
            if delay:
                self._cooldown = max(self._cooldown, (monotonic() + delay, status))
            if status == 429 and (last_attempt or delay is not None):
                error = PersonalRateLimitError if personal else RateLimitError
                if delay is None:
                    raise error("rate_limited", status=status)
                raise error("rate_limited", status=status, retry_after=delay)
            return
        prefix = (response.content if body is None else body)[:128].lstrip().lower()
        if status == 418 or (
            status != 401
            and status < 500
            and (
                prefix.startswith((b"<!doctype html", b"<html"))
                or response.headers.get("Content-Type", "").lower().split(";")[0].strip()
                == "text/html"
            )
        ):
            challenge = PersonalError if personal else TransportError
            raise challenge("access_challenge", status=status)

    async def wait(self, *, personal: bool = False) -> None:
        """Pace requests and surface cooldowns that exceed the API timeout."""
        async with self._lock:
            while True:
                cooldown, status = self._cooldown
                now = monotonic()
                # Waiting out a long Retry-After would exhaust the 12s request budget.
                if cooldown - now >= 12:
                    if status == 429:
                        limited = PersonalRateLimitError if personal else RateLimitError
                        raise limited(
                            "rate_limited", status=status, retry_after=math.ceil(cooldown - now)
                        )
                    failure = PersonalError if personal else TransportError
                    raise failure("http_error", status=status)
                delay = max(self._until, cooldown) - now
                if delay <= 0:
                    break
                await asyncio.sleep(delay)
                # Another in-flight request may have extended the cooldown.
                if self._cooldown[0] == cooldown:
                    break
            self._until = monotonic() + self._interval


def _retry_after(header: str) -> int | None:
    if not header:
        return None
    try:
        seconds = (
            int(header)
            if header.isdecimal()
            else math.ceil(parsedate_to_datetime(header).timestamp() - time())
        )
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return max(0, min(seconds, 86400))
