# pyflayer

Create Minecraft bots in Python. pyflayer ports
[mineflayer](https://github.com/PrismarineJS/mineflayer) for Java Edition and includes a
Bedrock Edition client. It runs on `asyncio` and does not require Node.js.

If you already know mineflayer, you already know pyflayer: same method names, same event
names, same option keys (`bot.blockAt`, `bot.placeBlock`, `windowOpen`, `entityMoved`, ...).

## Features

- **Java Edition bot API** ported from mineflayer v4.37.1: entities, blocks, digging,
  block placing, inventory & containers (chests, furnaces, anvils, enchantment tables,
  villagers), crafting, chat (including 1.19+ signed chat), health/food, experience,
  scoreboards, teams, boss bars, titles, sounds, particles, weather, beds, books,
  fishing, creative mode, and more — 50+ built-in plugins.
- **Physics engine** (port of prismarine-physics): walk, sprint, jump, and look with
  `bot.setControlState(...)`, driven by a real per-tick simulation.
- **World representation** (port of prismarine-chunk/world): query any loaded block with
  `bot.blockAt(pos)`, raycasting included.
- **Full protocol stack in Python** (port of node-minecraft-protocol + protodef):
  encryption, compression, Microsoft account authentication, server ping / version
  auto-detection.
- **Bedrock Edition client** (original work, not in mineflayer): RakNet transport,
  login & encryption, Xbox Live (Microsoft account) or offline auth, packet-level API —
  connect, chat, and react to events on Bedrock servers.
- **Minimal dependencies**: `minecraft-data`, `cryptography`, `requests`. Everything else
  is the standard library.

## Installation

Requires **Python 3.14+**.

```bash
pip install -e .
```

(From a clone of this repository; a PyPI release is planned.)

## Quick start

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
        if message == 'ping':
            bot.chat('pong')

    await bot.wait_for('end')   # keep running until disconnect

asyncio.run(main())
```

Bedrock Edition:

```python
import asyncio
from pyflayer.protocol.bedrock import createClient

async def main():
    client = createClient({
        'host': 'localhost', 'port': 19132,
        'username': 'pyflayer_bot',
        'offline': True,   # or False to sign in with a Microsoft account
    })

    @client.on('text')
    def on_text(params):
        print(params.get('source_name'), params.get('message'))

    await client.wait_for('close')

asyncio.run(main())
```

## Documentation

- [documentation.md](documentation.md) — full API reference
- [examples.md](examples.md) — runnable example scripts (echo bot, follower, miner,
  chest management, auto-eat, packet sniffer, Bedrock)
- [CONVENTIONS.md](CONVENTIONS.md) — porting conventions and internals (how the JS → 
  Python mapping works, protocol layout, how to upgrade the vendored Bedrock version)
- [CONTRIBUTING.md](CONTRIBUTING.md) — development setup and pull request checklist

## Supported Minecraft versions

- **Java Edition**: version/protocol data is loaded from the
  [`minecraft-data`](https://pypi.org/project/minecraft-data/) PyPI package, which
  currently ships data up to **1.19.2**; pyflayer additionally vendors data for
  **1.21.11**. So out of the box: **1.8 → 1.19.2, plus 1.21.11**. Code paths for the
  in-between versions (1.20.x, 1.21.x) are fully ported and activate automatically as
  soon as the `minecraft-data` package catches up (or you vendor the data — see
  `pyflayer/_vendor/mcdata_pc/`).
- **Bedrock Edition**: the latest vendored release (currently **1.26.30**); older
  versions can be pinned if their data is vendored. Bedrock support covers
  connect → login → chat/packet events (no world/inventory decoding yet).

## Project status

Alpha. The library compiles and the core paths (registry, protocol framing, physics,
events, inventory math) are covered by the test suite, but not every plugin has been
exercised against a live server for every version branch. Bug reports with a server
version + script to reproduce are very welcome.

## Contributing

Install the development tools and run the same checks as CI:

```bash
python -m pip install -e ".[dev]"
python -m ruff check pyflayer tests examples
python -m pytest
python -m build
```

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. The porting rules
live in [CONVENTIONS.md](CONVENTIONS.md): prefer a faithful port over a redesign, retain
the camelCase public API from JavaScript, use `asyncio`, and keep dependencies minimal.

Security issues should be reported privately as described in [SECURITY.md](SECURITY.md).

## Credits & license

MIT. pyflayer is a port of [mineflayer](https://github.com/PrismarineJS/mineflayer) and
parts of the [PrismarineJS](https://github.com/PrismarineJS) ecosystem (prismarine-chunk,
prismarine-physics, prismarine-windows, protodef, and friends) — all MIT licensed.
Enormous thanks to the PrismarineJS contributors; the hard protocol-archaeology work is
theirs.
