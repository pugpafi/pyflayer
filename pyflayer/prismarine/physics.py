# Ported from prismarine-physics@1.
import math
import struct

from pyflayer.vec3 import Vec3

__all__ = ['Physics', 'PlayerState', 'AABB']


def _fround(value):
    """Math.fround: round a double to the nearest float32."""
    return struct.unpack('f', struct.pack('f', value))[0]


def clamp(min_, x, max_):
    return max(min_, min(x, max_))


# lib/attribute.js
def getAttributeValue(prop):
    x = prop['value']
    for mod in prop['modifiers']:
        if mod['operation'] != 0:
            continue
        x += mod['amount']
    y = x
    for mod in prop['modifiers']:
        if mod['operation'] != 1:
            continue
        y += x * mod['amount']
    for mod in prop['modifiers']:
        if mod['operation'] != 2:
            continue
        y += y * mod['amount']
    return y


def createAttributeValue(base):
    return {'value': base, 'modifiers': []}


def addAttributeModifier(attributes, modifier):
    attributes['modifiers'].append(modifier)
    return attributes


def checkAttributeModifier(attributes, uuid):
    return any(modifier['uuid'] == uuid for modifier in attributes['modifiers'])


def deleteAttributeModifier(attributes, uuid):
    attributes['modifiers'] = [m for m in attributes['modifiers'] if m['uuid'] != uuid]
    return attributes


# lib/aabb.js
class AABB:
    def __init__(self, x0, y0, z0, x1, y1, z1):
        self.minX = x0
        self.minY = y0
        self.minZ = z0
        self.maxX = x1
        self.maxY = y1
        self.maxZ = z1

    def clone(self):
        return AABB(self.minX, self.minY, self.minZ, self.maxX, self.maxY, self.maxZ)

    def floor(self):
        self.minX = math.floor(self.minX)
        self.minY = math.floor(self.minY)
        self.minZ = math.floor(self.minZ)
        self.maxX = math.floor(self.maxX)
        self.maxY = math.floor(self.maxY)
        self.maxZ = math.floor(self.maxZ)

    def extend(self, dx, dy, dz):
        if dx < 0:
            self.minX += dx
        else:
            self.maxX += dx
        if dy < 0:
            self.minY += dy
        else:
            self.maxY += dy
        if dz < 0:
            self.minZ += dz
        else:
            self.maxZ += dz
        return self

    def contract(self, x, y, z):
        self.minX += x
        self.minY += y
        self.minZ += z
        self.maxX -= x
        self.maxY -= y
        self.maxZ -= z
        return self

    def expand(self, x, y, z):
        self.minX -= x
        self.minY -= y
        self.minZ -= z
        self.maxX += x
        self.maxY += y
        self.maxZ += z
        return self

    def offset(self, x, y, z):
        self.minX += x
        self.minY += y
        self.minZ += z
        self.maxX += x
        self.maxY += y
        self.maxZ += z
        return self

    def computeOffsetX(self, other, offsetX):
        if (other.maxY > self.minY and other.minY < self.maxY
                and other.maxZ > self.minZ and other.minZ < self.maxZ):
            if offsetX > 0.0 and other.maxX <= self.minX:
                offsetX = min(self.minX - other.maxX, offsetX)
            elif offsetX < 0.0 and other.minX >= self.maxX:
                offsetX = max(self.maxX - other.minX, offsetX)
        return offsetX

    def computeOffsetY(self, other, offsetY):
        if (other.maxX > self.minX and other.minX < self.maxX
                and other.maxZ > self.minZ and other.minZ < self.maxZ):
            if offsetY > 0.0 and other.maxY <= self.minY:
                offsetY = min(self.minY - other.maxY, offsetY)
            elif offsetY < 0.0 and other.minY >= self.maxY:
                offsetY = max(self.maxY - other.minY, offsetY)
        return offsetY

    def computeOffsetZ(self, other, offsetZ):
        if (other.maxX > self.minX and other.minX < self.maxX
                and other.maxY > self.minY and other.minY < self.maxY):
            if offsetZ > 0.0 and other.maxZ <= self.minZ:
                offsetZ = min(self.minZ - other.maxZ, offsetZ)
            elif offsetZ < 0.0 and other.minZ >= self.maxZ:
                offsetZ = max(self.maxZ - other.minZ, offsetZ)
        return offsetZ

    def intersects(self, other):
        return (self.minX < other.maxX and self.maxX > other.minX
                and self.minY < other.maxY and self.maxY > other.minY
                and self.minZ < other.maxZ and self.maxZ > other.minZ)


# lib/features.json
_FEATURES = [
    {'name': 'independentLiquidGravity', 'versions': ['1.8', '1.9', '1.10', '1.11', '1.12']},
    {'name': 'proportionalLiquidGravity',
     'versions': ['1.13', '1.14', '1.15', '1.16', '1.17', '1.18', '1.19', '1.20', '1.21']},
    {'name': 'velocityBlocksOnCollision',
     'versions': ['1.8', '1.9', '1.10', '1.11', '1.12', '1.13', '1.14']},
    {'name': 'velocityBlocksOnTop',
     'versions': ['1.15', '1.16', '1.17', '1.18', '1.19', '1.20', '1.21']},
    {'name': 'climbUsingJump', 'versions': ['1.14', '1.15', '1.16', '1.17', '1.18', '1.19', '1.20', '1.21']},
    {'name': 'climbableTrapdoor',
     'versions': ['1.9', '1.10', '1.11', '1.12', '1.13', '1.14', '1.15', '1.16', '1.17', '1.18', '1.19', '1.20', '1.21']},
]


