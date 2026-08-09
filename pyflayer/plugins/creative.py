# Ported from mineflayer/lib/plugins/creative.js
import asyncio
import math

from pyflayer.events import setTimeout
from pyflayer.promise_utils import once, onceWithCleanup, sleep
from pyflayer.vec3 import Vec3


def _vecMagnitude(vec):
    return math.sqrt(vec.x * vec.x + vec.y * vec.y + vec.z * vec.z)


def inject(bot, options=None):
    from pyflayer.prismarine import item as item_mod
    Item = item_mod.loader(bot.registry)

    creativeSlotsUpdates = {}

    # WARN: this method should not be called twice on the same slot before the first
    # promise succeeds
    async def setInventorySlot(slot, item, waitTimeout=400):
        assert 0 <= slot <= 44

        if Item.equal(bot.inventory.slots[slot], item, True):
            return
        if creativeSlotsUpdates.get(slot):
            raise Exception(f'Setting slot {slot} cancelled due to calling '
                           f'bot.creative.setInventorySlot({slot}, ...) again')
        creativeSlotsUpdates[slot] = True
        bot._client.write('set_creative_slot', {'slot': slot, 'item': Item.toNotch(item)})

        if bot.supportFeature('noAckOnCreateSetSlotPacket'):
            bot._setSlot(slot, item)  # no ack
            if waitTimeout == 0:
                return  # no wait
            # allow some time to see if server rejects
            future = asyncio.get_event_loop().create_future()

            def updateSlot(oldItem, newItem, *_):
                if newItem is None or item is None or newItem.itemId != item.itemId:
                    creativeSlotsUpdates[slot] = False
                    if not future.done():
                        future.set_exception(Exception('Server rejected'))
            bot.inventory.once(f'updateSlot:{slot}', updateSlot)

            def on_timeout():
                bot.inventory.off(f'updateSlot:{slot}', updateSlot)
                creativeSlotsUpdates[slot] = False
                if not future.done():
                    future.set_result(None)
            setTimeout(on_timeout, waitTimeout)
            await future
            return

        def checkCondition(oldItem, newItem):
            if item is None:
                return newItem is None
            return (newItem is not None and newItem.name == item.name
                   and newItem.count == item.count and newItem.metadata == item.metadata)
        await onceWithCleanup(bot.inventory, f'updateSlot:{slot}', timeout=5000, checkCondition=checkCondition)
        creativeSlotsUpdates[slot] = False

    async def clearInventory():
        await asyncio.gather(*(setInventorySlot(item.slot, None)
                              for item in bot.inventory.slots if item))

    def clearSlot(slotNum):
        return setInventorySlot(slotNum, None)

    normalGravityBox = {'value': None}
    flyingSpeedPerUpdate = 0.5

    def startFlying():
        if normalGravityBox['value'] is None:
            normalGravityBox['value'] = bot.physics['gravity']
        bot.physics['gravity'] = 0

    def stopFlying():
        bot.physics['gravity'] = normalGravityBox['value']

    async def flyTo(destination):
        # straight line, so make sure there's a clear path.
        # TODO: consider sending 0x13
        startFlying()

        vector = destination.minus(bot.entity.position)
        magnitude = _vecMagnitude(vector)

        while magnitude > flyingSpeedPerUpdate:
            bot.physics['gravity'] = 0
            bot.entity.velocity = Vec3(0, 0, 0)

            normalizedVector = vector.scaled(1 / magnitude)
            bot.entity.position.add(normalizedVector.scaled(flyingSpeedPerUpdate))

            await sleep(50)

            vector = destination.minus(bot.entity.position)
            magnitude = _vecMagnitude(vector)

        bot.entity.position = destination
        await once(bot, 'move', timeout=0)  # no timeout

    bot.creative = {
        'setInventorySlot': setInventorySlot,
        'flyTo': flyTo,
        'startFlying': startFlying,
        'stopFlying': stopFlying,
        'clearSlot': clearSlot,
        'clearInventory': clearInventory,
    }
