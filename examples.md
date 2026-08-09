# pyflayer examples

Runnable example scripts. Each assumes `asyncio.run(main())` as the entry point and a
reachable Minecraft server. See [documentation.md](documentation.md) for the full API
reference.

- [Chat echo bot](#chat-echo-bot)
- [Auto-respond & simple commands](#auto-respond--simple-commands)
- [Follow a player](#follow-a-player)
- [Auto-collect nearby items](#auto-collect-nearby-items)
- [Dig straight down (careful!)](#dig-straight-down-careful)
- [Deposit items into a chest](#deposit-items-into-a-chest)
- [Auto-eat when hungry](#auto-eat-when-hungry)
- [Log every packet (protocol debugging)](#log-every-packet-protocol-debugging)
- [Bedrock Edition: connect and chat](#bedrock-edition-connect-and-chat)
- [Bedrock Edition: sign in with a Microsoft account](#bedrock-edition-sign-in-with-a-microsoft-account)
- [Bedrock Edition: always use the latest version](#bedrock-edition-always-use-the-latest-version)

## Chat echo bot

```python
import asyncio
import pyflayer

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost', 'port': 25565,
        'username': 'echo_bot', 'version': '1.18.2',
    })

    @bot.on('chat')
    def on_chat(username, message, *_):
        if username == bot.username:
            return
        bot.chat(f'{username} said: {message}')

    await bot.wait_for('end')

asyncio.run(main())
```

## Auto-respond & simple commands

```python
import asyncio
import pyflayer

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost', 'port': 25565,
        'username': 'command_bot', 'version': '1.18.2',
    })

    @bot.on('chat')
    def on_chat(username, message, *_):
        if username == bot.username:
            return
        if message == '!pos':
            p = bot.entity.position
            bot.chat(f'I am at {p.x:.1f}, {p.y:.1f}, {p.z:.1f}')
        elif message == '!health':
            bot.chat(f'Health: {bot.health}, Food: {bot.food}')
        elif message == '!quit':
            bot.chat('bye!')
            bot.quit()

    await bot.wait_for('end')

asyncio.run(main())
```

## Follow a player

Uses `physicsTick` plus the built-in control-state movement (no pathfinding plugin --
this is a straight-line "walk toward them" follow, matching what mineflayer's own
`examples/` folder ships without pathfinder installed).

```python
import asyncio
import math
import pyflayer

TARGET_NAME = 'SomePlayer'
FOLLOW_DISTANCE = 2.0

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost', 'port': 25565,
        'username': 'follow_bot', 'version': '1.18.2',
    })

    @bot.on('physicsTick')
    def on_tick(*_):
        target = bot.players.get(TARGET_NAME)
        if not target or not target.get('entity'):
            bot.clearControlStates()
            return
        targetPos = target['entity'].position
        myPos = bot.entity.position
        dx, dz = targetPos.x - myPos.x, targetPos.z - myPos.z
        distance = math.hypot(dx, dz)

        if distance < FOLLOW_DISTANCE:
            bot.clearControlStates()
            return

        yaw = math.atan2(-dx, -dz)
        asyncio.ensure_future(bot.look(yaw, 0, True))
        bot.setControlState('forward', True)
        bot.setControlState('sprint', distance > 6)

    await bot.wait_for('end')

asyncio.run(main())
```

## Auto-collect nearby items

```python
import asyncio
import pyflayer

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost', 'port': 25565,
        'username': 'collector_bot', 'version': '1.18.2',
    })

    @bot.on('playerCollect')
    def on_collect(collector, collected, *_):
        if collector.username == bot.username:
            print('Picked up an item!')

    await bot.wait_for('end')

asyncio.run(main())
```

## Dig straight down (careful!)

```python
import asyncio
import pyflayer
from pyflayer.vec3 import Vec3

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost', 'port': 25565,
        'username': 'miner_bot', 'version': '1.18.2',
    })

    @bot.on('spawn')
    async def on_spawn(*_):
        for _ in range(10):
            pos = bot.entity.position.floored().offset(0, -1, 0)
            block = bot.blockAt(pos)
            if block is None or block.name == 'air':
                break
            if not bot.canDigBlock(block):
                print(f'Cannot dig {block.name}, stopping')
                break
            await bot.dig(block)
        bot.chat('Done digging.')

    await bot.wait_for('end')

asyncio.run(main())
```

## Deposit items into a chest

```python
import asyncio
import pyflayer
from pyflayer.vec3 import Vec3

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost', 'port': 25565,
        'username': 'stocker_bot', 'version': '1.18.2',
    })

    @bot.on('spawn')
    async def on_spawn(*_):
        chestBlock = bot.blockAt(bot.entity.position.offset(1, 0, 0))
        if chestBlock is None or chestBlock.name != 'chest':
            bot.chat('No chest next to me!')
            return

        window = await bot.openContainer(chestBlock)
        for item in bot.inventory.items():
            await window.deposit(item.type, None, item.count)
        await window.close()
        bot.chat('Deposited everything.')

    await bot.wait_for('end')

asyncio.run(main())
```

## Auto-eat when hungry

```python
import asyncio
import pyflayer

async def main():
    bot = pyflayer.createBot({
        'host': 'localhost', 'port': 25565,
        'username': 'eater_bot', 'version': '1.18.2',
    })

    @bot.on('health')
    async def on_health(*_):
        if bot.food is not None and bot.food < 18:
            food_item = next(
                (i for i in bot.inventory.items() if i.name.endswith('_stew') or 'bread' in i.name),
                None)
            if food_item:
                await bot.equip(food_item, 'hand')
                await bot.consume()

    await bot.wait_for('end')

asyncio.run(main())
```

## Log every packet (protocol debugging)

Bypasses the mineflayer-style `bot` API and talks to the low-level protocol client
directly -- useful when developing a plugin or diagnosing a version-specific packet
issue.

```python
import asyncio
from pyflayer.protocol import createClient

async def main():
    client = createClient({
        'host': 'localhost', 'port': 25565,
        'username': 'sniffer', 'version': '1.18.2',
    })

    @client.on('packet')
    def on_packet(data, meta, *_):
        print(meta['name'], data)

    await client.wait_for('end')

asyncio.run(main())
```

## Bedrock Edition: connect and chat

```python
import asyncio
from pyflayer.protocol.bedrock import createClient

async def main():
    client = createClient({
        'host': 'localhost', 'port': 19132,
        'username': 'pyflayer_bedrock_bot',
        'offline': True,   # default; set False + omit for a Microsoft-account (Xbox Live) sign-in
    })

    @client.on('spawn')
    def on_spawn(*_):
        client.write('text', {
            'needs_translation': False, 'category': 'authored', 'type': 'chat',
            'source_name': client.username, 'message': 'hello from pyflayer (bedrock)!',
            'xuid': '', 'platform_chat_id': '', 'has_filtered_message': True,
            'filtered_message': '',
        })

    @client.on('text')
    def on_text(params):
        if params.get('source_name') != client.username:
            print(f"{params.get('source_name')}: {params.get('message')}")

    @client.on('error')
    def on_error(err):
        print('error:', err)

    await client.wait_for('close')

asyncio.run(main())
```

## Bedrock Edition: sign in with a Microsoft account

`offline=False` triggers a device-code sign-in the first time you connect (prints a URL +
short code to stdout by default, or calls `onMsaCode` if you supply one). Tokens are then
cached under `.pyflayer/auth-cache` (relative to wherever the script is run from), so
subsequent runs reconnect without prompting.

```python
import asyncio
from pyflayer.protocol.bedrock import createClient

def on_msa_code(device_code_info):
    # device_code_info: {'user_code', 'verification_uri', 'message', 'expires_in', ...}
    print(device_code_info['message'])

async def main():
    client = createClient({
        'host': 'realm-or-server-address', 'port': 19132,
        'username': 'someone@example.com',  # only used for the on-disk token cache filename
        'offline': False,
        'onMsaCode': on_msa_code,
        # 'profilesFolder': '/custom/cache/dir',  # optional, defaults to ./.pyflayer/auth-cache
    })

    @client.on('join')
    def on_join(*_):
        print(f'Signed in and authenticated as {client.username}')

    @client.on('error')
    def on_error(err):
        print('error:', err)

    await client.wait_for('close')

asyncio.run(main())
```

## Bedrock Edition: always use the latest version

Pass `'version': 'bedrock'` (or just omit `version`) instead of hardcoding a version
string like `'1.26.30'` -- it always resolves to the newest release pyflayer currently
vendors, so the script doesn't go stale the next time Mojang ships a Bedrock update. Check
`pyflayer.protocol.bedrock.client.CURRENT_VERSION` to see (or print) what that currently
is, and see `CONVENTIONS.md`'s "Upgrading to a new Bedrock version" section for how that
constant gets bumped as new releases come out.

```python
import asyncio
from pyflayer.protocol.bedrock import createClient
from pyflayer.protocol.bedrock.client import CURRENT_VERSION

async def main():
    print(f'pyflayer bedrock currently targets Minecraft Bedrock {CURRENT_VERSION}')

    client = createClient({
        'host': 'localhost', 'port': 19132,
        'username': 'pyflayer_bot',
        'version': 'bedrock',  # always latest -- equivalent to CURRENT_VERSION today
        'offline': True,
    })

    @client.on('join')
    def on_join(*_):
        print(f"Connected using protocol version {client.options['protocolVersion']} "
              f"(Minecraft {client.options['version']})")

    @client.on('error')
    def on_error(err):
        print('error:', err)

    await client.wait_for('close')

asyncio.run(main())
```
