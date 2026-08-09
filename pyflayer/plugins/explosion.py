# Ported from mineflayer/lib/plugins/explosion.js
import math

from pyflayer.vec3 import Vec3


# https://minecraft.wiki/w/Explosion
def _calcExposure(playerPos, explosionPos, world):
    dx = 1 / (0.6 * 2 + 1)
    dy = 1 / (1.8 * 2 + 1)
    dz = 1 / (0.6 * 2 + 1)

    d3 = (1 - math.floor(1 / dx) * dx) / 2
    d4 = (1 - math.floor(1 / dz) * dz) / 2

    sampled = 0
    exposed = 0
    y = playerPos.y
    while y <= playerPos.y + 1.8:
        x = playerPos.x - 0.3 + d3
        while x <= playerPos.x + 0.3:
            z = playerPos.z - 0.3 + d4
            while z <= playerPos.z + 0.3:
                pos = Vec3(x, y, z)
                dir_ = pos.minus(explosionPos)
                range_ = dir_.norm()
                if world.raycast(explosionPos, dir_.normalize(), range_) is None:
                    exposed += 1
                sampled += 1
                z += 0.6 * dz
            x += 0.6 * dx
        y += 1.8 * dy
    return exposed / sampled


# https://minecraft.wiki/w/Armor#Damage_protection
def _getDamageAfterAbsorb(damages, armorValue, toughness):
    var3 = 2 + toughness / 4
    var4 = min(max(armorValue - damages / var3, armorValue * 0.2), 20)
    return damages * (1 - var4 / 25)


# https://minecraft.wiki/w/Attribute#Operations
def _getAttributeValue(prop):
    X = prop['value']
    for mod in prop['modifiers']:
        if mod['operation'] != 0:
            continue
        X += mod['amount']
    Y = X
    for mod in prop['modifiers']:
        if mod['operation'] != 1:
            continue
        Y += X * mod['amount']
    for mod in prop['modifiers']:
        if mod['operation'] != 2:
            continue
        Y += Y * mod['amount']
    return Y


def inject(bot, options=None):
    damageMultiplier = 7  # for 1.12+, 8 for 1.8. TODO: check when the change occurred (likely 1.9)
    armorThoughnessKey = 'generic.armorToughness'  # renamed in 1.16

    difficultyValues = {'peaceful': 0, 'easy': 1, 'normal': 2, 'hard': 3}

    def getExplosionDamages(targetEntity, sourcePos, power, rawDamages=False):
        distance = targetEntity.position.distanceTo(sourcePos)
        radius = 2 * power
        if distance >= radius:
            return 0
        exposure = _calcExposure(targetEntity.position, sourcePos, bot.world)
        impact = (1 - distance / radius) * exposure
        damages = math.floor((impact * impact + impact) * damageMultiplier * power + 1)

        # The following modifiers are constant for the input targetEntity and don't depend
        # on the source position, so if the goal is to compare between positions they can
        # be ignored to save computations.
        attributes = getattr(targetEntity, 'attributes', None) or {}
        if not rawDamages and attributes.get('generic.armor'):
            armor = _getAttributeValue(attributes['generic.armor'])
            armorToughness = _getAttributeValue(attributes[armorThoughnessKey])
            damages = _getDamageAfterAbsorb(damages, armor, armorToughness)

            # TODO: protection enchantment and resistance effects

            if targetEntity.type == 'player':
                damages *= difficultyValues[bot.game['difficulty']] * 0.5
        elif not rawDamages and not attributes.get('generic.armor'):
            return None
        return math.floor(damages)
    bot.getExplosionDamages = getExplosionDamages
