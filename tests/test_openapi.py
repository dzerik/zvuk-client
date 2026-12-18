"""Public HTTP documentation agrees with the requests emitted by the SDK."""

import json
from pathlib import Path

from openapi_spec_validator import validate


def test_tiny_http_contract():
    doc = json.loads((Path(__file__).parents[1] / "docs/openapi.json").read_text())
    validate(doc)
    assert doc["servers"] == [{"url": "https://zvuk.com/api"}]
    assert set(doc["paths"]) == {
        "/tiny/profile",
        "/tiny/search",
        "/tiny/lyrics",
        "/tiny/track/stream",
    }
    stream = doc["paths"]["/tiny/track/stream"]["get"]
    assert stream["security"] == [{"AuthToken": []}]
    assert stream["parameters"][1]["schema"]["enum"] == ["mid", "high", "flac"]
    assert doc["components"]["securitySchemes"]["AuthToken"]["name"] == "X-Auth-Token"
    assert {} in doc["paths"]["/tiny/profile"]["get"]["security"]
    assert doc["paths"]["/tiny/lyrics"]["get"]["security"] == [{"AuthToken": []}]
    params = doc["paths"]["/tiny/search"]["get"]["parameters"]
    assert {p["name"]: p["schema"]["type"] for p in params} == {
        "query": "string",
        "type": "string",
        "limit": "integer",
    }


async def test_http_reference_matches_public_and_authenticated_requests():
    import httpx
    from jsonschema import Draft202012Validator

    from zvuk_client import Client

    doc = json.loads((Path(__file__).parents[1] / "docs/openapi.json").read_text())
    seen = set()

    def reply(request):
        if request.url.path.endswith("/graphql"):
            return httpx.Response(200, json={"data": {"search": {}}})
        path = request.url.path.removeprefix("/api")
        spec = doc["paths"][path][request.method.lower()]
        seen.add(path)
        key = doc["components"]["securitySchemes"]["AuthToken"]["name"]
        if {} not in spec["security"]:
            assert request.headers.get(key)
        assert set(request.url.params) == {p["name"] for p in spec["parameters"]}
        for param in spec["parameters"]:
            v = request.url.params[param["name"]]
            if param["schema"]["type"] == "integer":
                v = int(v)
            Draft202012Validator(param["schema"]).validate(v)
        payload = {
            "/tiny/track/stream": {"stream": "https://cdn.zvuk.com/test"},
            "/tiny/search": {"search": {"tracks": {"items": []}}},
            "/tiny/lyrics": {"lyrics": "sample", "type": "text", "translation": None},
            "/tiny/profile": {"id": "7", "is_anonymous": False}
            if request.headers.get(key)
            else {"token": "guest"},
        }
        body = {"result": payload[path]}
        Draft202012Validator(
            spec["responses"]["200"]["content"]["application/json"]["schema"]
        ).validate(body)
        return httpx.Response(200, json=body)

    async with Client("test-personal-token", transport=httpx.MockTransport(reply)) as client:
        await client.catalogue.search("AC/DC", limit=4)
        assert await client.get_direct_stream_url(123) == "https://cdn.zvuk.com/test"
        lyrics = await client.account.lyrics("123")
        assert lyrics["lyrics"] == "sample"
    assert seen == set(doc["paths"])
