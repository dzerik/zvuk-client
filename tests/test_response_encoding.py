"""HTTP response limits must apply before HTTPX reads a network stream."""

import ssl

import httpx
import pytest

from zvuk_client import Client, ZvukError

from .test_api import TOKEN, USER


class Body(httpx.AsyncByteStream):
    read = False
    closed = False

    async def __aiter__(self):
        self.read = True
        yield b'{"result":{"token":"guest"}}'

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("mode", ["guest", "account", "login", "atlas", "link"])
@pytest.mark.parametrize("encoding", ["gzip", "identity, identity", "unknown"])
async def test_reject_encoded_response_before_reading(mode, encoding):
    requests = []
    body = Body()

    def serve(request):
        if mode == "atlas" and request.url.host == "zvuk.com":
            return httpx.Response(200, json={"result": USER})
        requests.append(request)
        return httpx.Response(200, headers={"Content-Encoding": encoding}, stream=body)

    async with Client(TOKEN, transport=httpx.MockTransport(serve)) as client:
        if mode == "link":
            assert await client.catalogue.resolve_link("https://share.zvuk.com/x") is None
        else:
            method = {
                "guest": client.catalogue.get_token,
                "account": client.account.validate,
                "login": client.login.start,
                "atlas": client.account.atlas,
            }[mode]
            with pytest.raises(ZvukError):
                await method()

    assert not body.read
    assert body.closed
    assert len(requests) == 1
    assert requests[0].headers["accept-encoding"] == "identity"
    if mode == "atlas":
        assert requests[0].url.host == "atlas.zvuk.com"


async def test_accept_identity_and_close_the_response():
    body = Body()

    def serve(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, headers={"Content-Encoding": "Identity"}, stream=body)

    async with Client(transport=httpx.MockTransport(serve)) as client:
        assert await client.catalogue.get_token() == "guest"
    assert body.read and body.closed


@pytest.mark.parametrize("custom", [False, True])
async def test_catalogue_and_account_enable_tls_verification(monkeypatch, custom):
    context = ssl.create_default_context() if custom else None
    original = httpx.AsyncClient
    settings = []

    def make_client(**kwargs):
        settings.append(kwargs.get("verify", True))
        return original(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", make_client)
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200, json={"result": USER if "x-auth-token" in req.headers else {"token": "guest"}}
        )
    )
    async with Client(TOKEN, ssl_context=context, transport=transport) as client:
        await client.catalogue.get_token()
        await client.account.validate()
    expected = context if custom else True
    assert settings == [expected, expected]
