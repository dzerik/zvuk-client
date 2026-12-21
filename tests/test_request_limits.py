"""Rate and response diagnostics across catalogue, account and QR requests."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from zvuk_client import Client, OperationError, PersonalError, _rate

from .test_api import TOKEN, USER


@pytest.mark.parametrize("rate", [0, -1, True, float("inf"), float("nan"), "fast"])
def test_invalid_rates_are_rejected_before_use(rate):
    with pytest.raises(OperationError) as err:
        Client(rate_limit=rate)
    assert err.value.code == "invalid_rate_limit"


@pytest.mark.parametrize("setup_delay", [0.0, 0.05])
async def test_one_budget_for_concurrent_requests_and_session_setup(monkeypatch, setup_delay):
    now = 0.0
    starts = []
    build_request = httpx.AsyncClient.build_request

    def prepare(client, *args, **kwargs):
        nonlocal now
        request = build_request(client, *args, **kwargs)
        # A slow first request must not consume the interval before it is sent.
        if request.url.path.endswith("/profile"):
            now += setup_delay
        return request

    async def advance(delay):
        nonlocal now
        await asyncio.sleep(0)
        now += delay

    monkeypatch.setattr(httpx.AsyncClient, "build_request", prepare)
    monkeypatch.setattr(_rate, "monotonic", lambda: now)
    monkeypatch.setattr(_rate, "asyncio", SimpleNamespace(Lock=asyncio.Lock, sleep=advance))

    async def serve(req):
        starts.append(now)
        if req.url.path.endswith("/profile"):
            return httpx.Response(
                200, json={"result": USER if "x-auth-token" in req.headers else {"token": "guest"}}
            )
        if req.url.path.endswith("/session"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "device_code": "test",
                        "qr_authorization_url": "https://id.zvuk.com/login",
                        "expires_in": 30,
                    }
                },
            )
        return httpx.Response(200, json={"data": {"getTracks": [{"id": "42", "title": "Test"}]}})

    async with Client(TOKEN, rate_limit=50, transport=httpx.MockTransport(serve)) as c:
        await asyncio.gather(c.account.validate(), c.catalogue.get_token(), c.login.start())
        await asyncio.gather(c.get_track(42), c.get_track(42))
    assert len(starts) == 6
    assert min(b - a for a, b in zip(starts, starts[1:], strict=False)) == pytest.approx(0.02)


@pytest.mark.parametrize("mode", ["guest", "account", "login"])
@pytest.mark.parametrize("status", [418, 200])
async def test_challenge_is_never_auth_failure_or_invalid_json(mode, status):
    from zvuk_client import TransportError

    calls = []

    def serve(req):
        calls.append(req.url.path)
        return httpx.Response(status, html="<!doctype html><html>private-response</html>")

    async with Client(TOKEN, transport=httpx.MockTransport(serve), language="ru") as c:
        method = {
            "guest": c.catalogue.get_token,
            "account": c.account.validate,
            "login": c.login.start,
        }[mode]
        with pytest.raises(PersonalError if mode == "account" else TransportError) as error:
            await method()
    assert error.value.code == "access_challenge" and error.value.status == status
    assert "private-response" not in str(error.value) and error.value.__context__ is None
    if mode == "account":
        assert isinstance(error.value, PersonalError)
    assert len(calls) == 1


@pytest.mark.parametrize("personal", [True, False])
async def test_retry_after_is_available_without_replaying_request(personal):
    from zvuk_client import RateLimitError

    calls = []

    def serve(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/profile"):
            return httpx.Response(200, json={"result": USER if personal else {"token": "guest"}})
        return httpx.Response(429, headers={"Retry-After": "60"})

    async with Client(TOKEN if personal else None, transport=httpx.MockTransport(serve)) as c:
        with pytest.raises(RateLimitError) as err:
            if personal:
                await c.like_track(42)
            else:
                await c.get_track(42)
        assert err.value.retry_after == 60 and err.value.status == 429
        # A long server cooldown must not leave the next script call hanging.
        async with asyncio.timeout(1):
            with pytest.raises(RateLimitError) as later:
                if personal:
                    await c.like_track(43)
                else:
                    await c.get_track(43)
        assert later.value.status == 429
        assert 59 <= later.value.retry_after <= 60
        if personal:
            from zvuk_client import PersonalError

            assert isinstance(later.value, PersonalError)
    assert calls.count("/api/v1/graphql") == 1


async def test_long_service_cooldown_blocks_account_without_another_request():
    from zvuk_client import PersonalError, TransportError

    calls = []

    def serve(req):
        calls.append(req.url.path)
        return httpx.Response(503, headers={"Retry-After": "120"})

    async with Client(TOKEN, transport=httpx.MockTransport(serve)) as client:
        with pytest.raises(PersonalError) as original:
            await client.account.validate()
        assert original.value.status == 503
        async with asyncio.timeout(2):
            with pytest.raises(PersonalError) as account:
                await client.get_track(42)
            with pytest.raises(TransportError) as guest:
                await client.catalogue.get_token()
        assert account.value.status == 503
        assert guest.value.status == 503
        assert calls == ["/api/tiny/profile"]
