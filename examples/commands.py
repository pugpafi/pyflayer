# Auto-respond & simple chat commands: !pos, !health, !quit.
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
