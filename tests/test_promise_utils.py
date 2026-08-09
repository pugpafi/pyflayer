# Smoke tests for pyflayer.promise_utils (port of mineflayer lib/promise_utils.js).
import asyncio
import time

import pytest

from pyflayer.events import EventEmitter
from pyflayer.promise_utils import createDoneTask, createTask, once, sleep, withTimeout


def test_sleep_is_milliseconds():
    async def main():
        start = time.monotonic()
        await sleep(50)
        return time.monotonic() - start

    elapsed = asyncio.run(main())
    assert 0.03 < elapsed < 1.0


def test_create_task():
    async def main():
        task = createTask()
        assert not task.done
        task.finish('result')
        assert task.done
        return await task.promise

    assert asyncio.run(main()) == 'result'


def test_create_done_task():
    async def main():
        task = createDoneTask()
        assert task.done

    asyncio.run(main())


def test_once_resolves_on_event():
    async def main():
        e = EventEmitter()
        asyncio.get_event_loop().call_soon(lambda: e.emit('hello', 1, 2))
        return await once(e, 'hello')

    assert list(asyncio.run(main())) == [1, 2]


def test_with_timeout_expires():
    async def main():
        await withTimeout(asyncio.sleep(10), 50)  # 50 ms

    with pytest.raises(Exception):
        asyncio.run(main())
