"""One device per installation, independent of login state."""

import asyncio
import json
from uuid import UUID

import httpx
import pytest

from zvuk_client import Client, DeviceLimitExceeded, OperationError, load_device_id
from zvuk_client.cli import main

from .test_api import TOKEN, mock


async def test_device_survives_restarts_and_concurrent_creation(tmp_path):
    path = tmp_path / "local" / "device"
    ids = await asyncio.gather(*(asyncio.to_thread(load_device_id, path) for _ in range(12)))
    assert len(set(ids)) == 1 and UUID(ids[0]).version == 4
    assert path.read_text().strip() == load_device_id(path) == ids[0]
    path.write_text("invalid id\n")
    with pytest.raises(OperationError):
        load_device_id(path)
    assert path.read_text() == "invalid id\n"


@pytest.mark.parametrize("token", [None, TOKEN])
@pytest.mark.parametrize("status", [200, 403, 429])
async def test_limit_no_automatic_rotation_or_retry(token, status):
    calls = []
    response = httpx.Response(status, json={"errors": [{"message": "Device ID limit exceeded"}]})
    api = mock(calls, response)

    async def handler(req):
        assert req.headers["x-device-id"] == "installed-device"
        return await api.handle_async_request(req)

    async with Client(
        token, device_id="installed-device", language="ru", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(DeviceLimitExceeded) as caught:
            await client.api.get_stream(ids=[42])
    assert len(calls) == 1
    assert caught.value.code == "device_limit" and "лимит" in str(caught.value)


async def test_no_injected_headers():
    with pytest.raises(OperationError):
        Client(device_id="abc\r\nBad: thing")


def test_cli_stream_hides_links_by_default(monkeypatch, capsys):
    from zvuk_client import cli

    from .test_audio import URL, source

    monkeypatch.setenv("ZVUK_TOKEN", TOKEN)
    monkeypatch.setenv("ZVUK_DEVICE_ID", "my-installation")
    monkeypatch.setattr(
        cli,
        "Client",
        lambda **options: Client(**options, transport=mock([], source(high=URL + "?secret"))),
    )
    assert main(["stream", "42"]) == 0
    data = capsys.readouterr().out
    assert "secret" not in data and json.loads(data)["quality"] == "high"
    assert main(["stream", "42", "--show-url"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == URL + "?secret"
