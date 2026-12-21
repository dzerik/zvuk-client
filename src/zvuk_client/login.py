"""One device sign-in at a time. Never log codes, confirmation URLs or access tokens."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from ssl import SSLContext
from time import monotonic
from typing import Any
from uuid import uuid4

import httpx

from . import device
from ._http import is_identity, tls_verify
from ._i18n import Localized
from ._rate import RateLimit
from .errors import OperationError, TransportError, api_call
from .zvuk_catalogue import USER_AGENT


@dataclass(frozen=True, slots=True)
class LoginChallenge:
    """Open url in the user's browser, or render it as a QR code locally."""

    url: str = field(repr=False)
    expires_in: int
    interval: int = 2


class DeviceLogin(Localized):
    """Isolated confirmation channel. The caller owns storage of the returned token."""

    def __init__(
        self,
        *,
        device_id: str | None = None,
        language: str = "en",
        rate_limit: float | RateLimit | None = None,
        ssl_context: SSLContext | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        super().__init__(language)
        self._rate = (
            rate_limit
            if isinstance(rate_limit, RateLimit)
            else RateLimit(rate_limit, language=self.language)
        )
        self._id = device_id if device_id is not None else str(uuid4())
        device.headers(self._id, self.language)
        self._ssl = ssl_context
        self._transport = transport
        self._owned = transport is None
        self._generation = 0
        self._pending = ""
        self._deadline = 0.0
        self._next = 0.0
        self._closed = False
        self._lock = asyncio.Lock()
        self._cookies = httpx.Cookies()

    def cancel(self) -> None:
        """Invalidate the current challenge, including a request in flight."""
        self._generation += 1
        self._pending = ""

    async def aclose(self) -> None:
        self.cancel()
        self._closed = True
        if self._owned and self._transport:
            await self._transport.aclose()

    async def _request(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        token: str | None = None,
        body: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if self._closed:
            raise OperationError("login_expired")
        if self._transport is None:
            self._transport = httpx.AsyncHTTPTransport(
                verify=tls_verify(self._ssl), trust_env=False
            )
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        if token:
            headers["X-Auth-Token"] = token
        request = httpx.Request(
            "GET" if params else "POST",
            "https://zvuk.com/api/tiny/" + path,
            params=params,
            json=body,
            headers=headers,
            extensions={"timeout": httpx.Timeout(10).as_dict()},
        )
        # AsyncClient logs the URL, which would expose device_code during polling.
        try:
            async with asyncio.timeout(12):
                cookies = self._cookies
                for attempt in range(2):
                    cookies.set_cookie_header(request)
                    await self._rate.wait()
                    response = await self._transport.handle_async_request(request)
                    response.request = request
                    cookies.extract_cookies(response)
                    if response.status_code not in (307, 308):
                        break
                    await response.aclose()
                    if (
                        attempt
                        or "location" not in response.headers
                        or request.url.join(response.headers["location"]) != request.url
                    ):
                        raise OperationError("login_failed")
                    request.headers.pop("Cookie", None)
                try:
                    if not is_identity(response):
                        raise OperationError("login_failed")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes(4096):
                        raw.extend(chunk)
                        if len(raw) > 65536:
                            raise OperationError("login_failed")
                    self._rate.observe(response, body=bytes(raw))
                    if token and response.is_success:
                        return {}
                    data = httpx.Response(response.status_code, content=bytes(raw)).json()
                    device.check_limit(data)
                    if response.is_success and isinstance(data, dict):
                        result = data.get("result", data)
                        if isinstance(result, dict):
                            return result
                finally:
                    await response.aclose()
        except (OperationError, TransportError):
            raise
        except (TimeoutError, httpx.TimeoutException):
            raise TransportError("timeout") from None
        except (ValueError, RecursionError, OSError, httpx.HTTPError, httpx.InvalidURL):
            pass
        raise OperationError("login_failed")

    @api_call
    async def start(self) -> LoginChallenge:
        """Create a fresh challenge. No existing account is modified."""
        self.cancel()
        self._cookies = httpx.Cookies()
        generation = self._generation
        data = await self._request("login/qr/session", body={"device_id": self._id})
        code = data.get("device_code")
        url = data.get("qr_authorization_url")
        duration = data.get("expires_in")
        if generation != self._generation:
            raise OperationError("login_expired")
        if (
            not isinstance(url, str)
            or not re.fullmatch(r"https://id\.zvuk\.com/[^\s\\]{1,2048}", url)
            or not isinstance(code, str)
            or not re.fullmatch(r"[!-~]{1,512}", code)
            or type(duration) is not int
            or not 1 <= duration <= 3600
        ):
            raise OperationError("login_failed")
        self._pending = code
        self._deadline = monotonic() + duration
        self._next = monotonic() + 2
        return LoginChallenge(url, duration)

    @api_call
    async def poll(self) -> str | None:
        """Return a confirmed token once, or None while waiting. Rate limited per challenge."""
        generation = self._generation
        async with self._lock:
            if generation != self._generation or not self._pending or monotonic() >= self._deadline:
                raise OperationError("login_expired")
            if monotonic() < self._next:
                return None
            self._next = monotonic() + 2
            data = await self._request("login/qr/token", params={"device_code": self._pending})
            token = data.get("access_token")
            success = (
                data.get("status") == "success"
                and isinstance(token, str)
                and re.fullmatch(r"[!-~]{1,4096}", token)
            )
            if generation != self._generation or monotonic() >= self._deadline:
                if success and isinstance(token, str) and not self._closed:
                    await self.revoke(token)
                raise OperationError("login_expired")
            if data.get("status") == "pending":
                return None
            self.cancel()
            if success:
                return token
            raise OperationError("login_failed")

    async def wait(self) -> str:
        """Wait for confirmation or expiration. Use cancel() to stop waiting."""
        generation = self._generation
        while generation == self._generation and self._pending:
            await asyncio.sleep(max(0, min(self._next, self._deadline) - monotonic()))
            if generation != self._generation:
                break
            if token := await self.poll():
                return token
        raise OperationError("login_expired", language=self.language)

    @api_call
    async def revoke(self, token: str) -> None:
        """Revoke the supplied session remotely. This affects all holders of that token."""
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
            raise OperationError("login_failed")
        await self._request("logout", token=token)
