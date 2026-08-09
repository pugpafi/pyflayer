# pyflayer — Porting Conventions

pyflayer follows mineflayer v4.37.1 and the PrismarineJS libraries it depends on. These
guidelines keep behavior consistent across the port.

## Ground rules

- **Python 3.14+, asyncio.** One event loop. No threads unless unavoidable (blocking DNS ok).
- **Faithful port, not a redesign.** Preserve the original structure, logic, comments that
  carry information, version branches (`bot.supportFeature(...)`), and quirks. Do not
  "improve" algorithms. Full Minecraft 1.8 → 1.21.11 version range is in scope: port every
  version branch in the JS source.
- **camelCase public API.** Everything that exists in the JS API keeps its exact JS name:
  classes, methods, attributes, function names, event names, option keys, packet field names.
  `bot.blockAt`, `bot.placeBlock`, `windowOpen`, `entityMoved`, `Item.toNotch`. Module *file*
  names are snake_case. New internal helpers that have no JS counterpart may be snake_case.
- **Source note.** When a file is based on an upstream module, use a short comment such
  as `# Ported from mineflayer/lib/plugins/foo.js` or `# Ported from prismarine-nbt@2`.
- **Third-party dependencies:** `minecraft-data` (game data JSON, same data as node),
  `cryptography` (AES/RSA for protocol encryption), `requests` (HTTP for Microsoft auth).
  Discuss new runtime dependencies in the pull request.
- **Verify** changed files with `py -3.14 -m py_compile <file>`. Imports of sibling
  pyflayer modules should use the module map below (absolute imports,
  `from pyflayer.vec3 import Vec3`).

## Directory / module map (JS → Python)

| JS | Python module |
|---|---|
| mineflayer `index.js` + `lib/loader.js` | `pyflayer/__init__.py` + `pyflayer/loader.py` |
| `lib/plugin_loader.js` | `pyflayer/plugin_loader.py` |
| `lib/plugins/foo.js` | `pyflayer/plugins/foo.py` |
| `lib/math.js`, `lib/conversions.js`, ... | `pyflayer/math.py`, `pyflayer/conversions.py`, `pyflayer/version.py`, `pyflayer/location.py`, `pyflayer/painting.py`, `pyflayer/particle.py`, `pyflayer/scoreboard.py`, `pyflayer/team.py`, `pyflayer/bossbar.py` |
| npm `vec3` | `pyflayer/vec3.py` (`Vec3`, `v()`) |
| node `events` | `pyflayer/events.py` (`EventEmitter`) |
| `lib/promise_utils.js` | `pyflayer/promise_utils.py` |
| npm `minecraft-data` + `prismarine-registry` | `pyflayer/registry.py` (`load_registry(version)`) |
| npm `prismarine-chat` | `pyflayer/prismarine/chat.py` |
| npm `prismarine-item` | `pyflayer/prismarine/item.py` |
| npm `prismarine-block` | `pyflayer/prismarine/block.py` |
| npm `prismarine-biome` | `pyflayer/prismarine/biome.py` |
| npm `prismarine-entity` | `pyflayer/prismarine/entity.py` |
| npm `prismarine-windows` | `pyflayer/prismarine/windows.py` |
| npm `prismarine-recipe` | `pyflayer/prismarine/recipe.py` |
| npm `prismarine-nbt` | `pyflayer/prismarine/nbt.py` |
| npm `mojangson` | `pyflayer/prismarine/mojangson.py` |
| npm `prismarine-chunk` | `pyflayer/prismarine/chunk.py` |
| npm `prismarine-world` | `pyflayer/prismarine/world.py` |
| npm `prismarine-physics` | `pyflayer/prismarine/physics.py` |
| npm `protodef` | `pyflayer/protocol/protodef.py` |
| npm `minecraft-protocol` | `pyflayer/protocol/` (`client.py`, `framing.py`, `crypto.py`, `auth.py`, `ping.py`, `__init__.py` exposing `createClient`) |
| npm `uuid-1345` | stdlib `uuid` + helpers in `pyflayer/util/uuid_util.py` |

## The loader pattern

JS: `const ChatMessage = require('prismarine-chat')(registry)`.
Python: every such module exposes a module-level **`loader(registry)`** returning the
class (or namespace) bound to that registry version:

