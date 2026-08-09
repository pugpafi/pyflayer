# Ported from mineflayer/lib/plugins/particle.js
from pyflayer.particle import loader as particle_loader


def inject(bot, options=None):
    Particle = particle_loader(bot.registry)

    def _on_world_particles(packet, *_):
        bot.emit('particle', Particle.fromNetwork(packet))
    bot._client.on('world_particles', _on_world_particles)
