# Chat echo bot -- repeats back everything anyone says.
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