```python
from pyflayer.prismarine import chat
ChatMessage = chat.loader(bot.registry)
```

`loader` results should be cached per-registry (use a `WeakKeyDictionary` or an attribute
on the registry) so repeated calls are cheap and `is`-comparable.

## EventEmitter (pyflayer.events)

Node-compatible API: `on(event, fn)` (also usable as decorator: `@bot.on('chat')`),
`addListener`, `once(event, fn)`, `off`/`removeListener`, `removeAllListeners([event])`,
`listeners(event)`, `listenerCount(event)`, `emit(event, *args) -> bool`.
Listeners may be plain functions **or** coroutine functions. `emit` invokes sync listeners
synchronously in registration order; coroutine listeners are scheduled with
`asyncio.ensure_future`; exceptions inside listeners are routed to `emitter.emit('error', exc)`
(printed if no error listener — do NOT crash the loop). `emit('error', err)` with no
listeners raises `err` (Node semantics). Also provides awaitable
`emitter.wait_for(event, timeout=None, check=None)`.

## Timers (pyflayer.events)

`setTimeout(fn, ms, *args) -> handle`, `clearTimeout(handle)`, `setInterval(fn, ms, *args)`,
`clearInterval(handle)` built on `loop.call_later`; `fn` may be sync or coroutine function.
Use these for direct ports of JS timer code.

## promise_utils (pyflayer.promise_utils)

Direct port of `lib/promise_utils.js`:
`await sleep(ms)` (milliseconds!), `createTask()` → object with `.done`, `.promise`
(asyncio Future), `.finish(result)`, `.cancel(err)`; `createDoneTask()`;
`await onceWithCleanup(emitter, event, timeout=0, checkCondition=None)` → list of emitted
args; `await once(emitter, event, timeout=20000)`; `await withTimeout(awaitable, ms)`.
All timeouts are in **milliseconds** to match the JS source.

## JS → Python idiom table

| JS | Python |
|---|---|
| `packet.field` (network packet) | `packet['field']` (packets are plain dicts); `packet.get('field')` when the JS relies on `undefined` |
| `x ?? y` | `y if x is None else x` |
| `a?.b?.c` | chained `.get()` / explicit None checks |
| `const {a, b} = obj` | explicit assignments |
| `Object.assign(this, props)` | `for k, v in props.items(): setattr(self, k, v)` |
| `Object.keys/values/entries` | `dict.keys()/values()/items()` |
| `array.map/filter/some/find` | comprehensions / `any()` / `next((x for x ...), None)` |
| `Math.floor(x / y)` | `x // y` **only when both non-negative or JS used floor intentionally**; `math.floor` otherwise. `/` in JS is float division |
| `parseInt(x)` | `int(x)` (careful with strings with suffixes) |
| `JSON.parse/stringify` | `json.loads/dumps` |
| `Buffer` | `bytes` / `bytearray`; reading uses `struct` |
| `BigInt` | `int` |
| `setTimeout(fn, 0)` | `setTimeout(fn, 0)` from pyflayer.events (defers to next loop tick) |
| `new Error('msg')` | `Exception('msg')` or specific subclass |
| `assert.ok(cond, msg)` | `assert cond, msg` |
| `emitter.once('x', fn)` | same API on our EventEmitter |
| `await once(bot, 'x')` (node events) | `await promise_utils.once(bot, 'x')` |
| truthiness `if (value)` | mind the differences: JS `0`, `''`, `NaN`, `null`, `undefined` falsy — usually `if value:` is right, but check `0`-is-valid cases (slot ids, entity id 0!) and use `is not None` |
| `string.charCodeAt` etc. | `ord` etc. |
| `process.nextTick(fn)` | `setTimeout(fn, 0)` |

**Version comparisons:** JS `registry.version['>=']('1.13')` → Python
`registry.version >= '1.13'` (the registry's version object implements rich comparisons
against version strings). `bot.supportFeature('name')` works exactly like JS.

## Registry contract (pyflayer.registry)

