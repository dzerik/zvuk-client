"""Per-session Retry-After deadlines. This helper never retries a request."""

from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
from time import monotonic, time

import httpx


class RateLimit:
    def __init__(self) -> None:
        self._until = 0.0

    def observe(self, response: httpx.Response) -> None:
        header = response.headers.get("Retry-After")
        if not header or response.status_code not in (429, 503):
            return
        try:
            delay = (
                float(int(header))
                if header.isdecimal()
                else parsedate_to_datetime(header).timestamp() - time()
            )
        except (TypeError, ValueError, OverflowError, OSError):
            return
        if delay > 0:
            self._until = max(self._until, monotonic() + min(delay, 86400.0))

    async def wait(self) -> None:
        deadline = self._until
        while (delay := deadline - monotonic()) > 0:
            await asyncio.sleep(delay)
            if self._until == deadline:
                return
            deadline = self._until
