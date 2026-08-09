# Log every packet using the low-level protocol client (no bot API).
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
