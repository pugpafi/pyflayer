# pyflayer documentation

pyflayer is a Python port of [mineflayer](https://github.com/PrismarineJS/mineflayer)
(Minecraft: Java Edition bot library) plus a Python client for
Minecraft: Bedrock Edition. If you already know mineflayer, the Java-Edition API below is
almost line-for-line identical — same method names, same event names, same option keys.

- [Installation](#installation)
- [Quick start (Java Edition)](#quick-start-java-edition)
- [`createBot(options)`](#createbotoptions)
- [Events](#events)
- [The bot object](#the-bot-object)
  - [Movement & physics](#movement--physics)
  - [Chat](#chat)
  - [Blocks & digging](#blocks--digging)
  - [Placing blocks / interacting](#placing-blocks--interacting)
  - [Inventory](#inventory)
  - [Entities](#entities)
  - [World](#world)
- [Plugins](#plugins)
- [Bedrock Edition](#bedrock-edition)
- [Protocol internals (advanced)](#protocol-internals-advanced)
- [Differences from mineflayer / known gaps](#differences-from-mineflayer--known-gaps)

## Installation

pyflayer requires **Python 3.14+** and runs on a single `asyncio` event loop. From the
`pyflayer/` project directory:

```bash
pip install -e .
```

Third-party dependencies are deliberately minimal: `minecraft-data` (bundled game data),
`cryptography` (encryption/signing), `requests` (Microsoft auth HTTP calls). Everything
else is either the Python standard library or ported directly from the JS source.

## Quick start (Java Edition)

```python
import asyncio
import pyflayer

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost',
        'port': 25565,
        'username': 'pyflayer_bot',   # offline-mode username, or a Microsoft account
        'version': '1.18.2',          # or omit to auto-detect from the server ping
    })

    @bot.on('spawn')
    def on_spawn(*_):
        bot.chat('hello world!')

    @bot.on('chat')
    def on_chat(username, message, *_):
        if username == bot.username:
            return
        if message == 'quit':
            bot.quit()

    await bot.wait_for('end')  # keep the event loop alive until disconnect

asyncio.run(main())
```

Every pyflayer script needs a running asyncio event loop — either `asyncio.run(main())`
as above, or invoked from inside an already-running loop (e.g. a larger asyncio
application). `createBot` itself is synchronous; it schedules the connection and returns
immediately, the same way mineflayer's `createBot` returns before the socket is open.

## `createBot(options)`

Mirrors mineflayer's `createBot` exactly. Common options:

| Option | Type | Default | Notes |
|---|---|---|---|
| `host` | str | `'localhost'` | server address |
| `port` | int | `25565` | server port |
| `username` | str | `'Player'` | offline-mode name, or Microsoft account email/identifier |
| `password` | str | — | only for legacy auth; omit for Microsoft/offline |
| `auth` | `'microsoft'` \| `'offline'` \| callable | `'offline'` | authentication method |
| `version` | str \| `False` | `False` (auto-detect) | e.g. `'1.20.4'` |
| `plugins` | dict | `{}` | `{'pluginName': False}` disables a built-in plugin; `{'name': injectFn}` adds a custom one |
| `hideErrors` | bool | `False` | suppress error printing |
| `loadInternalPlugins` | bool | `True` | set `False` to opt out of all built-ins unless explicitly enabled |
| `respawn` | bool | `True` | auto-respawn on death |
| `client` | `Client` | — | pass a pre-constructed low-level client instead of letting `createBot` make one |

Any option not consumed by `createBot` itself is forwarded to
`pyflayer.protocol.createClient` (host/port/auth/version and friends) and then to
individual plugins that read from `options`.

## Events

`bot` is an `EventEmitter` (`pyflayer.events.EventEmitter`), API-compatible with Node's:

```python
bot.on('chat', handler)              # or use as a decorator: @bot.on('chat')
bot.once('spawn', handler)
bot.off('chat', handler)
bot.removeAllListeners('chat')
await bot.wait_for('spawn', timeout=30)   # asyncio-friendly one-shot await
```

Handlers may be plain functions or `async def` coroutine functions — both work directly;
async handlers are scheduled on the running loop automatically.

Selected events (all names match mineflayer exactly):

- `'spawn'` — bot has spawned in the world and `bot.entity`/`bot.world` are ready
- `'chat'` / `'whisper'` / `'message'` / `'messagestr'` — chat message events
- `'physicsTick'` — fires every physics tick (~50ms); drive movement logic here
- `'move'` — `bot.entity.position` changed
- `'health'` — `bot.health` / `bot.food` changed
- `'death'` / `'respawn'`
- `'playerCollect'`, `'entitySpawn'`, `'entityGone'`, `'entityMoved'`
- `'blockUpdate'`, `'blockUpdate:(x, y, z)'`
- `'windowOpen'`, `'windowClose'`
- `'kicked'`, `'end'`, `'error'`

## The bot object

### Movement & physics

```python
from pyflayer.vec3 import Vec3

bot.setControlState('forward', True)
bot.setControlState('jump', True)
...
bot.clearControlStates()

await bot.lookAt(Vec3(x, y, z))
await bot.look(yaw, pitch, force=False)
```

Physics runs every tick automatically once `bot.physicsEnabled` is true (the default);
`bot.entity.position`/`.velocity` update on each `'physicsTick'`.

### Chat

```python
bot.chat('hello')
bot.whisper('SomePlayer', 'psst')
bot.chatAddPattern(r'^<(\w+)> (.+)$', 'chat')   # custom regex -> emits matching events
msg = await bot.awaitMessage('yes', 'no')
```

### Blocks & digging

```python
block = bot.blockAt(Vec3(x, y, z))
await bot.dig(block)
bot.stopDigging()
canDig = bot.canDigBlock(block)
```

### Placing blocks / interacting

```python
await bot.placeBlock(referenceBlock, faceVector)
await bot.activateBlock(block)
await bot.useOn(entity)
await bot.attack(entity)
```

### Inventory

```python
bot.inventory.items()          # list of Item
await bot.equip(item, 'hand')
await bot.toss(itemType, metadata, count)
await bot.craft(recipe, count, craftingTable)
window = await bot.openContainer(chestBlock)
```

### Entities

```python
bot.entities                   # dict[int, Entity] keyed by entity id
bot.nearestEntity(lambda e: e.type == 'player')
player = bot.players.get('SomePlayer')
```

### World

```python
bot.world.getColumns()
block = bot.blockAt(pos)
result = bot.world.raycast(origin, direction, maxDistance)
```

## Plugins

Every built-in plugin lives in `pyflayer/plugins/` and exposes `inject(bot, options)`,
matching mineflayer's plugin shape exactly. To add your own:

```python
def my_plugin(bot, options):
    bot.myFeature = lambda: bot.chat('triggered!')

bot = pyflayer.createBot({..., 'plugins': {'myPlugin': my_plugin}})
```

To disable a built-in plugin: `'plugins': {'digging': False}`.

## Bedrock Edition

pyflayer additionally ships a **native Python Bedrock Edition client**
(`pyflayer.protocol.bedrock`) — this is new functionality, not a mineflayer port (mineflayer
itself only speaks Java Edition). It currently covers connecting, logging in, and
packet-level chat/events; it does **not** implement world/chunk decoding, entities, or
inventory (see [Differences](#differences-from-mineflayer--known-gaps)).

```python
import asyncio
from pyflayer.protocol.bedrock import createClient

async def main():
    client = createClient({
        'host': 'localhost',
        'port': 19132,
        'username': 'pyflayer_bot',
        'version': 'bedrock',  # always the latest version this pyflayer release supports
        'offline': True,       # or False + a Microsoft account, see below
    })

    @client.on('spawn')
    def on_spawn(*_):
        client.write('text', {
            'needs_translation': False, 'category': 'authored', 'type': 'chat',
            'source_name': client.username, 'message': 'hello from pyflayer!',
            'xuid': '', 'platform_chat_id': '', 'has_filtered_message': True,
            'filtered_message': '',
        })

    @client.on('text')
    def on_text(params):
        print(params.get('source_name'), params.get('message'))

    await client.wait_for('close')

asyncio.run(main())
```

- **`version`**: pass an exact version string (e.g. `'1.21.2'`) to pin one, or `'bedrock'`
  (or omit `version` entirely) to always use the latest version pyflayer currently
  vendors — see `CONVENTIONS.md`'s "Upgrading to a new Bedrock version" section for how
  that gets bumped as Mojang ships new Bedrock releases.
- **`offline=True`** (the default) connects against any server running with Xbox Live authentication
  disabled (the common case for locally hosted / bot-testing servers) — no account needed.
- **`offline=False`** signs in with a real Microsoft account: on first
  connect, pyflayer prints a `https://microsoft.com/link` URL and a short code (or calls
  `options['onMsaCode'](deviceCodeInfo)` if you supply one) — open it, enter the code, and
  the connection continues automatically once you've signed in. Tokens are cached under
  `.pyflayer/auth-cache` (relative to wherever the script is run from, or
  `options['profilesFolder']`) so you only do this once per
  machine. This is a *different* Microsoft sign-in flow from Java Edition's (Bedrock uses
  Xbox Live device/title tokens, not the Java MSAL flow), but reuses the same account and
  the same style of device-code prompt.

See `CONVENTIONS.md`'s "Bedrock Edition" section for the full internal breakdown (RakNet
transport, framing, encryption, protocol serialization, auth).

## Protocol internals (advanced)

Most scripts never need this layer, but it's available directly:

```python
from pyflayer.protocol import createClient
client = createClient({'host': ..., 'port': ..., 'username': ..., 'version': '1.20.4'})
client.on('packet', lambda pkt, meta, *_: print(meta['name'], pkt))
client.write('chat_message', {'message': 'raw packet write'})
```

`pyflayer.protocol.protodef.ProtoDef` is a general-purpose interpreter for
`minecraft-data`'s `protocol.json` schemas (the same engine backs both the Java client and
the Bedrock client) — useful if you need to read/write packets pyflayer's plugins don't
already wrap.

## Differences from mineflayer / known gaps

- **Java Edition version data coverage** — version/protocol data comes from the
  `minecraft-data` PyPI package, which currently ships data up to **1.19.2**; pyflayer
  additionally vendors data for **1.21.11**. Versions in between (1.20.x, most 1.21.x)
  raise `ValueError: Do not have data for ...` until the PyPI package catches up or you
  vendor the data yourself (see `pyflayer/_vendor/mcdata_pc/`). The code paths for those
  versions are fully ported and activate automatically once the data is available.
- **Bedrock is new, not ported** — mineflayer has no Bedrock support at all; pyflayer's
  Bedrock client is original work scoped to connect → login → chat/basic events.
  World/chunk data, entities, and inventory over Bedrock are not implemented.
- **Bedrock Realms/session discovery is not implemented** — Microsoft-account sign-in
  (`offline=False`) works for direct host:port connections, but the PlayFab/session
  advertising subsystem used for Realms-style discovery is not ported.
- Most of the ~40 built-in Java-Edition plugins are ported and compile-checked, but not
  all have been exercised against a live server for every version branch — if you hit a
  gap, check the relevant `pyflayer/plugins/*.py` file's header comment for the JS source
  it was ported from and compare behavior against `mineflayer/lib/plugins/*.js`.
- JS quirks (including some odd ones, like options that are effectively ignored in
  upstream mineflayer) are preserved intentionally rather than "fixed" — if a behavior
  looks strange, it's very likely matching upstream on purpose.
