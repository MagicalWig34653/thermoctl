"""Serialized background database work, with network I/O on the service loop."""

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from threading import Event, Thread
from typing import Any

_database_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar(
    "background_database_loop", default=None
)
_service_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar(
    "background_service_loop", default=None
)
_cancel_requested: ContextVar[Event | None] = ContextVar(
    "background_cancel_requested", default=None
)


async def _on_loop[T](
    target: asyncio.AbstractEventLoop, operation: Callable[[], Coroutine[Any, Any, T]]
) -> T:
    """Forward cancellation and wait for cleanup on the loop that owns the task."""
    caller = asyncio.get_running_loop()
    result: asyncio.Future[T] = caller.create_future()
    cancel_requested = Event()

    def completed(task: asyncio.Task[T]) -> None:
        if task.cancelled():
            caller.call_soon_threadsafe(result.cancel)
        elif (error := task.exception()) is not None:
            caller.call_soon_threadsafe(result.set_exception, error)
        else:
            caller.call_soon_threadsafe(result.set_result, task.result())

    async def invoke() -> T:
        return await operation()

    task: asyncio.Task[T]

    def start() -> None:
        nonlocal task
        token = _cancel_requested.set(cancel_requested)
        try:
            task = target.create_task(invoke())
            task.add_done_callback(completed)
        finally:
            _cancel_requested.reset(token)

    def cancel() -> None:
        task.cancel()

    target.call_soon_threadsafe(start)
    try:
        return await asyncio.shield(result)
    except asyncio.CancelledError:
        cancel_requested.set()
        if not result.done():
            target.call_soon_threadsafe(cancel)
        # A synchronous DB call cannot be interrupted. Finish its session
        # cleanup before e.g. releasing the leadership claim on shutdown.
        while not result.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait((result,))
        with suppress(asyncio.CancelledError):
            result.exception()
        raise


@asynccontextmanager
async def database_worker() -> AsyncIterator[None]:
    """Share one worker between background sessions, including SQLite writers.

    The worker can run other jobs while a job is awaiting network I/O, just as
    before. Synchronous parts still cannot interleave with each other.
    """
    loop = asyncio.new_event_loop()
    caller = asyncio.get_running_loop()
    closed: asyncio.Future[None] = caller.create_future()

    def serve() -> None:
        try:
            loop.run_forever()
        finally:
            loop.close()
            caller.call_soon_threadsafe(closed.set_result, None)

    thread = Thread(target=serve, name="thermoctl-db")
    thread.start()
    database_token = _database_loop.set(loop)
    service_token = _service_loop.set(caller)
    try:
        yield
    finally:
        _service_loop.reset(service_token)
        _database_loop.reset(database_token)
        loop.call_soon_threadsafe(loop.stop)
        await closed


async def run_database[T](operation: Callable[[], Coroutine[Any, Any, T]]) -> T:
    worker = _database_loop.get()
    if worker is None:
        # Standalone invocations without an application lifespan.
        async with database_worker():
            return await run_database(operation)
    return await _on_loop(worker, operation)


async def run_sql[**P, T](operation: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    async def work() -> T:
        return operation(*args, **kwargs)

    return await run_database(work)


async def on_service_loop[**P, T](
    operation: Callable[P, Coroutine[Any, Any, T]], *args: P.args, **kwargs: P.kwargs
) -> T:
    service = _service_loop.get()
    if service is None or service is asyncio.get_running_loop():
        return await operation(*args, **kwargs)
    cancellation = _cancel_requested.get()

    def check_cancellation() -> None:
        if cancellation is not None and cancellation.is_set():
            raise asyncio.CancelledError

    async def invoke() -> T:
        check_cancellation()
        return await operation(*args, **kwargs)

    # A worker returning from SQL must not start a send if shutdown already
    # cancelled the cycle. Check again after crossing to the service loop.
    check_cancellation()
    return await _on_loop(service, invoke)
