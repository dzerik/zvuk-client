"""One private event loop per blocking client, shared by its bound resources."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Generator
from functools import wraps
from threading import current_thread
from typing import Concatenate, Generic, ParamSpec, TypeVar

from .errors import OperationError

_T = TypeVar("_T")
_R = TypeVar("_R")
_P = ParamSpec("_P")


class BlockingLoop:
    """Drive asynchronous calls sequentially in the creating thread."""

    def __init__(self, language: str):
        self.language = language
        self.closed = False
        self._thread = current_thread()
        self.check()
        # A custom factory leaves the caller's current default loop untouched.
        self._runner = asyncio.Runner(loop_factory=asyncio.new_event_loop)

    def check(self) -> None:
        """Reject unsafe calls before constructing a coroutine or starting I/O."""
        if self.closed:
            raise OperationError("client_closed", language=self.language)
        if current_thread() is not self._thread:
            raise OperationError("sync_thread", language=self.language)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        raise OperationError("sync_in_async", language=self.language)

    def call(
        self, method: Callable[_P, Awaitable[_R]], /, *args: _P.args, **kwargs: _P.kwargs
    ) -> _R:
        """Run an awaitable including async-generator next and close operations."""
        self.check()

        async def invoke() -> _R:
            return await method(*args, **kwargs)

        return self._runner.run(invoke())

    def iterate(self, source: AsyncIterator[_R]) -> Generator[_R, None, None]:
        """Advance lazily and release a partly consumed stream on early close."""
        try:
            while True:
                try:
                    value = self.call(source.__anext__)
                except StopAsyncIteration:
                    return
                yield value
        finally:
            close = getattr(source, "aclose", None)
            if close is not None and not self.closed:
                self.call(close)

    def close(self, cleanup: Callable[[], Awaitable[None]]) -> None:
        """Release HTTP resources and finalize outstanding async generators."""
        if self.closed:
            return
        self.check()
        try:
            self.call(cleanup)
        finally:
            self.closed = True
            self._runner.close()


class Blocking(Generic[_T]):
    """Bind the corresponding async object and its owner's loop."""

    def __init__(self, resource: _T, loop: BlockingLoop):
        self._async = resource
        self._loop = loop


def blocking(
    method: Callable[Concatenate[_T, _P], Awaitable[_R]],
) -> Callable[Concatenate[Blocking[_T], _P], _R]:
    """Preserve the parameters and return the awaited result to a script."""

    @wraps(method)
    def invoke(self: Blocking[_T], /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        return self._loop.call(method, self._async, *args, **kwargs)

    return invoke