def _makeSupportFeature(mcData):
    def supportFeature(feature):
        return any(f['name'] == feature and mcData.version.majorVersion in f['versions'] for f in _FEATURES)
    return supportFeature


# index.js: Physics(mcData, world)
def Physics(mcData, world):
    supportFeature = _makeSupportFeature(mcData)
    blocksByName = mcData.blocksByName

    # Block Slipperiness -- https://www.mcpk.wiki/w/index.php?title=Slipperiness
    blockSlipperiness = {}
    slimeBlockId = (blocksByName['slime_block']['id'] if 'slime_block' in blocksByName
                    else blocksByName['slime']['id'])
    blockSlipperiness[slimeBlockId] = 0.8
    blockSlipperiness[blocksByName['ice']['id']] = 0.98
    blockSlipperiness[blocksByName['packed_ice']['id']] = 0.98
    if 'frosted_ice' in blocksByName:  # 1.9+
        blockSlipperiness[blocksByName['frosted_ice']['id']] = 0.98
    if 'blue_ice' in blocksByName:  # 1.13+
        blockSlipperiness[blocksByName['blue_ice']['id']] = 0.989

    # Block ids
    soulsandId = blocksByName['soul_sand']['id']
    honeyblockId = blocksByName['honey_block']['id'] if 'honey_block' in blocksByName else -1  # 1.15+
    webId = blocksByName['cobweb']['id'] if 'cobweb' in blocksByName else blocksByName['web']['id']
    waterIds = [blocksByName['water']['id'],
               blocksByName['flowing_water']['id'] if 'flowing_water' in blocksByName else -1]
    lavaIds = [blocksByName['lava']['id'],
              blocksByName['flowing_lava']['id'] if 'flowing_lava' in blocksByName else -1]
    ladderId = blocksByName['ladder']['id']
    vineId = blocksByName['vine']['id']
    scaffoldingId = blocksByName['scaffolding']['id'] if 'scaffolding' in blocksByName else -1  # 1.14+

    trapdoorIds = set()
    for name in ('iron_trapdoor', 'acacia_trapdoor', 'birch_trapdoor', 'jungle_trapdoor', 'oak_trapdoor',
                'dark_oak_trapdoor', 'spruce_trapdoor', 'crimson_trapdoor', 'warped_trapdoor',
                'mangrove_trapdoor', 'cherry_trapdoor', 'bamboo_trapdoor',
                'copper_trapdoor', 'exposed_copper_trapdoor', 'weathered_copper_trapdoor',
                'oxidized_copper_trapdoor', 'waxed_copper_trapdoor',
                'waxed_exposed_copper_trapdoor', 'waxed_weathered_copper_trapdoor',
                'waxed_oxidized_copper_trapdoor'):
        if name in blocksByName:
            trapdoorIds.add(blocksByName[name]['id'])

    waterLike = set()
    for name in ('seagrass', 'tall_seagrass', 'kelp', 'kelp_plant'):  # 1.13+
        if name in blocksByName:
            waterLike.add(blocksByName[name]['id'])
    bubblecolumnId = blocksByName['bubble_column']['id'] if 'bubble_column' in blocksByName else -1  # 1.13+
    if 'bubble_column' in blocksByName:
        waterLike.add(bubblecolumnId)

    physics = {
        'gravity': 0.08,  # blocks/tick^2 https://minecraft.gamepedia.com/Entity#Motion_of_entities
        'airdrag': _fround(1 - 0.02),  # actually (1 - drag)
        'yawSpeed': 3.0,
        'pitchSpeed': 3.0,
        'playerSpeed': 0.1,
        'sprintSpeed': 0.3,
        'sneakSpeed': 0.3,
        'stepHeight': 0.6,  # how much height can the bot step on without jump
        'negligeableVelocity': 0.003,  # actually 0.005 for 1.8, but seems fine
        'soulsandSpeed': 0.4,
        'honeyblockSpeed': 0.4,
        'honeyblockJumpSpeed': 0.4,
        'ladderMaxSpeed': 0.15,
        'ladderClimbSpeed': 0.2,
        'playerHalfWidth': 0.3,
        'playerHeight': 1.8,
        'waterInertia': 0.8,
        'lavaInertia': 0.5,
        'liquidAcceleration': 0.02,
        'airborneInertia': 0.91,
        'airborneAcceleration': 0.02,
        'defaultSlipperiness': 0.6,
        'outOfLiquidImpulse': 0.3,
        'autojumpCooldown': 10,  # ticks (0.5s)
        'bubbleColumnSurfaceDrag': {'down': 0.03, 'maxDown': -0.9, 'up': 0.1, 'maxUp': 1.8},
        'bubbleColumnDrag': {'down': 0.03, 'maxDown': -0.3, 'up': 0.06, 'maxUp': 0.7},
        'slowFalling': 0.125,
        'movementSpeedAttribute': mcData.attributesByName['movementSpeed']['resource'],
        'sprintingUUID': '662a6b8d-da3e-4c1c-8813-96ea6097278d',  # SPEED_MODIFIER_SPRINTING_UUID (LivingEntity.java)
    }

    if supportFeature('independentLiquidGravity'):
        physics['waterGravity'] = 0.02
        physics['lavaGravity'] = 0.02
    elif supportFeature('proportionalLiquidGravity'):
        physics['waterGravity'] = physics['gravity'] / 16
        physics['lavaGravity'] = physics['gravity'] / 4
    else:
        raise Exception('No liquid gravity settings, have you made sure the liquid gravity features are up to date?')

    def getEntityAttribute(entity, name, default):
        descriptor = (mcData.attributesByName or {}).get(name)
        attributes = getattr(entity, 'attributes', None) or {}
        prop = attributes.get(descriptor['resource']) if descriptor else None
        return getAttributeValue(prop) if prop else default

    def getPlayerBB(pos):
        w = physics['playerHalfWidth']
        return AABB(-w, 0, -w, w, physics['playerHeight'], w).offset(pos.x, pos.y, pos.z)

    def setPositionToBB(bb, pos):
        pos.x = bb.minX + physics['playerHalfWidth']
        pos.y = bb.minY
        pos.z = bb.minZ + physics['playerHalfWidth']

    def getSurroundingBBs(world, queryBB):
        surroundingBBs = []
        cursor = Vec3(0, 0, 0)
        y = math.floor(queryBB.minY) - 1
        while y <= math.floor(queryBB.maxY):
            z = math.floor(queryBB.minZ)
            while z <= math.floor(queryBB.maxZ):
                x = math.floor(queryBB.minX)
                while x <= math.floor(queryBB.maxX):
                    cursor.x, cursor.y, cursor.z = x, y, z
                    block = world.getBlock(cursor)
                    if block:
                        blockPos = block.position
                        for shape in block.shapes:
                            blockBB = AABB(shape[0], shape[1], shape[2], shape[3], shape[4], shape[5])
                            blockBB.offset(blockPos.x, blockPos.y, blockPos.z)
                            surroundingBBs.append(blockBB)
                    x += 1
                z += 1
            y += 1
        return surroundingBBs

    def hasSupportBelow(pos, dx, dz, maxDrop):
        """Return whether the moved footprint has collision within maxDrop.

        Vanilla's crouch edge protection probes the actual collision geometry
        below the player. Merely finding a block in one of the scanned cells
        is not enough: a carpet almost a block below the feet, for example,
        must not be treated like a half-block slab.
        """
        bb = getPlayerBB(pos).offset(dx, 0, dz)
        epsilon = 1e-7
        probe = AABB(
            bb.minX, bb.minY - maxDrop - epsilon, bb.minZ,
            bb.maxX, bb.minY, bb.maxZ,
        )
        return any(probe.intersects(blockBB) for blockBB in getSurroundingBBs(world, probe))

    def collideBoundingBox(bb, dx, dy, dz, surroundingBBs):
        """Clip a movement vector using vanilla's axis ordering."""
        if dy != 0:
            for blockBB in surroundingBBs:
                dy = blockBB.computeOffsetY(bb, dy)
            bb.offset(0, dy, 0)

        # Vanilla resolves the larger horizontal component first. A fixed
        # X-then-Z order produces direction-dependent corner and stair motion.
        xFirst = abs(dx) >= abs(dz)
        if xFirst:
            if dx != 0:
                for blockBB in surroundingBBs:
                    dx = blockBB.computeOffsetX(bb, dx)
                bb.offset(dx, 0, 0)
            if dz != 0:
                for blockBB in surroundingBBs:
                    dz = blockBB.computeOffsetZ(bb, dz)
                bb.offset(0, 0, dz)
        else:
            if dz != 0:
                for blockBB in surroundingBBs:
                    dz = blockBB.computeOffsetZ(bb, dz)
                bb.offset(0, 0, dz)
            if dx != 0:
                for blockBB in surroundingBBs:
                    dx = blockBB.computeOffsetX(bb, dx)
                bb.offset(dx, 0, 0)
        return dx, dy, dz

    def adjustPositionHeight(pos):
        playerBB = getPlayerBB(pos)
        queryBB = playerBB.clone().extend(0, -1, 0)
        surroundingBBs = getSurroundingBBs(world, queryBB)
        dy = -1
        for blockBB in surroundingBBs:
            dy = blockBB.computeOffsetY(playerBB, dy)
        pos.y += dy
    physics['adjustPositionHeight'] = adjustPositionHeight

    def moveEntity(entity, world, dx, dy, dz):
        vel = entity.vel
        pos = entity.pos
        stepHeight = getEntityAttribute(entity, 'stepHeight', physics['stepHeight'])

        if getattr(entity, 'isInWeb', False):
            dx *= 0.25
            dy *= 0.05
            dz *= 0.25
            vel.x = 0
            vel.y = 0
            vel.z = 0
            entity.isInWeb = False

        oldVelX = dx
        oldVelY = dy
        oldVelZ = dz

        if entity.control.get('sneak') and entity.onGround:
            step = 0.05

            while dx != 0 and not hasSupportBelow(pos, dx, 0, stepHeight):
                oldVelX = dx
                if -step <= dx < step:
                    dx = 0
                elif dx > 0:
                    dx -= step
                else:
                    dx += step

            while dz != 0 and not hasSupportBelow(pos, 0, dz, stepHeight):
                oldVelZ = dz
                if -step <= dz < step:
                    dz = 0
                elif dz > 0:
                    dz -= step
                else:
                    dz += step

            while dx != 0 and dz != 0 and not hasSupportBelow(pos, dx, dz, stepHeight):
                if -step <= dx < step:
                    dx = 0
                elif dx > 0:
                    dx -= step
                else:
                    dx += step

                if -step <= dz < step:
                    dz = 0
                elif dz > 0:
                    dz -= step
                else:
                    dz += step

                oldVelX = dx
                oldVelZ = dz

        playerBB = getPlayerBB(pos)
        queryBB = playerBB.clone().extend(dx, dy, dz)
        surroundingBBs = getSurroundingBBs(world, queryBB)
        oldBB = playerBB.clone()

        dx, dy, dz = collideBoundingBox(playerBB, dx, dy, dz, surroundingBBs)

        # Step on block if height < stepHeight
        if (stepHeight > 0
                and (entity.onGround or (dy != oldVelY and oldVelY < 0))
                and (dx != oldVelX or dz != oldVelZ)):
            normalX, normalY, normalZ = dx, dy, dz
            normalBB = playerBB
            normalNorm = normalX * normalX + normalZ * normalZ

            # Modern vanilla gathers the reachable collision-surface heights
            # and tries them from low to high. The old fixed 0.6-up/then-down
            # approximation can choose the wrong part of a slab or stair and
            # causes alternating half-block lifts.
            baseBB = oldBB.clone().offset(0, normalY, 0)
            queryBB = baseBB.clone().extend(oldVelX, stepHeight, oldVelZ)
            stepBBs = getSurroundingBBs(world, queryBB)
            candidates = []
            for blockBB in stepBBs:
                height = blockBB.maxY - baseBB.minY
                if 1e-7 < height <= stepHeight + 1e-7:
                    if not any(abs(height - candidate) < 1e-7 for candidate in candidates):
                        candidates.append(height)
            candidates.sort()

            for height in candidates:
                candidateBB = baseBB.clone()
                rise = height
                for blockBB in stepBBs:
                    rise = blockBB.computeOffsetY(candidateBB, rise)
                if rise + 1e-7 < height:
                    continue
                candidateBB.offset(0, rise, 0)

                stepX, _, stepZ = collideBoundingBox(
                    candidateBB, oldVelX, 0, oldVelZ, stepBBs,
                )
                stepNorm = stepX * stepX + stepZ * stepZ
                if stepNorm > normalNorm + 1e-12:
                    dx, dy, dz = stepX, normalY + rise, stepZ
                    playerBB = candidateBB
                    break
            else:
                dx, dy, dz = normalX, normalY, normalZ
                playerBB = normalBB

        # Update flags
        setPositionToBB(playerBB, pos)
        entity.isCollidedHorizontally = dx != oldVelX or dz != oldVelZ
        entity.isCollidedVertically = dy != oldVelY
        entity.onGround = entity.isCollidedVertically and oldVelY < 0

        blockAtFeet = world.getBlock(pos.offset(0, -0.2, 0))

        if dx != oldVelX:
            vel.x = 0
        if dz != oldVelZ:
            vel.z = 0
        if dy != oldVelY:
            if blockAtFeet and blockAtFeet.type == slimeBlockId and not entity.control.get('sneak'):
                vel.y = -vel.y
            else:
                vel.y = 0

        # Finally, apply block collisions (web, soulsand...)
        playerBB.contract(0.001, 0.001, 0.001)
        cursor = Vec3(0, 0, 0)
        y = math.floor(playerBB.minY)
        while y <= math.floor(playerBB.maxY):
            z = math.floor(playerBB.minZ)
            while z <= math.floor(playerBB.maxZ):
                x = math.floor(playerBB.minX)
                while x <= math.floor(playerBB.maxX):
                    cursor.x, cursor.y, cursor.z = x, y, z
                    block = world.getBlock(cursor)
                    if block:
                        if supportFeature('velocityBlocksOnCollision'):
                            if block.type == soulsandId:
                                vel.x *= physics['soulsandSpeed']
                                vel.z *= physics['soulsandSpeed']
                            elif block.type == honeyblockId:
                                vel.x *= physics['honeyblockSpeed']
                                vel.z *= physics['honeyblockSpeed']
                        if block.type == webId:
                            entity.isInWeb = True
                        elif block.type == bubblecolumnId:
                            down = not block.metadata
                            aboveBlock = world.getBlock(cursor.offset(0, 1, 0))
                            bubbleDrag = (physics['bubbleColumnSurfaceDrag']
                                         if (aboveBlock and aboveBlock.type == 0)
                                         else physics['bubbleColumnDrag'])
                            if down:
                                vel.y = max(bubbleDrag['maxDown'], vel.y - bubbleDrag['down'])
                            else:
                                vel.y = min(bubbleDrag['maxUp'], vel.y + bubbleDrag['up'])
                    x += 1
                z += 1
            y += 1
        if supportFeature('velocityBlocksOnTop'):
            blockBelow = world.getBlock(entity.pos.floored().offset(0, -0.5, 0))
            if blockBelow:
                if blockBelow.type == soulsandId:
                    vel.x *= physics['soulsandSpeed']
                    vel.z *= physics['soulsandSpeed']
                elif blockBelow.type == honeyblockId:
                    vel.x *= physics['honeyblockSpeed']
                    vel.z *= physics['honeyblockSpeed']

    def getLookingVector(entity):
        yaw = entity.yaw
        pitch = entity.pitch
        sinYaw = math.sin(yaw)
        cosYaw = math.cos(yaw)
        sinPitch = math.sin(pitch)
        cosPitch = math.cos(pitch)
        lookX = -sinYaw * cosPitch
        lookY = sinPitch
        lookZ = -cosYaw * cosPitch
        lookDir = Vec3(lookX, lookY, lookZ)
        return {
            'yaw': yaw, 'pitch': pitch, 'sinYaw': sinYaw, 'cosYaw': cosYaw,
            'sinPitch': sinPitch, 'cosPitch': cosPitch,
            'lookX': lookX, 'lookY': lookY, 'lookZ': lookZ, 'lookDir': lookDir,
        }

    def applyHeading(entity, strafe, forward, multiplier):
        speed = math.sqrt(strafe * strafe + forward * forward)
        if speed < 0.01:
            return Vec3(0, 0, 0)

        speed = multiplier / max(speed, 1)
        strafe *= speed
        forward *= speed

        yaw = math.pi - entity.yaw
        sin = math.sin(yaw)
        cos = math.cos(yaw)

        vel = entity.vel
        vel.x -= strafe * cos + forward * sin
        vel.z += forward * cos - strafe * sin

    climbableTrapdoorFeature = supportFeature('climbableTrapdoor')

    def isOnLadder(world, pos):
        block = world.getBlock(pos)
        if not block:
            return False
        if block.type == ladderId or block.type == vineId:
            return True
        if scaffoldingId != -1 and block.type == scaffoldingId:
            return True

        # Since 1.9, when a trapdoor satisfies the following conditions, it also becomes
        # climbable: 1. above a ladder. 2. opened. 3. faces same direction as the ladder.
        if climbableTrapdoorFeature and block.type in trapdoorIds:
            blockBelow = world.getBlock(pos.offset(0, -1, 0))
            if not blockBelow or blockBelow.type != ladderId:
                return False
            blockProperties = block._properties
            if not blockProperties.get('open'):
                return False
            if blockProperties.get('facing') != blockBelow.getProperties().get('facing'):
                return False
            return True
        return False

    def doesNotCollide(world, pos):
        pBB = getPlayerBB(pos)
        return (not any(pBB.intersects(x) for x in getSurroundingBBs(world, pBB))
                and len(getWaterInBB(world, pBB)) == 0)

    def moveEntityWithHeading(entity, world, strafe, forward):
        vel = entity.vel
        pos = entity.pos

        gravityMultiplier = physics['slowFalling'] if (vel.y <= 0 and entity.slowFalling > 0) else 1
        gravity = getEntityAttribute(entity, 'gravity', physics['gravity'])

        if entity.isInWater or entity.isInLava:
            # Water / Lava movement
            lastY = pos.y
            acceleration = physics['liquidAcceleration']
            inertia = physics['waterInertia'] if entity.isInWater else physics['lavaInertia']
            horizontalInertia = inertia

            if entity.isInWater:
                strider = min(entity.depthStrider, 3)
                if not entity.onGround:
                    strider *= 0.5
                if strider > 0:
                    horizontalInertia += (0.546 - horizontalInertia) * strider / 3
                    acceleration += (0.7 - acceleration) * strider / 3
                if entity.dolphinsGrace > 0:
                    horizontalInertia = 0.96

            applyHeading(entity, strafe, forward, acceleration)
            moveEntity(entity, world, vel.x, vel.y, vel.z)
            vel.y *= inertia
            if supportFeature('proportionalLiquidGravity'):
                liquidGravity = gravity / (16 if entity.isInWater else 4)
            else:
                liquidGravity = physics['waterGravity'] if entity.isInWater else physics['lavaGravity']
            vel.y -= liquidGravity * gravityMultiplier
            vel.x *= horizontalInertia
            vel.z *= horizontalInertia

            if entity.isCollidedHorizontally and doesNotCollide(
                    world, pos.offset(vel.x, vel.y + 0.6 - pos.y + lastY, vel.z)):
                vel.y = physics['outOfLiquidImpulse']  # jump out of liquid

        elif getattr(entity, 'elytraFlying', False):
            look = getLookingVector(entity)
            pitch, sinPitch, cosPitch, lookDir = look['pitch'], look['sinPitch'], look['cosPitch'], look['lookDir']
            horizontalSpeed = math.sqrt(vel.x * vel.x + vel.z * vel.z)
            cosPitchSquared = cosPitch * cosPitch
            vel.y += gravity * gravityMultiplier * (-1.0 + cosPitchSquared * 0.75)
            if vel.y < 0.0 and cosPitch > 0.0:
                movingDownSpeedModifier = vel.y * (-0.1) * cosPitchSquared
                vel.x += lookDir.x * movingDownSpeedModifier / cosPitch
                vel.y += movingDownSpeedModifier
                vel.z += lookDir.z * movingDownSpeedModifier / cosPitch

            if pitch > 0.0 and cosPitch > 0.0:
                lookDownSpeedModifier = horizontalSpeed * sinPitch * 0.04
                vel.x += -lookDir.x * lookDownSpeedModifier / cosPitch
                vel.y += lookDownSpeedModifier * 3.2
                vel.z += -lookDir.z * lookDownSpeedModifier / cosPitch

            if cosPitch > 0.0:
                vel.x += (lookDir.x / cosPitch * horizontalSpeed - vel.x) * 0.1
                vel.z += (lookDir.z / cosPitch * horizontalSpeed - vel.z) * 0.1

            vel.x *= 0.99
            vel.y *= 0.98
            vel.z *= 0.99
            moveEntity(entity, world, vel.x, vel.y, vel.z)

            if entity.onGround:
                entity.elytraFlying = False
        else:
            # Normal movement
            acceleration = 0.0
            inertia = 0.0
            blockUnder = world.getBlock(pos.offset(0, -1, 0))
            if entity.onGround and blockUnder:
                if getattr(entity, 'attributes', None) and physics['movementSpeedAttribute'] in entity.attributes:
                    playerSpeedAttribute = entity.attributes[physics['movementSpeedAttribute']]
                else:
                    playerSpeedAttribute = createAttributeValue(physics['playerSpeed'])
                playerSpeedAttribute = deleteAttributeModifier(playerSpeedAttribute, physics['sprintingUUID'])
                if entity.control.get('sprint'):
                    if not checkAttributeModifier(playerSpeedAttribute, physics['sprintingUUID']):
                        playerSpeedAttribute = addAttributeModifier(playerSpeedAttribute, {
                            'uuid': physics['sprintingUUID'], 'amount': physics['sprintSpeed'], 'operation': 2,
                        })
                attributeSpeed = getAttributeValue(playerSpeedAttribute)
                inertia = blockSlipperiness.get(blockUnder.type, physics['defaultSlipperiness']) * 0.91
                acceleration = attributeSpeed * (0.1627714 / (inertia * inertia * inertia))
                if acceleration < 0:
                    acceleration = 0
            else:
                acceleration = physics['airborneAcceleration']
                inertia = physics['airborneInertia']
                if entity.control.get('sprint'):
                    airSprintFactor = physics['airborneAcceleration'] * 0.3
                    acceleration += airSprintFactor

            applyHeading(entity, strafe, forward, acceleration)

            if isOnLadder(world, pos):
                vel.x = clamp(-physics['ladderMaxSpeed'], vel.x, physics['ladderMaxSpeed'])
                vel.z = clamp(-physics['ladderMaxSpeed'], vel.z, physics['ladderMaxSpeed'])
                vel.y = max(vel.y, 0 if entity.control.get('sneak') else -physics['ladderMaxSpeed'])

            moveEntity(entity, world, vel.x, vel.y, vel.z)

            if isOnLadder(world, pos) and (entity.isCollidedHorizontally
                                          or (supportFeature('climbUsingJump') and entity.control.get('jump'))):
                vel.y = physics['ladderClimbSpeed']  # climb ladder

            # Apply friction and gravity
            if entity.levitation > 0:
                vel.y += (0.05 * entity.levitation - vel.y) * 0.2
            else:
                vel.y -= gravity * gravityMultiplier
            vel.y *= physics['airdrag']
            vel.x *= inertia
            vel.z *= inertia

    def isMaterialInBB(world, queryBB, types):
        cursor = Vec3(0, 0, 0)
        y = math.floor(queryBB.minY)
        while y <= math.floor(queryBB.maxY):
            z = math.floor(queryBB.minZ)
            while z <= math.floor(queryBB.maxZ):
                x = math.floor(queryBB.minX)
                while x <= math.floor(queryBB.maxX):
                    cursor.x, cursor.y, cursor.z = x, y, z
                    block = world.getBlock(cursor)
                    if block and block.type in types:
                        return True
                    x += 1
                z += 1
            y += 1
        return False

    def getLiquidHeightPcent(block):
        return (getRenderedDepth(block) + 1) / 9

    def getRenderedDepth(block):
        if not block:
            return -1
        if block.type in waterLike:
            return 0
        if block.isWaterlogged:
            return 0
        if block.type not in waterIds:
            return -1
        meta = block.metadata
        return 0 if meta >= 8 else meta

    def getFlow(world, block):
        curlevel = getRenderedDepth(block)
        flow = Vec3(0, 0, 0)
        for dx, dz in ((0, 1), (-1, 0), (0, -1), (1, 0)):
            adjBlock = world.getBlock(block.position.offset(dx, 0, dz))
            adjLevel = getRenderedDepth(adjBlock)
            if adjLevel < 0:
                if adjBlock and adjBlock.boundingBox != 'empty':
                    adjLevel2 = getRenderedDepth(world.getBlock(block.position.offset(dx, -1, dz)))
                    if adjLevel2 >= 0:
                        f = adjLevel2 - (curlevel - 8)
                        flow.x += dx * f
                        flow.z += dz * f
            else:
                f = adjLevel - curlevel
                flow.x += dx * f
                flow.z += dz * f

        if block.metadata >= 8:
            for dx, dz in ((0, 1), (-1, 0), (0, -1), (1, 0)):
                adjBlock = world.getBlock(block.position.offset(dx, 0, dz))
                adjUpBlock = world.getBlock(block.position.offset(dx, 1, dz))
                if ((adjBlock and adjBlock.boundingBox != 'empty')
                        or (adjUpBlock and adjUpBlock.boundingBox != 'empty')):
                    flow.normalize().translate(0, -6, 0)

        return flow.normalize()

    def getWaterInBB(world, bb):
        waterBlocks = []
        cursor = Vec3(0, 0, 0)
        y = math.floor(bb.minY)
        while y <= math.floor(bb.maxY):
            z = math.floor(bb.minZ)
            while z <= math.floor(bb.maxZ):
                x = math.floor(bb.minX)
                while x <= math.floor(bb.maxX):
                    cursor.x, cursor.y, cursor.z = x, y, z
                    block = world.getBlock(cursor)
                    if block and (block.type in waterIds or block.type in waterLike or block.isWaterlogged):
                        waterLevel = cursor.y + 1 - getLiquidHeightPcent(block)
                        if bb.minY < waterLevel:
                            waterBlocks.append(block)
                    x += 1
                z += 1
            y += 1
        return waterBlocks

    def isInWaterApplyCurrent(world, bb, vel):
        acceleration = Vec3(0, 0, 0)
        waterBlocks = getWaterInBB(world, bb)
        isInWater = len(waterBlocks) > 0
        for block in waterBlocks:
            flow = getFlow(world, block)
            acceleration.add(flow)

        length = acceleration.norm()
        if length > 0:
            vel.x += acceleration.x / length * 0.014
            vel.y += acceleration.y / length * 0.014
            vel.z += acceleration.z / length * 0.014
        return isInWater

    def simulatePlayer(entity, world):
        vel = entity.vel
        pos = entity.pos

        # Player dimensions change with pose. In particular, crouching is
        # 1.5 blocks tall and is required to traverse a one-block-plus-slab
        # opening. Keep other explicit poses (swimming/gliding) supplied by
        # the entity layer instead of forcing every player back to 1.8.
        entityHeight = getattr(entity, 'height', physics['playerHeight'])
        if entity.control.get('sneak') and 1.5 < entityHeight <= 1.8:
            entityHeight = 1.5
        elif not entity.control.get('sneak') and abs(entityHeight - 1.5) < 1e-7:
            # Releasing crouch only restores the standing pose when the full
            # hitbox fits. This is what lets vanilla stay crouched below a
            # top slab instead of expanding into it.
            w = physics['playerHalfWidth']
            standingBB = AABB(-w, 0, -w, w, 1.8, w).offset(pos.x, pos.y, pos.z)
            if not any(standingBB.intersects(blockBB)
                       for blockBB in getSurroundingBBs(world, standingBB)):
                entityHeight = 1.8
        if entityHeight and math.isfinite(entityHeight):
            entity.height = entityHeight
            physics['playerHeight'] = entityHeight

        waterBB = getPlayerBB(pos).contract(0.001, 0.401, 0.001)
        lavaBB = getPlayerBB(pos).contract(0.1, 0.4, 0.1)

        entity.isInWater = isInWaterApplyCurrent(world, waterBB, vel)
        entity.isInLava = isMaterialInBB(world, lavaBB, lavaIds)

        # Reset velocity component if it falls under the threshold
        if abs(vel.x) < physics['negligeableVelocity']:
            vel.x = 0
        if abs(vel.y) < physics['negligeableVelocity']:
            vel.y = 0
        if abs(vel.z) < physics['negligeableVelocity']:
            vel.z = 0

        # Handle inputs
        if entity.control.get('jump') or getattr(entity, 'jumpQueued', False):
            if entity.jumpTicks > 0:
                entity.jumpTicks -= 1
            if entity.isInWater or entity.isInLava:
                vel.y += 0.04
            elif entity.onGround and entity.jumpTicks == 0:
                blockBelow = world.getBlock(entity.pos.floored().offset(0, -0.5, 0))
                jumpStrength = getEntityAttribute(entity, 'jumpStrength', _fround(0.42))
                vel.y = jumpStrength * (physics['honeyblockJumpSpeed']
                                        if (blockBelow and blockBelow.type == honeyblockId) else 1)
                if entity.jumpBoost > 0:
                    vel.y += 0.1 * entity.jumpBoost
                if entity.control.get('sprint'):
                    yaw = math.pi - entity.yaw
                    vel.x -= math.sin(yaw) * 0.2
                    vel.z += math.cos(yaw) * 0.2
                entity.jumpTicks = physics['autojumpCooldown']
        else:
            entity.jumpTicks = 0  # reset autojump cooldown
        entity.jumpQueued = False

        strafe = (entity.control.get('right', 0) - entity.control.get('left', 0)) * 0.98
        forward = (entity.control.get('forward', 0) - entity.control.get('back', 0)) * 0.98

        if entity.control.get('sneak'):
            sneakSpeed = getEntityAttribute(entity, 'sneakingSpeed', physics['sneakSpeed'])
            strafe *= sneakSpeed
            forward *= sneakSpeed

        entity.elytraFlying = (getattr(entity, 'elytraFlying', False) and entity.elytraEquipped
                               and not entity.onGround and not entity.levitation)

        if getattr(entity, 'fireworkRocketDuration', 0) > 0:
            if not entity.elytraFlying:
                entity.fireworkRocketDuration = 0
            else:
                lookDir = getLookingVector(entity)['lookDir']
                vel.x += lookDir.x * 0.1 + (lookDir.x * 1.5 - vel.x) * 0.5
                vel.y += lookDir.y * 0.1 + (lookDir.y * 1.5 - vel.y) * 0.5
                vel.z += lookDir.z * 0.1 + (lookDir.z * 1.5 - vel.z) * 0.5
                entity.fireworkRocketDuration -= 1

        moveEntityWithHeading(entity, world, strafe, forward)

        return entity
    physics['simulatePlayer'] = simulatePlayer

    return physics


