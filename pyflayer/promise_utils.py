# Ported from mineflayer/lib/promise_utils.js
# All timeouts are in milliseconds, matching the JS source.
import asyncio


async def sleep(ms):
    await asyncio.sleep(ms / 1000)


class Task:
    __slots__ = ('done', 'promise')

    def __init__(self, done, promise):
        self.done = done
        self.promise = promise

    def cancel(self, err):
        if not self.done:
            self.done = True
            if not self.promise.done():
                self.promise.set_exception(
                    err if isinstance(err, BaseException) else Exception(str(err)))

    def finish(self, result=None):
        if not self.done:
            self.done = True
            if not self.promise.done():
                self.promise.set_result(result)


class _DoneTask(Task):
    def cancel(self, err):
        pass

    def finish(self, result=None):
        pass


def createTask():
    loop = asyncio.get_event_loop()
    task = Task(False, loop.create_future())
    # Suppress "exception was never retrieved" warnings for fire-and-forget cancels
    task.promise.add_done_callback(lambda fut: fut.cancelled() or fut.exception())
    return task


def createDoneTask():
    loop = asyncio.get_event_loop()
    fut = loop.create_future()
    fut.set_result(None)
    return _DoneTask(True, fut)


async def onceWithCleanup(emitter, event, timeout=0, checkCondition=None):
    """Await one emission of `event` (optionally filtered by checkCondition),
    with an optional timeout in milliseconds. Resolves to the *list* of emitted
    args. The listener is always removed afterwards, including on timeout.
    """
    task = createTask()

    def onEvent(*data):
        if callable(checkCondition) and not checkCondition(*data):
            return
        task.finish(list(data))

    emitter.addListener(event, onEvent)

    timeout_handle = None
    if isinstance(timeout, (int, float)) and timeout > 0:
        loop = asyncio.get_event_loop()
        timeoutError = Exception(f'Event {event} did not fire within timeout of {int(timeout)}ms')

        def onTimeout():
            if not task.done:
                task.cancel(timeoutError)

        timeout_handle = loop.call_later(timeout / 1000, onTimeout)

    try:
        return await task.promise
    finally:
        if timeout_handle is not None:
            timeout_handle.cancel()
        emitter.removeListener(event, onEvent)


async def once(emitter, event, timeout=20000):
    return await onceWithCleanup(emitter, event, timeout=timeout)


async def withTimeout(awaitable, timeout):
    """Race `awaitable` against a timeout (milliseconds)."""
    try:
        return await asyncio.wait_for(asyncio.ensure_future(awaitable), timeout / 1000)
    except asyncio.TimeoutError:
        raise Exception('Promise timed out.') from None
