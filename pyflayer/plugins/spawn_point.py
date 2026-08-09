# Ported from mineflayer/lib/plugins/spawn_point.js
from pyflayer.vec3 import Vec3


def inject(bot, options=None):
    bot.spawnPoint = Vec3(0, 0, 0)

    def _on_spawn_position(packet, *_):
        pos = packet['globalPos']['location'] if bot.supportFeature('spawnPositionIsGlobal') else packet['location']
        bot.spawnPoint = Vec3(pos['x'], pos['y'], pos['z'])
        bot.emit('game')
    bot._client.on('spawn_position', _on_spawn_position)