def _getEffectLevel(mcData, effectName, effects):
    effectDescriptor = (mcData.effectsByName or {}).get(effectName)
    if not effectDescriptor:
        return 0
    effectInfo = (effects or {}).get(effectDescriptor['id'])
    if not effectInfo:
        return 0
    return effectInfo['amplifier'] + 1


def _getEnchantmentLevel(mcData, enchantmentName, enchantments):
    enchantmentDescriptor = (mcData.enchantmentsByName or {}).get(enchantmentName)
    for enchInfo in enchantments:
        id_ = enchInfo.get('id') if isinstance(enchInfo, dict) else getattr(enchInfo, 'id', None)
        if isinstance(id_, str):
            if enchantmentName in id_:
                return enchInfo['lvl'] if isinstance(enchInfo, dict) else enchInfo.lvl
        elif enchantmentDescriptor and id_ == enchantmentDescriptor['id']:
            return enchInfo['lvl'] if isinstance(enchInfo, dict) else enchInfo.lvl
    return 0


# PlayerState
class PlayerState:
    def __init__(self, bot, control):
        from pyflayer.prismarine import nbt
        from pyflayer.registry import load_registry

        mcData = load_registry(bot.version)

        # Input / Outputs
        self.pos = bot.entity.position.clone()
        self.vel = bot.entity.velocity.clone()
        self.onGround = bot.entity.onGround
        self.isInWater = bot.entity.isInWater
        self.isInLava = bot.entity.isInLava
        self.isInWeb = bot.entity.isInWeb
        self.isCollidedHorizontally = bot.entity.isCollidedHorizontally
        self.isCollidedVertically = bot.entity.isCollidedVertically
        self.elytraFlying = bot.entity.elytraFlying
        self.jumpTicks = bot.jumpTicks
        self.jumpQueued = bot.jumpQueued
        self.fireworkRocketDuration = bot.fireworkRocketDuration
        self.height = bot.entity.height

        # Input only (not modified)
        self.attributes = bot.entity.attributes
        self.yaw = bot.entity.yaw
        self.pitch = bot.entity.pitch
        self.control = control

        # effects
        effects = bot.entity.effects

        self.jumpBoost = _getEffectLevel(mcData, 'JumpBoost', effects)
        self.speed = _getEffectLevel(mcData, 'Speed', effects)
        self.slowness = _getEffectLevel(mcData, 'Slowness', effects)

        self.dolphinsGrace = _getEffectLevel(mcData, 'DolphinsGrace', effects)
        self.slowFalling = _getEffectLevel(mcData, 'SlowFalling', effects)
        self.levitation = _getEffectLevel(mcData, 'Levitation', effects)

        # armour enchantments
        boots = bot.inventory.slots[8]
        if boots and getattr(boots, 'nbt', None):
            simplifiedNbt = nbt.simplify(boots.nbt)
            enchantments = simplifiedNbt.get('Enchantments') or simplifiedNbt.get('ench') or []
            self.depthStrider = _getEnchantmentLevel(mcData, 'depth_strider', enchantments)
        else:
            self.depthStrider = 0

        # extra elytra requirements
        item = bot.inventory.slots[6]
        self.elytraEquipped = item is not None and item.name == 'elytra'

    def apply(self, bot):
        bot.entity.position = self.pos
        bot.entity.velocity = self.vel
        bot.entity.onGround = self.onGround
        bot.entity.isInWater = self.isInWater
        bot.entity.isInLava = self.isInLava
        bot.entity.isInWeb = self.isInWeb
        bot.entity.isCollidedHorizontally = self.isCollidedHorizontally
        bot.entity.isCollidedVertically = self.isCollidedVertically
        bot.entity.elytraFlying = self.elytraFlying
        bot.jumpTicks = self.jumpTicks
        bot.jumpQueued = self.jumpQueued
        bot.fireworkRocketDuration = self.fireworkRocketDuration
        bot.entity.height = self.height
