# Ported from mineflayer/lib/particle.js
import weakref

from pyflayer.vec3 import Vec3

_cache = weakref.WeakKeyDictionary()


def loader(registry):
    cached = _cache.get(registry)
    if cached is not None:
        return cached

    class Particle:
        def __init__(self, id, position, offset, count=1, movementSpeed=0, longDistanceRender=False):
            self.id = id
            # JS: Object.assign(this, registry.particles[id] || registry.particlesByName[id])
            data = (registry.particles or {}).get(id)
            if data is None:
                data = (registry.particlesByName or {}).get(id)
            if data:
                for key, value in data.items():
                    setattr(self, key, value)
            self.position = position
            self.offset = offset
            self.count = count
            self.movementSpeed = movementSpeed
            self.longDistanceRender = longDistanceRender

        @classmethod
        def fromNetwork(cls, packet):
            if registry.supportFeature('updatedParticlesPacket'):
                # TODO: We add extra data that's inside packet.particle.data that varies by the particle's .type
                return cls(
                    packet['particle']['type'],
                    Vec3(packet['x'], packet['y'], packet['z']),
                    Vec3(packet['offsetX'], packet['offsetY'], packet['offsetZ']),
                    packet['amount'],
                    packet['velocityOffset'],
                    packet['longDistance']
                )
            else:
                return cls(
                    packet['particleId'],
                    Vec3(packet['x'], packet['y'], packet['z']),
                    Vec3(packet['offsetX'], packet['offsetY'], packet['offsetZ']),
                    packet['particles'],
                    packet['particleData'],
                    packet['longDistance']
                )

    _cache[registry] = Particle
    return Particle
