# Ported from mineflayer/lib/plugins/boss_bar.js
from pyflayer.bossbar import loader as bossbar_loader


def inject(bot, options=None):
    BossBar = bossbar_loader(bot.registry)
    bars = {}

    def extractTitle(title):
        if not title:
            return ''
        if isinstance(title, str):
            return title
        return title  # let BossBar handle the original object

    def handleBossBarPacket(packet, *_):
        if packet['action'] == 0:
            bars[packet['entityUUID']] = BossBar(
                packet['entityUUID'], extractTitle(packet['title']), packet['health'],
                packet['dividers'], packet['color'], packet['flags'])
            bot.emit('bossBarCreated', bars[packet['entityUUID']])
        elif packet['action'] == 1:
            bot.emit('bossBarDeleted', bars.get(packet['entityUUID']))
            bars.pop(packet['entityUUID'], None)
        else:
            if packet['entityUUID'] not in bars:
                return
            if packet['action'] == 2 and packet.get('health') is not None:
                bars[packet['entityUUID']].health = packet['health']
            if packet['action'] == 3 and packet.get('title') is not None:
                bars[packet['entityUUID']].title = extractTitle(packet['title'])
            if packet['action'] == 4:
                if packet.get('dividers') is not None:
                    bars[packet['entityUUID']].dividers = packet['dividers']
                if packet.get('color') is not None:
                    bars[packet['entityUUID']].color = packet['color']
            if packet['action'] == 5 and packet.get('flags') is not None:
                bars[packet['entityUUID']].flags = packet['flags']
            bot.emit('bossBarUpdated', bars[packet['entityUUID']])

    # Handle all possible packet names
    bot._client.on('boss_bar', handleBossBarPacket)
    bot._client.on('bossbar', handleBossBarPacket)
    bot._client.on('boss_bar_update', handleBossBarPacket)

    type(bot).bossBars = property(lambda self: list(bars.values()))
