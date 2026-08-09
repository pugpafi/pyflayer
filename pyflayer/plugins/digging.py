# Ported from mineflayer/lib/plugins/digging.js
import math
import time

from pyflayer.events import clearInterval, clearTimeout, setInterval, setTimeout
from pyflayer.prismarine.world import BlockFace as BlockFaces
from pyflayer.promise_utils import createDoneTask, createTask
from pyflayer.vec3 import Vec3


def _noop(err=None):
    if err:
        raise err


def inject(bot, options=None):
    state = {
        'swingInterval': None,
        'waitTimeout': None,
        'diggingTask': createDoneTask(),
    }

    bot.targetDigBlock = None
    bot.targetDigFace = None
    bot.lastDigTime = None
    bot.stopDigging = _noop

    async def dig(block, forceLook=True, digFace=None):
        if block is None:
            raise Exception('dig was called with an undefined or null block')

        if not digFace or callable(digFace):
            digFace = 'auto'

        waitTime = bot.digTime(block)
        if waitTime == math.inf:
            raise Exception(f'dig time for {getattr(block, "name", block)} is Infinity')

        bot.targetDigFace = 1  # Default (top)

        if forceLook != 'ignore':
            if isinstance(digFace, Vec3) and (digFace.x or digFace.y or digFace.z):
                # Determine the block face the bot should mine
                if digFace.x:
                    bot.targetDigFace = BlockFaces.EAST if digFace.x > 0 else BlockFaces.WEST
                elif digFace.y:
                    bot.targetDigFace = BlockFaces.TOP if digFace.y > 0 else BlockFaces.BOTTOM
                elif digFace.z:
                    bot.targetDigFace = BlockFaces.SOUTH if digFace.z > 0 else BlockFaces.NORTH
                await bot.lookAt(
                    block.position.offset(0.5, 0.5, 0.5).offset(digFace.x * 0.5, digFace.y * 0.5, digFace.z * 0.5),
                    forceLook)
            elif digFace == 'raycast':
                # Check faces that could be seen from the current position. If the delta is
                # smaller than 0.5 the bot most likely can't see the face (block is 1 thick).
                # This could be false for blocks with a smaller bounding box than 1x1x1.
                dx = bot.entity.position.x - (block.position.x + 0.5)
                dy = bot.entity.position.y + bot.entity.eyeHeight - (block.position.y + 0.5)
                dz = bot.entity.position.z - (block.position.z + 0.5)
                # Check y first then x and z
                visibleFaces = {
                    'y': _sign(dy) if abs(dy) > 0.5 else 0,
                    'x': _sign(dx) if abs(dx) > 0.5 else 0,
                    'z': _sign(dz) if abs(dz) > 0.5 else 0,
                }
                validFaces = []
                closerBlocks = []
                for axis, v in visibleFaces.items():
                    if not v:
                        continue  # skip; this face is not visible
                    # target position on the target block face -> 0.5 + (current face) * 0.5
                    targetPos = block.position.offset(
                        0.5 + (v * 0.5 if axis == 'x' else 0),
                        0.5 + (v * 0.5 if axis == 'y' else 0),
                        0.5 + (v * 0.5 if axis == 'z' else 0))
                    startPos = bot.entity.position.offset(0, bot.entity.eyeHeight, 0)
                    rayBlock = bot.world.raycast(startPos, targetPos.clone().subtract(startPos).normalize(), 5)
                    if rayBlock:
                        if startPos.distanceTo(rayBlock.intersect) < startPos.distanceTo(targetPos):
                            # Block is closer than the raycasted block. Keep looking: if the
                            # distance is ever less, we did not intersect the block we wanted.
                            closerBlocks.append(rayBlock)
                            continue
                        rayPos = rayBlock.position
                        if (rayPos.x == block.position.x and rayPos.y == block.position.y
                                and rayPos.z == block.position.z):
                            validFaces.append({'face': rayBlock.face, 'targetPos': rayBlock.intersect})

                if validFaces:
                    # Choose closest valid face
                    closest = None
                    distSqrt = 999
                    eyePos = bot.entity.position.offset(0, bot.entity.eyeHeight, 0)
                    for vf in validFaces:
                        tPos = vf['targetPos']
                        cDist = Vec3(tPos.x, tPos.y, tPos.z).distanceSquared(eyePos)
                        if distSqrt > cDist:
                            closest = vf
                            distSqrt = cDist
                    await bot.lookAt(closest['targetPos'], forceLook)
                    bot.targetDigFace = closest['face']
                elif not closerBlocks and len(block.shapes) == 0:
                    # no other blocks detected and the block has no shapes -- it's replaceable
                    # (like tall grass) so we can just dig it.
                    # TODO: do AABB + ray intercept check to this position for digFace.
                    await bot.lookAt(block.position.offset(0.5, 0.5, 0.5), forceLook)
                else:
                    raise Exception('Block not in view')  # Block is obstructed
            else:
                await bot.lookAt(block.position.offset(0.5, 0.5, 0.5), forceLook)

        # In vanilla the client cancels digging the current block once another block is at
        # the crosshair.
        # TODO: don't wait until lookAt is at middle of the block, but at the edge of it.
        if bot.targetDigBlock:
            bot.stopDigging()

        state['diggingTask'] = createTask()

        def finishDigging():
            clearInterval(state['swingInterval'])
            clearTimeout(state['waitTimeout'])
            state['swingInterval'] = None
            state['waitTimeout'] = None
            if bot.targetDigBlock:
                bot._client.write('block_dig', {
                    'status': 2,  # finish digging
                    'location': bot.targetDigBlock.position,
                    'face': bot.targetDigFace,  # always the same as the start face
                })
            bot.targetDigBlock = None
            bot.targetDigFace = None
            bot.lastDigTime = time.time()
            bot._updateBlockState(block.position, 0)

        bot._client.write('block_dig', {
            'status': 0,  # start digging
            'location': block.position,
            'face': bot.targetDigFace,  # default face is 1 (top)
        })
        state['waitTimeout'] = setTimeout(finishDigging, waitTime)
        bot.targetDigBlock = block
        bot.swingArm()

        state['swingInterval'] = setInterval(lambda: bot.swingArm(), 350)

        eventName = f'blockUpdate:{block.position}'
        currentBlock = block

        def onBlockUpdate(oldBlock, newBlock, *_):
            # vanilla server never actually interrupts digging, but some servers send a block
            # update when you start digging, so ignore block updates that aren't air.
            # All block update listeners receive (None, None) when the world is unloaded.
            if newBlock is not None and newBlock.type != 0:
                return
            bot.removeListener(eventName, onBlockUpdate)
            clearInterval(state['swingInterval'])
            clearTimeout(state['waitTimeout'])
            state['swingInterval'] = None
            state['waitTimeout'] = None
            bot.targetDigBlock = None
            bot.targetDigFace = None
            bot.lastDigTime = time.time()
            bot.emit('diggingCompleted', newBlock)
            state['diggingTask'].finish(None)
        bot.on(eventName, onBlockUpdate)

        def stopDigging():
            if not bot.targetDigBlock:
                return

            # Replicate the odd vanilla cancellation face value. When cancellation is
            # because of a new dig request on another block, it's the new dig start face.
            # In all other cases it's 0.
            stoppedBecauseOfNewDigRequest = not currentBlock.position.equals(bot.targetDigBlock.position)
            cancellationDiggingFace = bot.targetDigFace if not stoppedBecauseOfNewDigRequest else 0

            bot.removeListener(eventName, onBlockUpdate)
            clearInterval(state['swingInterval'])
            clearTimeout(state['waitTimeout'])
            state['swingInterval'] = None
            state['waitTimeout'] = None
            bot._client.write('block_dig', {
                'status': 1,  # cancel digging
                'location': bot.targetDigBlock.position,
                'face': cancellationDiggingFace,
            })
            abortedBlock = bot.targetDigBlock
            bot.targetDigBlock = None
            bot.targetDigFace = None
            bot.lastDigTime = time.time()
            bot.emit('diggingAborted', abortedBlock)
            bot.stopDigging = _noop
            state['diggingTask'].cancel(Exception('Digging aborted'))
        bot.stopDigging = stopDigging

        await state['diggingTask'].promise
    bot.dig = dig

    def _on_death(*_):
        try:
            bot.removeAllListeners('diggingAborted')
            bot.removeAllListeners('diggingCompleted')
            bot.stopDigging()
        except Exception:
            pass
    bot.on('death', _on_death)

    def canDigBlock(block):
        return bool(
            block and block.diggable
            and block.position.offset(0.5, 0.5, 0.5).distanceTo(bot.entity.position.offset(0, 1.65, 0)) <= 5.1)
    bot.canDigBlock = canDigBlock

    def digTime(block):
        type = None
        enchantments = []

        # Retrieve currently held item ID and active enchantments from heldItem
        currentlyHeldItem = bot.heldItem
        if currentlyHeldItem:
            type = currentlyHeldItem.type
            enchantments = currentlyHeldItem.enchants

        # Append helmet enchantments (Aqua Affinity actually affects dig speed)
        headEquipmentSlot = bot.getEquipmentDestSlot('head')
        headEquippedItem = bot.inventory.slots[headEquipmentSlot]
        if headEquippedItem:
            enchantments = enchantments + headEquippedItem.enchants

        creative = bot.game.get('gameMode') == 'creative'
        eyeBlock = bot._getBlockAtEyeLevel()
        return block.digTime(
            type, creative,
            bool(eyeBlock) and eyeBlock.name in ('water', 'flowing_water'),
            not bot.entity.onGround, enchantments, bot.entity.effects)
    bot.digTime = digTime

    bot._getBlockAtEyeLevel = lambda: (
        bot.blockAt(bot.entity.position.offset(0, bot.entity.eyeHeight, 0)) if bot.entity.position else None)
    bot.canDigBlock = canDigBlock


def _sign(x):
    return (x > 0) - (x < 0)
