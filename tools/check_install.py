"""Run outside src, with only the installed distribution and runtime dependencies."""

import asyncio
import json
import subprocess
import sys
from importlib.metadata import distribution
from importlib.resources import files

import httpx

from zvuk_client import Client, OperationError, operations


async def check():
    dist = distribution("zvuk-client")
    assert str(dist.locate_file("zvuk_client")) == str(files("zvuk_client"))
    installed = {p.name for p in (dist.files or ())}
    assert {name for name in installed if name.startswith("LICENSE")} == {"LICENSE"}
    assert {
        "LEGAL.md",
        "py.typed",
        "zvuk_client.mo",
        "zvuk_client.po",
    } <= installed
    notices = files("zvuk_client").joinpath("LEGAL.md").read_text(encoding="utf-8")
    for owner in ("TohaRG2", "Anton", "tayga16"):
        assert f"Copyright (c) 2026 {owner}" in notices
    assert {op.filename for op in operations.values()} == {
        n for n in installed if n.endswith(".graphql")
    }
    assert len(operations) == 155
    cli = json.loads(subprocess.check_output([sys.executable, "-m", "zvuk_client", "operations"]))
    assert cli.keys() == operations.keys()
    help_text = subprocess.check_output(
        [sys.executable, "-m", "zvuk_client", "login", "--lang", "ru", "--help"], text=True
    )
    assert "QR" in help_text and "--local" in help_text

    def reply(request):
        if request.url.path == "/api/tiny/profile":
            return httpx.Response(200, json={"result": {"token": "guest"}})
        assert "query getSearchAutocomplete(" in json.loads(request.content)["query"]
        return httpx.Response(200, json={"data": {"searchAutocomplete": []}})

    async with Client(transport=httpx.MockTransport(reply)) as client:
        assert await client.api.get_search_autocomplete(query="AC/DC") == {"searchAutocomplete": []}
    async with Client(language="ru") as client:
        try:
            await client.execute("notRegistered")
        except OperationError as error:
            assert error.code == "unknown_operation"
            assert error.message == "Неизвестная операция GraphQL."
            assert error.translate("en") == "Unknown GraphQL operation."
        else:
            raise AssertionError("Unexpected successful operation")
    print(sys.version.split()[0], dist.name, dist.version, len(operations), "operations")


if __name__ == "__main__":
    asyncio.run(check())
