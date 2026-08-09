# Bedrock Edition: connect to a server and chat.
import asyncio

from pyflayer.protocol.bedrock import createClient


async def main():
    client = createClient({
        'host': 'localhost', 'port': 19132,
        'username': 'pyflayer_bedrock_bot',
        'offline': True,   # False -> Microsoft-account (Xbox Live) sign-in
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
