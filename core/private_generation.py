"""Task-scoped route requirement inherited by nested model calls."""
from contextlib import aclosing, contextmanager
from contextvars import ContextVar
from pathlib import Path
from collections.abc import Callable

required_root: ContextVar[Path | None] = ContextVar("wileyai_private_generation_root", default=None)
route_check: ContextVar[Callable | None] = ContextVar("wileyai_per_send_policy",default=None)


@contextmanager
def checked_route(check):
    marker=route_check.set(check)
    try:
        yield
    finally:
        route_check.reset(marker)


async def checked_output(iterator, check):
    # Each pull can run under a different asyncio Task when cancellation races a response.
    async with aclosing(iterator):
        while True:
            with checked_route(check):
                try:
                    value = await anext(iterator)
                except StopAsyncIteration:
                    return
            yield value


@contextmanager
def local_processing(root):
    marker = required_root.set(root)
    try:
        yield
    finally:
        required_root.reset(marker)
