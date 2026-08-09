# Ported from mineflayer/lib/plugins/title.js
import json


def _parseTitle(text):
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, str) else (parsed.get('text', text) if isinstance(parsed, dict) else text)
    except (ValueError, TypeError):
        return text.strip('"') if isinstance(text, str) else text


def inject(bot, options=None):
    if bot.supportFeature('titleUsesLegacyPackets'):
        def _on_title(packet, *_):
            action = packet['action']
            if action == 0:
                bot.emit('title', _parseTitle(packet['text']), 'title')
            elif action == 1:
                bot.emit('title', _parseTitle(packet['text']), 'subtitle')
            elif action == 2:
                bot.emit('title_times', packet['fadeIn'], packet['stay'], packet['fadeOut'])
            elif action == 3:
                if packet.get('fadeIn') is not None:
                    bot.emit('title_times', packet['fadeIn'], packet['stay'], packet['fadeOut'])
                else:
                    bot.emit('title_clear')
            elif action == 4:
                bot.emit('title_clear')
        bot._client.on('title', _on_title)
    elif bot.supportFeature('titleUsesNewPackets'):
        def getText(packet):
            text = packet['text']
            if isinstance(text, dict) and text.get('value') is not None:
                text = text['value']
            return _parseTitle(text)

        bot._client.on('set_title_text', lambda packet, *_: bot.emit('title', getText(packet), 'title'))
        bot._client.on('set_title_subtitle', lambda packet, *_: bot.emit('title', getText(packet), 'subtitle'))

        def _on_set_title_time(packet, *_):
            if (isinstance(packet.get('fadeIn'), (int, float)) and isinstance(packet.get('stay'), (int, float))
                    and isinstance(packet.get('fadeOut'), (int, float))):
                bot.emit('title_times', packet['fadeIn'], packet['stay'], packet['fadeOut'])
        bot._client.on('set_title_time', _on_set_title_time)

        bot._client.on('clear_titles', lambda *_: bot.emit('title_clear'))
