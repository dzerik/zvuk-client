"""The application only sees the browser URL and an explicitly claimed token."""

import json
import logging

import httpx
import pytest

from zvuk_client import Client, OperationError


async def test_device_signin_is_isolated_and_consumed_once(caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="httpx")
    calls = []

    def handle(req):
        calls.append(req.url.path)
        assert req.url.host == "zvuk.com"
        assert not {"cookie", "x-auth-token"}.intersection(req.headers)
        if len(calls) == 1:
            assert req.method == "POST" and json.loads(req.content) == {"device_id": "test-device"}
            return httpx.Response(
                200,
                json={
                    "result": {
                        "device_code": "test-private-code",
                        "expires_in": 300,
                        "qr_authorization_url": "https://id.zvuk.com/login?test-private-code",
                    }
                },
            )
        assert req.url.params["device_code"] == "test-private-code"
        return httpx.Response(
            200,
            json={
                "result": {"status": "pending"}
                if len(calls) == 2
                else {"status": "success", "access_token": "sample-bearer-54321"}
            },
        )

    async with Client(transport=httpx.MockTransport(handle), device_id="test-device") as c:
        now = 0
        monkeypatch.setattr("zvuk_client.login.monotonic", lambda: now)
        session = await c.login.start()
        assert session.url.startswith("https://id.zvuk.com/") and session.expires_in == 300
        assert "test-private-code" not in repr(session)
        assert await c.login.poll() is None and len(calls) == 1
        now = 2
        assert await c.login.poll() is None and len(calls) == 2
        now = 5
        assert await c.login.poll() == "sample-bearer-54321"
        with pytest.raises(OperationError):
            await c.login.poll()
    assert "test-private-code" not in caplog.text
    assert calls == [
        "/api/tiny/login/qr/session",
        "/api/tiny/login/qr/token",
        "/api/tiny/login/qr/token",
    ]


@pytest.mark.parametrize("foreign", [True, False])
async def test_login_handshake_only_replays_exact_request_with_session_cookies(
    foreign, monkeypatch
):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        assert req.url.host == "zvuk.com"
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "device_code": "test-code",
                        "expires_in": 300,
                        "qr_authorization_url": "https://id.zvuk.com/login",
                    }
                },
            )
        if len(calls) == 2:
            return httpx.Response(
                307,
                headers={
                    "Location": "https://unrelated.example/" if foreign else str(req.url),
                    "Set-Cookie": "session=ok; Secure; Path=/",
                },
            )
        assert req.headers["cookie"] == "session=ok"
        return httpx.Response(200, json={"result": {"status": "pending"}})

    async with Client(transport=httpx.MockTransport(handler)) as client:
        now = 0
        monkeypatch.setattr("zvuk_client.login.monotonic", lambda: now)
        await client.login.start()
        now = 2
        if foreign:
            with pytest.raises(OperationError):
                await client.login.poll()
            assert len(calls) == 2
        else:
            assert await client.login.poll() is None
            assert len(calls) == 3
        client.login.cancel()
        with pytest.raises(OperationError):
            await client.login.poll()


@pytest.mark.parametrize("event", ["expired", "cancel", "superseded"])
async def test_late_approval_cannot_replace_new_session(event, monkeypatch):
    now = 0
    monkeypatch.setattr("zvuk_client.login.monotonic", lambda: now)
    revoked = []

    async def reply(req):
        nonlocal now
        if req.url.path.endswith("/session"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "device_code": "test",
                        "expires_in": 10,
                        "qr_authorization_url": "https://id.zvuk.com/login",
                    }
                },
            )
        if req.url.path.endswith("/logout"):
            revoked.append(req.headers["X-Auth-Token"])
            return httpx.Response(204)
        if event == "expired":
            now = 10
        elif event == "cancel":
            c.login.cancel()
        else:
            await c.login.start()
        return httpx.Response(
            200, json={"result": {"status": "success", "access_token": "discard-me"}}
        )

    async with Client(transport=httpx.MockTransport(reply)) as c:
        await c.login.start()
        now = 2
        with pytest.raises(OperationError) as error:
            await c.login.poll()
        assert error.value.code == "login_expired"
        assert revoked == ["discard-me"]
        if event == "superseded":
            assert await c.login.poll() is None
