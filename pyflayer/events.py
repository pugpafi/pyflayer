# EventEmitter and timer helpers based on Node's events API.
import asyncio
import inspect
import logging

logger = logging.getLogger(__name__)


class EventEmitter:
    """Node-compatible event emitter.

    Listeners may be plain callables or coroutine functions. Sync listeners run
    synchronously inside emit() in registration order; coroutine listeners are
    scheduled on the running loop. Listener exceptions are routed to the
    'error' event (printed if unhandled) instead of crashing the loop.
    """

    def __init__(self):
        self._events = {}  # event -> list[_Listener]

    # registration
    def on(self, event, listener=None):
        if listener is None:  # decorator form: @emitter.on('event')
            def decorator(fn):
                self._add(event, fn, once=False)
                return fn
            return decorator
        self._add(event, listener, once=False)
        return self

    addListener = on

    def once(self, event, listener=None):
        if listener is None:
            def decorator(fn):
                self._add(event, fn, once=True)
                return fn
            return decorator
        self._add(event, listener, once=True)
        return self

    def prependListener(self, event, listener):
        self._add(event, listener, once=False, prepend=True)
        return self

    def prependOnceListener(self, event, listener):
        self._add(event, listener, once=True, prepend=True)
        return self

    def _add(self, event, listener, once, prepend=False):
        entry = _Listener(listener, once)
        lst = self._events.setdefault(event, [])
        if prepend:
            lst.insert(0, entry)
        else:
            lst.append(entry)
        return entry

    # removal
    def removeListener(self, event, listener):
        lst = self._events.get(event)
        if not lst:
            return self
        for entry in lst:
            if entry.fn is listener:
                lst.remove(entry)
                break
        if not lst:
            self._events.pop(event, None)
        return self

    off = removeListener

    def removeAllListeners(self, event=None):
        if event is None:
            self._events.clear()
        else:
            self._events.pop(event, None)
        return self

    # introspection
    def listeners(self, event):
        return [entry.fn for entry in self._events.get(event, [])]

    def listenerCount(self, event):
        return len(self._events.get(event, []))

    def eventNames(self):
        return list(self._events.keys())

    # emit
    def emit(self, event, *args):
        entries = self._events.get(event)
        if not entries:
            if event == 'error':
                # Node semantics: unhandled 'error' event throws
                err = args[0] if args else Exception('Unhandled "error" event')
                if isinstance(err, BaseException):
                    raise err
                raise Exception(str(err))
            return False
        for entry in list(entries):
            if entry.once:
                try:
                    entries.remove(entry)
                except ValueError:
                    continue  # already removed by a previous listener
            self._call_listener(event, entry.fn, args)
        if event in self._events and not self._events[event]:
            self._events.pop(event, None)
        return True

    def _call_listener(self, event, fn, args):
        try:
            result = fn(*args)
        except Exception as err:  # noqa: BLE001 - route to 'error' like node
            self._listener_error(event, err)
            return
        if inspect.isawaitable(result):
            try:
                task = asyncio.ensure_future(result)
            except RuntimeError:
                # No running loop: run to completion synchronously as a fallback
                asyncio.new_event_loop().run_until_complete(result)
                return
            task.add_done_callback(
                lambda t: self._listener_error(event, t.exception())
                if not t.cancelled() and t.exception() is not None else None)

    def _listener_error(self, event, err):
        if event != 'error' and self.listenerCount('error') > 0:
            self.emit('error', err)
        else:
            logger.error(
                'Unhandled exception in %r listener',
                event,
                exc_info=(type(err), err, err.__traceback__),
            )

    # awaitable helper
    async def wait_for(self, event, timeout=None, check=None):
        """Await the next emission of `event`; returns the list of emitted args.

        `timeout` is in seconds (None = wait forever). `check(*args)` filters.
        """
        loop = asyncio.get_running_loop()
        fut = loop.create_future()

        def on_event(*args):
            if check is not None and not check(*args):
                return
            if not fut.done():
                fut.set_result(list(args))

        self.on(event, on_event)
        try:
            if timeout is not None:
                return await asyncio.wait_for(fut, timeout)
            return await fut
        finally:
            self.removeListener(event, on_event)


class _Listener:
    __slots__ = ('fn', 'once')

    def __init__(self, fn, once):
        self.fn = fn
        self.once = once


# JS-style timers (milliseconds), for direct ports of setTimeout/setInterval code

class _Interval:
    __slots__ = ('handle', 'cancelled')

    def __init__(self):
        self.handle = None
        self.cancelled = False


def setTimeout(fn, ms=0, *args):
    """Schedule fn (sync or coroutine function) after ms milliseconds."""
    loop = asyncio.get_event_loop()

    def runner():
        result = fn(*args)
        if inspect.isawaitable(result):
            asyncio.ensure_future(result)

    return loop.call_later(ms / 1000, runner)


def clearTimeout(handle):
    if handle is not None:
        handle.cancel()


def setInterval(fn, ms, *args):
    loop = asyncio.get_event_loop()
    interval = _Interval()

    def runner():
        if interval.cancelled:
            return
        interval.handle = loop.call_later(ms / 1000, runner)
        result = fn(*args)
        if inspect.isawaitable(result):
            asyncio.ensure_future(result)

    interval.handle = loop.call_later(ms / 1000, runner)
    return interval


def clearInterval(interval):
    if interval is not None:
        interval.cancelled = True
        if interval.handle is not None:
            interval.handle.cancel()