`load_registry(version: str)` returns a `Registry` with (all populated from the
`minecraft-data` PyPI package's bundled JSON — same data as node):
`version` (has `.minecraftVersion`, `.majorVersion`, `.version` (protocol number), `.type`,
rich comparisons vs version strings), `supportFeature(name)`, and collections mirroring
node minecraft-data: `blocks` (by id), `blocksByName`, `blocksByStateId`, `blocksArray`,
`items` (by id), `itemsByName`, `itemsArray`, `foods`, `foodsByName`, `entities`,
`entitiesByName`, `entitiesArray`, `mobs`, `objects`, `biomes`, `biomesByName`,
`biomesArray`, `effects`, `effectsByName`, `enchantments`, `enchantmentsByName`,
`enchantmentsArray`, `recipes`, `instruments`, `materials`, `particles`,
`particlesByName`, `windows`, `windowsByName`, `attributes`, `attributesByName`,
`attributesArray`, `language`, `defaultSkin`? — plus `protocol` (protocol.json schema for
protodef), `protocolComments`, `loginPacket`, `sounds`, `soundsByName`, `blockCollisionShapes`,
`tints`, `blockLoot`, `entityLoot`, `mapIcons`, `blockMappings` (bedrock: skip).
Missing datasets for a version → attribute is `None` or empty dict, never AttributeError.

## Packet / protocol conventions

- Packets cross the wire as dicts with the exact field names from minecraft-data
  `protocol.json` (same names the JS code uses).
- `bot._client` is a `pyflayer.protocol.client.Client` (an EventEmitter). API surface used
  by mineflayer: `.write(name, params)`, `.writeChannel(channel, params)`, `.registerChannel(name, typeDef, custom=False)`,
  `.on(packetName, fn)`, `.on('packet', fn)`, `.end(reason)`, `.state`, `.username`,
  `.uuid`, `.session`, `.version`, `.socket`, `.ended`, `.player`, `.wait_connect`,
  `.chat` helpers used by chat plugin (`.signMessage`, `.verifyMessage` — fully ported,
  see `pyflayer/protocol/chat.py`, covering the 1.19 / 1.19.1-1.19.2 (chained-hash) /
  1.19.3+ (chat sessions) signing schemes).
- NBT values inside packets use the prismarine-nbt shape: `{'type': 'compound', 'name': '', 'value': {...}}`
  with `pyflayer.prismarine.nbt.simplify(node)` available.

## Bedrock Edition (pyflayer.protocol.bedrock)

Native Python client for Minecraft Bedrock Edition (latest vendored: 1.26.30), independent
of the `mineflayer`/`bot` API above (mineflayer itself is Java-Edition-only, so this has no
1:1 JS source to port faithfully — it's a from-scratch client built to bedrock-protocol@3's
wire behavior, using its source as a reference where one exists). `createClient(options)`
(`host`, `port`, `username`, `offline`, `version`) returns a
`pyflayer.protocol.bedrock.client.Client` (an EventEmitter): `.write(name, params)`,
events `'join'` (post-handshake), `'spawn'` (post `set_local_player_as_initialized`),
packet-name events, `.disconnect(reason)`.
- `raknet.py`: hand-implemented RakNet client (offline ping/handshake, reliable-ordered
  datagrams, split-packet reassembly, timeout- and NAK-triggered resend). Not a full
  RakNet stack (no congestion control) — see its module docstring.
- `framer.py` / `encryption.py`: batch framing + optional raw-deflate compression;
  AES-256-CFB8 (<1.16.220) / AES-256-GCM-as-keystream (>=1.16.220) packet cipher.
- `serializer.py` / `datatypes.py`: reuses the same generic `pyflayer.protocol.protodef`
  interpreter as the Java side, registering bedrock's native types (`uuid`, `nbt`/`lnbt`,
  `encapsulated`, `nbtLoop`, `byterot`, ...) — ported from bedrock-protocol's
  *compiled-only* `datatypes/compiler-minecraft.js`, since real bedrock-protocol never
  runs protodef in interpreter mode.
- `login.py` / `keyexchange.py`: login handshake and packet encryption bring-up for both
  `offline=True` (works against any server with Xbox Live auth disabled) and
  `offline=False` (Microsoft account sign-in, see below).
