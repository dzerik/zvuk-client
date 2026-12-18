"""Schema-independent checks and wire tests for every shipped GraphQL document."""

import inspect
import json
from importlib.resources import files

import httpx
import pytest
from graphql import build_schema, parse, specified_rules, validate

from zvuk_client import Client, operations

from .test_zvuk_personal import TOKEN, USER

# The provider does not publish an SDL. Only run rules independent of server fields.
SCHEMA = build_schema("type Query { dummy: Int } type Mutation { dummy: Int }")
RULES = [
    rule
    for rule in specified_rules
    if rule.__name__
    in {
        "NoUnusedVariablesRule",
        "NoUndefinedVariablesRule",
        "NoUnusedFragmentsRule",
        "UniqueFragmentNamesRule",
        "KnownFragmentNamesRule",
        "NoFragmentCyclesRule",
        "UniqueVariableNamesRule",
        "UniqueArgumentNamesRule",
        "UniqueInputFieldNamesRule",
        "UniqueOperationNamesRule",
    }
]


def example(schema):
    core = schema.removesuffix("!")
    if core.startswith("["):
        return [example(core[1:-1])]
    if core == "Boolean":
        return False
    if core in {"PositiveInt", "NonNegativeInt", "Int"}:
        return 2
    if core.endswith("Input") or core in {"PlaylistItem", "PersonalWaveOptions"}:
        return {"id": "7"}
    return "7"


@pytest.mark.parametrize("name", operations)
async def test_named_method_sends_expected_operation_once(name):
    op = operations[name]
    source = files("zvuk_client").joinpath("operations", op.filename).read_text(encoding="utf-8")
    assert not validate(SCHEMA, parse(source), rules=RULES)
    values = {v.name: example(v.type) for v in op.variables}
    calls = []

    def serve(request):
        if request.url.path == "/api/tiny/profile":
            profile = USER if request.headers.get("x-auth-token") else {"is_anonymous": True}
            return httpx.Response(200, json={"result": profile})
        assert request.url.path == "/api/v1/graphql" and request.method == "POST"
        assert request.headers["x-auth-token"] == TOKEN
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"data": {"result": name}})

    async with Client(TOKEN, transport=httpx.MockTransport(serve)) as client:
        method = getattr(client.api, op.method)
        params = [key for key in inspect.signature(method).parameters if key != "confirm"]
        kwargs = dict(zip(params, values.values(), strict=True))
        if op.write:
            kwargs["confirm"] = True
        assert await method(**kwargs) == {"result": name}
    assert calls == [{"query": source, "variables": values}]
