# Ported from minecraft-protocol's ping.js.
import asyncio
import json

from pyflayer import registry as _registry
from pyflayer.events import clearTimeout, setTimeout
from pyflayer.protocol import states
from pyflayer.protocol.client import Client, _tcp_dns, defaultVersion


async def ping(options):
    """Async port of ping.js's `ping(options)`. Returns the parsed server_info dict
    (with `.latency` added if the server responds to the ping round-trip)."""
    options = dict(options or {})
    options['host'] = options.get('host') or 'localhost'
    options['port'] = options.get('port') or 25565
    optVersion = options.get('version') or defaultVersion
    mcData = _registry.load_registry(optVersion)
    version = mcData.version
    options['majorVersion'] = version.majorVersion
    options['protocolVersion'] = version.version
    options['closeTimeout'] = options.get('closeTimeout') or 120 * 1000
    options['noPongTimeout'] = options.get('noPongTimeout') or 5 * 1000

    client = Client(False, version.minecraftVersion)
    future = asyncio.get_event_loop().create_future()
    close_timer = [None]

    def resolve(value):
        if not future.done():
            future.set_result(value)

    def reject(err):
        if not future.done():
            future.set_exception(err)

    def on_error(err, *_):
        if close_timer[0] is not None:
            clearTimeout(close_timer[0])
        client.end()
        reject(err)
    client.on('error', on_error)

    def on_server_info(packet, *_):
        data = json.loads(packet['response'])
        start = asyncio.get_event_loop().time()

        def on_no_pong():
            if close_timer[0] is not None:
                clearTimeout(close_timer[0])
            client.end()
            resolve(data)
        max_time = setTimeout(on_no_pong, options['noPongTimeout'])

        def on_ping(pong_packet, *_):
            data['latency'] = (asyncio.get_event_loop().time() - start) * 1000
            clearTimeout(max_time)
            if close_timer[0] is not None:
                clearTimeout(close_timer[0])
            client.end()
            resolve(data)
        client.once('ping', on_ping)
        client.write('ping', {'time': [0, 0]})
    client.once('server_info', on_server_info)

    def on_state(newState, *_):
        if newState == states.STATUS:
            client.write('ping_start', {})
    client.on('state', on_state)

    def on_connect(*_):
        client.write('set_protocol', {
            'protocolVersion': options['protocolVersion'],
            'serverHost': options['host'],
            'serverPort': options['port'],
            'nextState': 1,
        })
        client.state = states.STATUS
    client.on('connect', on_connect)

    def on_timeout():
        client.end()
        reject(Exception('ETIMEDOUT'))
    close_timer[0] = setTimeout(on_timeout, options['closeTimeout'])

    _tcp_dns(client, options)
    options['connect'](client)

    return await future


async def cbPing(options, cb=None):
    """Callback-style wrapper matching JS `cbPing`; also usable directly as a coroutine."""
    try:
        result = await ping(options)
        if cb:
            cb(None, result)
        return result
    except Exception as err:
        if cb:
            cb(err, None)
            return None
        raise
