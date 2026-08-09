# Ported from mineflayer/lib/plugins/ray_trace.js
import math

from pyflayer.prismarine.world import RaycastIterator
from pyflayer.vec3 import Vec3


def _getViewDirection(pitch, yaw):
    csPitch = math.cos(pitch)
    snPitch = math.sin(pitch)
    csYaw = math.cos(yaw)
    snYaw = math.sin(yaw)
    return Vec3(-snYaw * csPitch, snPitch, -csYaw * csPitch)


def inject(bot, options=None):
    def blockInSight(maxSteps=256, vectorLength=5 / 16):
        block = bot.blockAtCursor(maxSteps * vectorLength)
        if block:
            return block
        return None
    bot.blockInSight = blockInSight

    def blockAtCursor(maxDistance=256, matcher=None):
        return bot.blockAtEntityCursor(bot.entity, maxDistance, matcher)
    bot.blockAtCursor = blockAtCursor

    def entityAtCursor(maxDistance=3.5):
        block = bot.blockAtCursor(maxDistance)
        if block:
            maxDistance = block.intersect.distanceTo(bot.entity.position)

        entities = [e for e in bot.entities.values()
                   if e.type != 'object' and getattr(e, 'username', None) != bot.username
                   and e.position.distanceTo(bot.entity.position) <= maxDistance]

        dir_ = Vec3(-math.sin(bot.entity.yaw) * math.cos(bot.entity.pitch), math.sin(bot.entity.pitch),
                   -math.cos(bot.entity.yaw) * math.cos(bot.entity.pitch))
        iterator = RaycastIterator(bot.entity.position.offset(0, bot.entity.eyeHeight, 0), dir_.normalize(), maxDistance)

        targetEntity = None
        targetDist = maxDistance

        for entity in entities:
            w = entity.width / 2
            shapes = [[-w, 0, -w, w, entity.height, w]]
            intersect = iterator.intersect(shapes, entity.position)
            if intersect:
                entityDir = entity.position.minus(bot.entity.position)  # could combine into 1 line
                sign = _sign(entityDir.dot(dir_))
                if sign != -1:
                    dist = bot.entity.position.distanceTo(intersect.pos)
                    if dist < targetDist:
                        targetEntity = entity
                        targetDist = dist

        return targetEntity
    bot.entityAtCursor = entityAtCursor

    def blockAtEntityCursor(entity=None, maxDistance=256, matcher=None):
        entity = entity if entity is not None else bot.entity
        if not entity.position or not entity.height or not entity.pitch or not entity.yaw:
            return None
        position, height, pitch, yaw = entity.position, entity.height, entity.pitch, entity.yaw

        eyePosition = position.offset(0, height, 0)
        viewDirection = _getViewDirection(pitch, yaw)

        return bot.world.raycast(eyePosition, viewDirection, maxDistance, matcher)
    bot.blockAtEntityCursor = blockAtEntityCursor


def _sign(x):
    return (x > 0) - (x < 0)