- `auth.py`: **online (Xbox Live) authentication**, ported from prismarine-auth@3's `live`
  flow (`MicrosoftAuthFlow` with `authTitle=Titles.MinecraftNintendoSwitch`) — this is a
  *different* OAuth flow from the Java-Edition one in `pyflayer/protocol/auth.py` (MSAL
  device code against `login.microsoftonline.com/consumers`): Bedrock instead uses
  `login.live.com`'s device-code endpoints with the Nintendo Switch title's client ID, then
  chains through Xbox Live device/title/user tokens (each request signed with an ephemeral
  P-256 "proof of possession" key, matching XboxTokenManager.js's `sign()`) to an XSTS token
  for the `https://multiplayer.minecraft.net/` relying party, and finally exchanges that at
  `multiplayer.minecraft.net/authentication` for the login-chain JWTs bedrock's `login`
  packet needs. The Xbox Live PlayFab/services "multiplayer session token" subsystem
  (`MinecraftBedrockServicesManager.js`/`PlayfabTokenManager.js`, used for Realms/session
  advertising) is **not ported** — `client.multiplayerToken` is always `''`, exactly
  matching prismarine-auth's own `this.multiplayerToken || ''` fallback when it's unset, so
  this only affects Realms-style session discovery, not logging into a known host:port.
- `version='bedrock'` (or omitting `version`) always resolves to the latest vendored
  release (`client.CURRENT_VERSION`) — see "Upgrading to a new Bedrock version" below for
  how that constant gets bumped.
- Vendored data lives in `_vendor/bedrock_data/` (protocol.json/version.json/steve.json for
  1.26.30, plus a `dataPaths_overlay.json` merged into `registry.py`'s dataPaths so
  `load_registry('bedrock_1.26.30')` works without a newer `minecraft-data` PyPI release).
- World/chunk decoding, entities, and inventory are **not implemented** — this covers
  connect → login → chat/event level only.

### Upgrading to a new Bedrock version

Bedrock ships new protocol revisions often; `pyflayer.protocol.bedrock` pins one "latest"
version (`client.CURRENT_VERSION`) rather than tracking every historical release like the
Java side does. When a new Bedrock version comes out:

1. Confirm minecraft-data has it: check
   `https://raw.githubusercontent.com/PrismarineJS/minecraft-data/master/data/dataPaths.json`
   for a `bedrock.<new version>` entry, and note its `protocol`/`version`/`steve` folder
   values (they don't always point at the same version — e.g. 1.26.30's `steve` data still
   comes from 1.21.70's folder because the skin data hasn't changed).
2. Fetch and vendor the referenced files (mirroring what's already in
   `pyflayer/_vendor/bedrock_data/bedrock/<folder>/`):
   ```
   https://raw.githubusercontent.com/PrismarineJS/minecraft-data/master/data/bedrock/<folder>/protocol.json
   https://raw.githubusercontent.com/PrismarineJS/minecraft-data/master/data/bedrock/<folder>/version.json
   ```
   (only fetch `steve.json` again if the `steve` folder actually changed).
3. Update `pyflayer/_vendor/bedrock_data/dataPaths_overlay.json` with the new version's
   entry (add it — don't remove the old one, so pinning an older version by explicit
   version string still works).
4. Bump `CURRENT_VERSION` in `pyflayer/protocol/bedrock/client.py` to the new version string.
5. The common `versions.json`/`protocolVersions.json`/`features.json` snapshots under
   `_vendor/mcdata_common/bedrock/` are refreshed from the same GitHub paths (drop the
   `/1.26.30` version-specific folder from the URL, e.g. `.../bedrock/common/versions.json`)
   — do this any time those look stale, independent of a `CURRENT_VERSION` bump.
6. Re-run `py -3.14 -m compileall pyflayer` and a login round-trip (see
   `pyflayer/protocol/bedrock`'s test coverage / the stub-server pattern used during initial
   development) — new versions occasionally add required fields to existing packets
   (`packet_start_game` gained several between 1.19.x and 1.26.x, for example), which only
   surfaces as a `KeyError`/`SizeOf error` at serialization time, not at import time.

## Plugins

Each plugin module exposes `def inject(bot, options): ...` at module level (name it
`inject`, matching JS). Async bot methods become `async def` closures assigned onto the
bot: `bot.consume = consume`. Events, method names, semantics identical to JS.
The plugin list lives in `pyflayer/loader.py`. A plugin's `inject` function must be
importable as `from pyflayer.plugins.foo import inject`.

`bot` is an EventEmitter instance; plugins attach attributes freely (`bot.entity`,
`bot.inventory = ...`). Options is a plain dict — use `options.get('key', default)`.
