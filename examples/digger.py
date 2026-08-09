# Dig straight down 10 blocks (careful where you run this!).
import asyncio

import pyflayer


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
