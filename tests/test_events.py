# Smoke tests for pyflayer.events (node-compatible EventEmitter on asyncio).
import asyncio

import pytest

from pyflayer.events import EventEmitter


def test_on_emit_sync():
    e = EventEmitter()
    got = []
    e.on('x', lambda a, b: got.append((a, b)))
    assert e.emit('x', 1, 2) is True
    assert got == [(1, 2)]
    assert e.emit('unlistened') is False


def test_once():
    e = EventEmitter()
    got = []
    e.once('x', lambda: got.append(1))
    e.emit('x')
    e.emit('x')
    assert got == [1]


def test_off():
    e = EventEmitter()
    got = []

    def fn():
        got.append(1)

    e.on('x', fn)
    e.off('x', fn)
    e.emit('x')
    assert got == []


def test_decorator_form():
    e = EventEmitter()
    got = []

    @e.on('x')
    def handler(val):
        got.append(val)

    e.emit('x', 7)
    assert got == [7]


def test_listener_count():
    e = EventEmitter()
    e.on('x', lambda: None)
    e.on('x', lambda: None)
    assert e.listenerCount('x') == 2
    e.removeAllListeners('x')
    assert e.listenerCount('x') == 0


def test_emit_error_no_listener_raises():
    e = EventEmitter()
    with pytest.raises(RuntimeError):
        e.emit('error', RuntimeError('boom'))


def test_async_listener_scheduled():
    async def main():
        e = EventEmitter()
        got = []

        @e.on('x')
        async def handler(val):
            got.append(val)

        e.emit('x', 42)
        await asyncio.sleep(0)  # let the scheduled coroutine run
        return got

    assert asyncio.run(main()) == [42]


def test_wait_for():
    async def main():
        e = EventEmitter()
        asyncio.get_event_loop().call_soon(lambda: e.emit('ready', 'ok'))
        return await e.wait_for('ready', timeout=5)

    result = asyncio.run(main())
    assert 'ok' in (result if isinstance(result, (list, tuple)) else [result])
