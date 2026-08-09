# Ported from mineflayer/lib/plugins/tablist.js
import re

_NEWLINE_IN_VALUE = re.compile(r'(": *"(?:\\"|[^"])+")')


def _escapeValueNewlines(s):
    return _NEWLINE_IN_VALUE.sub(lambda m: m.group(1).replace('\n', '\\n'), s)


def inject(bot, options=None):
    from pyflayer.prismarine import chat as chat_mod
    ChatMessage = chat_mod.loader(bot.registry)

    bot.tablist = {'header': ChatMessage(''), 'footer': ChatMessage('')}

    def _on_playerlist_header(packet, *_):
        if bot.supportFeature('chatPacketsUseNbtComponents'):  # 1.20.3+
            bot.tablist['header'] = ChatMessage.fromNotch(packet['header'])
            bot.tablist['footer'] = ChatMessage.fromNotch(packet['footer'])
        else:
            if packet.get('header'):
                bot.tablist['header'] = ChatMessage.fromNotch(_escapeValueNewlines(packet['header']))
            if packet.get('footer'):
                bot.tablist['footer'] = ChatMessage.fromNotch(_escapeValueNewlines(packet['footer']))
    bot._client.on('playerlist_header', _on_playerlist_header)
