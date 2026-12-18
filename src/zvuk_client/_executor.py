"""Dispatch only the documents shipped in this package."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from importlib.resources import files
from typing import Any

from ._i18n import Localized
from .errors import OperationError, api_call
from .zvuk_client import ZvukClient
from .zvuk_personal import PersonalAuthError, PersonalZvuk


class Unset(Enum):
    OMIT = 0


OMIT = Unset.OMIT


@dataclass(frozen=True, slots=True)
class Variable:
    name: str
    type: str
    required: bool


@dataclass(frozen=True, slots=True)
class Operation:
    method: str
    kind: str
    filename: str
    write: bool
    variables: tuple[Variable, ...]


@lru_cache(maxsize=256)
def _load(filename: str) -> str:
    return files("zvuk_client").joinpath("operations", filename).read_text(encoding="utf-8")


def _valid(value: Any, schema: str) -> bool:
    if value is None:
        return not schema.endswith("!")
    core = schema.removesuffix("!")
    if core.startswith("["):
        return isinstance(value, list) and all(_valid(v, core[1:-1]) for v in value)
    if core == "ID":
        return type(value) is int or (isinstance(value, str) and bool(value.strip()))
    if core == "Boolean":
        return isinstance(value, bool)
    if core in ("Int", "PositiveInt", "NonNegativeInt"):
        lower = {"Int": -(2**31), "PositiveInt": 1, "NonNegativeInt": 0}
        return type(value) is int and lower[core] <= value < 2**31
    if core.endswith("Input") or core in ("PlaylistItem", "PersonalWaveOptions"):
        return isinstance(value, dict)
    return isinstance(value, str)


def _values(op: Operation, variables: Mapping[str, Any] | None) -> dict[str, Any]:
    if variables is not None and not isinstance(variables, Mapping):
        raise OperationError("invalid_variables")
    values = {k: v for k, v in (variables or {}).items() if v is not OMIT}
    if values.keys() - {v.name for v in op.variables}:
        raise OperationError("unknown_variable")
    for v in op.variables:
        if v.name not in values:
            if v.required:
                raise OperationError("missing_variable", name=v.name, type=v.type)
        elif not _valid(values[v.name], v.type):
            raise OperationError("invalid_variable", name=v.name, type=v.type)
    try:
        json.dumps(values, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise OperationError("invalid_json") from None
    return values


class Executor(Localized):
    def __init__(
        self, catalogue: ZvukClient, account: PersonalZvuk | None, registry: Mapping[str, Operation]
    ):
        super().__init__(catalogue.language)
        self._catalogue = catalogue
        self._account = account
        self._registry = registry

    @api_call
    async def execute(
        self, name: str, variables: Mapping[str, Any] | None = None, *, confirm: bool = False
    ) -> dict[str, Any]:
        """Run a named operation and return its GraphQL data without the envelope."""
        op = self._registry.get(name)
        if op is None:
            raise OperationError("unknown_operation")
        if op.write:
            if self._account is None:
                raise PersonalAuthError("write_auth_required")
            if confirm is not True:
                raise OperationError("confirmation_required")
        params = _values(op, variables)
        document = await asyncio.to_thread(_load, op.filename)
        if self._account is not None:
            return await self._account._graphql(document, raw=True, **params)
        return await self._catalogue._graphql(document, params, strict=True)
