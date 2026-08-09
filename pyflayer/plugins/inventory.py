# Ported from mineflayer/lib/plugins/inventory.js
import json
import time

from pyflayer.conversions import toNotchianPitch, toNotchianYaw
from pyflayer.promise_utils import createDoneTask, createTask, once, sleep, withTimeout
from pyflayer.vec3 import Vec3

# ms to wait before clicking on a tool so the server can send the new damage information
DIG_CLICK_TIMEOUT = 500
# ms to wait for the server to respond with consume completion (eat time is 1.61s;
# padded for latency/low tps -- see https://minecraft.wiki/w/Food#Usage)
CONSUME_TIMEOUT = 2500
# ms to wait for the server to respond to a window click transaction
WINDOW_TIMEOUT = 5000

ALWAYS_CONSUMABLES = ['potion', 'milk_bucket', 'enchanted_golden_apple', 'golden_apple']


def inject(bot, options=None):
    options = options or {}
    from pyflayer.prismarine import item as item_mod
    from pyflayer.prismarine import windows as windows_mod

    Item = item_mod.loader(bot.registry)
    windows = windows_mod.loader(bot.version)

    state = {
        'eatingTask': createDoneTask(),
        'sequence': 0,
        'nextActionNumber': 0,  # < 1.17
        'stateId': -1,
        'windowItems': None,
    }
    windowClickQueue = []

    if bot.supportFeature('stateIdUsed'):
        def _stateid_listener(packet, *_):
            state['stateId'] = packet['stateId']
        bot._client.on('window_items', _stateid_listener)
        bot._client.on('set_slot', _stateid_listener)

    bot.quickBarSlot = None  # 0-8, None = uninitialized
    bot.inventory = windows.createWindow(0, 'minecraft:inventory', 'Inventory')
    bot.currentWindow = None
    bot.usingHeldItem = False

    def _get_heldItem(self):
        # JS: bot.QUICK_BAR_START + bot.quickBarSlot -- before the first held_item_slot
        # packet, quickBarSlot is None (JS null), and `number + null` coerces null to 0
        # rather than throwing. Preserve that quirk instead of raising TypeError.
        slot = bot.quickBarSlot
        return bot.inventory.slots[bot.QUICK_BAR_START + (0 if slot is None else slot)]
    type(bot).heldItem = property(_get_heldItem)

    def _on_spawn(*_):
        if bot.supportFeature('doesntHaveOffHandSlot'):
            def _get_equipment(self):
                return [bot.heldItem, bot.inventory.slots[8], bot.inventory.slots[7],
                       bot.inventory.slots[6], bot.inventory.slots[5]]
        else:
            def _get_equipment(self):
                return [bot.heldItem, bot.inventory.slots[45], bot.inventory.slots[8],
                       bot.inventory.slots[7], bot.inventory.slots[6], bot.inventory.slots[5]]
        # JS defines this getter on the instance. Python properties have to live on
        # a type, and bot.entity shares its class with every other entity, so give
        # it a throwaway subclass of its own and hang the property there.
        entity = bot.entity
        leaf = type(f'{type(entity).__name__}Self', (type(entity),), {})
        entity.__class__ = leaf
        leaf.equipment = property(_get_equipment)
    bot.on('spawn', _on_spawn)

    def _on_entity_status(packet, *_):
        if (packet['entityId'] == bot.entity.id and packet['entityStatus'] == 9
                and not state['eatingTask'].done):
            state['eatingTask'].finish(None)
        bot.usingHeldItem = False
    bot._client.on('entity_status', _on_entity_status)

    previousHeldItem = [None]

    def _on_held_item_changed(heldItem, *_):
        prev = previousHeldItem[0]
        if (heldItem is not None and prev is not None
                and heldItem.type == prev.type and heldItem.count == prev.count):
            previousHeldItem[0] = heldItem
            return
        if heldItem is None and prev is None:
            previousHeldItem[0] = heldItem
            return
        if not state['eatingTask'].done:
            state['eatingTask'].finish(None)
        bot.usingHeldItem = False
        previousHeldItem[0] = heldItem
    bot.on('heldItemChanged', _on_held_item_changed)

    def _on_set_cooldown(packet, *_):
        if bot.heldItem and bot.heldItem.type != packet['itemID']:
            return
        if not state['eatingTask'].done:
            state['eatingTask'].finish(None)
        bot.usingHeldItem = False
    bot._client.on('set_cooldown', _on_set_cooldown)

    async def consume():
        if not state['eatingTask'].done:
            state['eatingTask'].cancel(Exception('Consuming cancelled due to calling bot.consume() again'))

        if (bot.game.get('gameMode') != 'creative' and bot.heldItem.name not in ALWAYS_CONSUMABLES
                and bot.food == 20):
            raise Exception('Food is full')

        state['eatingTask'] = createTask()
        activateItem()
        await withTimeout(state['eatingTask'].promise, CONSUME_TIMEOUT)
    bot.consume = consume

    def activateItem(offHand=False):
        bot.usingHeldItem = True
        state['sequence'] += 1

        if bot.supportFeature('useItemWithBlockPlace'):
            bot._client.write('block_place', {
                'location': Vec3(-1, 255, -1), 'direction': -1,
                'heldItem': Item.toNotch(bot.heldItem),
                'cursorX': -1, 'cursorY': -1, 'cursorZ': -1,
            })
        elif bot.supportFeature('useItemWithOwnPacket'):
            bot._client.write('use_item', {
                'hand': 1 if offHand else 0, 'sequence': state['sequence'],
                'rotation': {'x': toNotchianYaw(bot.entity.yaw), 'y': toNotchianPitch(bot.entity.pitch)},
            })
    bot.activateItem = activateItem

    def deactivateItem():
        body = {'status': 5, 'location': Vec3(0, 0, 0), 'face': 5}
        if bot.supportFeature('useItemWithOwnPacket'):
            body['face'] = 0
            body['sequence'] = 0
        bot._client.write('block_dig', body)
        bot.usingHeldItem = False
    bot.deactivateItem = deactivateItem

    async def tossLeftover(window):
        if window.selectedItem:
            await clickWindow(-999, 0, 0)

    async def putSelectedItemRange(start, end, window, slot):
        # put the selected item back into the slot range in window; try to join stacks first
        while window.selectedItem:
            item = window.findItemRange(start, end, window.selectedItem.type,
                                        window.selectedItem.metadata, True, window.selectedItem.nbt)
            if item and item.stackSize != item.count:  # something to join with
                await clickWindow(item.slot, 0, 0)
            else:  # nothing to join with
                emptySlot = window.firstEmptySlotRange(start, end)
                if emptySlot is None:  # no room left
                    if slot is None:  # no room => drop it
                        await tossLeftover(window)
                    else:  # if there is still some leftover and slot is not None, click slot
                        await clickWindow(slot, 0, 0)
                        await tossLeftover(window)
                else:
                    await clickWindow(emptySlot, 0, 0)
    bot.putSelectedItemRange = putSelectedItemRange

    def vectorToDirection(v):
        if v.y < 0:
            return 0
        elif v.y > 0:
            return 1
        elif v.z < 0:
            return 2
        elif v.z > 0:
            return 3
        elif v.x < 0:
            return 4
        elif v.x > 0:
            return 5
        raise AssertionError(f'invalid direction vector {v}')

    async def activateBlock(block, direction=None, cursorPos=None):
        direction = direction if direction is not None else Vec3(0, 1, 0)
        directionNum = vectorToDirection(direction)  # packet needs a number
        cursorPos = cursorPos if cursorPos is not None else Vec3(0.5, 0.5, 0.5)
        # TODO: tell the server that we are not sneaking while doing this
        await bot.lookAt(block.position.offset(0.5, 0.5, 0.5), False)
        if bot.supportFeature('blockPlaceHasHeldItem'):
            bot._client.write('block_place', {
                'location': block.position, 'direction': directionNum,
                'heldItem': Item.toNotch(bot.heldItem),
                'cursorX': cursorPos.scaled(16).x, 'cursorY': cursorPos.scaled(16).y, 'cursorZ': cursorPos.scaled(16).z,
            })
        elif bot.supportFeature('blockPlaceHasHandAndIntCursor'):
            bot._client.write('block_place', {
                'location': block.position, 'direction': directionNum, 'hand': 0,
                'cursorX': cursorPos.scaled(16).x, 'cursorY': cursorPos.scaled(16).y, 'cursorZ': cursorPos.scaled(16).z,
            })
        elif bot.supportFeature('blockPlaceHasHandAndFloatCursor'):
            bot._client.write('block_place', {
                'location': block.position, 'direction': directionNum, 'hand': 0,
                'cursorX': cursorPos.x, 'cursorY': cursorPos.y, 'cursorZ': cursorPos.z,
            })
        elif bot.supportFeature('blockPlaceHasInsideBlock'):
            bot._client.write('block_place', {
                'location': block.position, 'direction': directionNum, 'hand': 0,
                'cursorX': cursorPos.x, 'cursorY': cursorPos.y, 'cursorZ': cursorPos.z,
                'insideBlock': False, 'sequence': 0, 'worldBorderHit': False,
            })
        bot.swingArm()
    bot.activateBlock = activateBlock

    async def activateEntity(entity):
        await bot.lookAt(entity.position.offset(0, 1, 0), False)
        bot._client.write('use_entity', {'target': entity.id, 'mouse': 0, 'sneaking': False, 'hand': 0})
    bot.activateEntity = activateEntity

    async def activateEntityAt(entity, position):
        await bot.lookAt(position, False)
        bot._client.write('use_entity', {
            'target': entity.id, 'mouse': 2, 'sneaking': False, 'hand': 0,
            'x': position.x - entity.position.x, 'y': position.y - entity.position.y,
            'z': position.z - entity.position.z,
        })
    bot.activateEntityAt = activateEntityAt

    async def transfer(options):
        window = options.get('window') or bot.currentWindow or bot.inventory
        itemType = options.get('itemType')
        metadata = options.get('metadata')
        nbt = options.get('nbt')
        count = 1 if options.get('count') is None else options['count']
        firstSourceSlot = [None]

        sourceStart = options['sourceStart']
        destStart = options['destStart']
        assert sourceStart is not None
        assert destStart is not None
        sourceEnd = sourceStart + 1 if options.get('sourceEnd') is None else options['sourceEnd']
        destEnd = destStart + 1 if options.get('destEnd') is None else options['destEnd']

        async def clickDest():
            nonlocal count
            assert window.selectedItem.type is not None
            assert window.selectedItem.metadata is not None
            destItem = None
            if destStart == -999:
                destSlot = -999
            else:
                destItem = window.findItemRange(destStart, destEnd, window.selectedItem.type,
                                                window.selectedItem.metadata, True, nbt)
                destSlot = destItem.slot if destItem else window.firstEmptySlotRange(destStart, destEnd)
                if destSlot is None:
                    raise Exception('destination full')

            destSlotCount = destItem.count if (destItem and destItem.count) else 0
            movedItems = min(window.selectedItem.stackSize - destSlotCount, window.selectedItem.count)
            if movedItems <= count:
                await clickWindow(destSlot, 0, 0)
                count -= movedItems
                await transferOne()
            else:
                await clickWindow(destSlot, 1, 0)
                count -= 1
                await transferOne()

        async def transferOne():
            nonlocal count
            if count == 0:
                await putSelectedItemRange(sourceStart, sourceEnd, window, firstSourceSlot[0])
                return
            if (not window.selectedItem or window.selectedItem.type != itemType
                    or (metadata is not None and window.selectedItem.metadata != metadata)
                    or (nbt is not None and window.selectedItem.nbt != nbt)):
                sourceItem = window.findItemRange(sourceStart, sourceEnd, itemType, metadata, False, nbt)
                mcDataEntry = next((x for x in (bot.registry.itemsArray or []) if x['id'] == itemType), None)
                assert mcDataEntry, 'Invalid itemType'
                if not sourceItem:
                    raise Exception(f"Can't find {mcDataEntry['name']} in slots "
                                   f"[{sourceStart} - {sourceEnd}], (item id: {itemType})")
                if firstSourceSlot[0] is None:
                    firstSourceSlot[0] = sourceItem.slot
                await clickWindow(sourceItem.slot, 0, 0)
            await clickDest()

        await transferOne()
    bot.transfer = transfer

    def extendWindow(window):
        def _close():
            closeWindow(window)
            window.emit('close')
        window.close = _close

        async def _withdraw(itemType, metadata=None, count=None, nbt=None):
            if bot.inventory.emptySlotCount() == 0:
                raise Exception('Unable to withdraw, Bot inventory is full.')
            await transfer({
                'window': window, 'itemType': itemType, 'metadata': metadata, 'count': count, 'nbt': nbt,
                'sourceStart': 0, 'sourceEnd': window.inventoryStart,
                'destStart': window.inventoryStart, 'destEnd': window.inventoryEnd,
            })
        window.withdraw = _withdraw

        async def _deposit(itemType, metadata=None, count=None, nbt=None):
            await transfer({
                'window': window, 'itemType': itemType, 'metadata': metadata, 'count': count, 'nbt': nbt,
                'sourceStart': window.inventoryStart, 'sourceEnd': window.inventoryEnd,
                'destStart': 0, 'destEnd': window.inventoryStart,
            })
        window.deposit = _deposit

    async def openBlock(block, direction=None, cursorPos=None):
        import asyncio
        asyncio.ensure_future(bot.activateBlock(block, direction, cursorPos))
        window, = await once(bot, 'windowOpen')
        extendWindow(window)
        return window
    bot.openBlock = openBlock

    async def openEntity(entity):
        import asyncio
        asyncio.ensure_future(bot.activateEntity(entity))
        window, = await once(bot, 'windowOpen')
        extendWindow(window)
        return window
    bot.openEntity = openEntity

    def createActionNumber():
        state['nextActionNumber'] = 1 if state['nextActionNumber'] == 32767 else state['nextActionNumber'] + 1
        return state['nextActionNumber']

    def updateHeldItem():
        bot.emit('heldItemChanged', bot.heldItem)
    bot.updateHeldItem = updateHeldItem

    def copyInventory(window):
        slotOffset = window.inventoryStart - bot.inventory.inventoryStart
        for i in range(window.inventoryStart, window.inventoryEnd):
            item = window.slots[i]
            slot = i - slotOffset
            if item:
                item.slot = slot
            if not Item.equal(bot.inventory.slots[slot], item, True):
                bot.inventory.updateSlot(slot, item)

    def closeWindow(window):
        bot._client.write('close_window', {'windowId': window.id})
        copyInventory(window)
        bot.currentWindow = None
        bot.emit('windowClose', window)
    bot.closeWindow = closeWindow

    def tradeMatch(limitItem, targetItem):
        return (targetItem is not None and limitItem is not None
                and targetItem.type == limitItem.type and targetItem.count >= limitItem.count)

    def expectTradeUpdate(window):
        trade = window.selectedTrade
        hasItem = bool(window.slots[2])
        if hasItem != tradeMatch(trade.inputItem1, window.slots[0]):
            if trade.hasItem2:
                return hasItem != tradeMatch(trade.inputItem2, window.slots[1])
            return True
        return False

    async def waitForWindowUpdate(window, slot):
        if window.type == 'minecraft:inventory':
            if 1 <= slot <= 4:
                await once(bot.inventory, 'updateSlot:0')
        elif window.type == 'minecraft:crafting':
            if 1 <= slot <= 9:
                await once(bot.currentWindow, 'updateSlot:0')
        elif window.type == 'minecraft:merchant':
            import asyncio
            toUpdate = []
            if slot <= 1 and not window.selectedTrade.tradeDisabled and expectTradeUpdate(window):
                toUpdate.append(once(bot.currentWindow, 'updateSlot:2'))
            if slot == 2:
                for item in bot.currentWindow.containerItems():
                    toUpdate.append(once(bot.currentWindow, f'updateSlot:{item.slot}'))
            if toUpdate:
                await asyncio.gather(*toUpdate)
            if slot == 2 and not window.selectedTrade.tradeDisabled and expectTradeUpdate(window):
                await once(bot.currentWindow, 'updateSlot:2')

    def confirmTransaction(windowId, actionId, accepted):
        # drop the queue entries for all the clicks that the server did not send
        # transaction packets for. Also reject transactions that aren't sent from pyflayer.
        click = windowClickQueue[0] if windowClickQueue else None
        if click is None or not any(c['id'] == actionId for c in windowClickQueue):
            # mimic vanilla client and send a rejection for faulty transaction packets
            bot._client.write('transaction', {'windowId': windowId, 'action': actionId, 'accepted': True})
            return
        click = windowClickQueue.pop(0)
        assert click['id'] <= actionId
        while actionId > click['id']:
            onAccepted(click)
            click = windowClickQueue.pop(0)
        assert click

        if accepted:
            onAccepted(click)
        else:
            onRejected(click)
        updateHeldItem()

    def onAccepted(click):
        window = bot.inventory if click['windowId'] == 0 else bot.currentWindow
        if not window or window.id != click['windowId']:
            return
        window.acceptClick(click)
        bot.emit(f"confirmTransaction{click['id']}", True)

    def onRejected(click):
        bot._client.write('transaction', {'windowId': click['windowId'], 'action': click['id'], 'accepted': True})
        bot.emit(f"confirmTransaction{click['id']}", False)

    def getChangedSlots(oldSlots, newSlots):
        assert len(oldSlots) == len(newSlots)
        return [i for i in range(len(newSlots)) if not Item.equal(oldSlots[i], newSlots[i])]

    def _toHashedSlotSafe(item):
        # HashedSlot (window_click changedSlots/cursorItem, 1.20.5+) wants
        # {type, hash} per component, and we don't implement Mojang's component
        # hash, so toNotch()'s raw payload won't serialize. Sending empty
        # component lists is the valid way to say "no diff data". Older item
        # shapes have nothing to strip.
        notch = Item.toNotch(item)
        if notch.get('components'):
            notch = dict(notch, components=[], removeComponents=[],
                        addedComponentCount=0, removedComponentCount=0)
        return notch

    async def clickWindow(slot, mouseButton, mode):
        # if you click on the quick bar and have dug recently, wait a bit
        if slot >= bot.QUICK_BAR_START and getattr(bot, 'lastDigTime', None) is not None:
            while True:
                timeSinceLastDig = (time.time() - bot.lastDigTime) * 1000
                if timeSinceLastDig >= DIG_CLICK_TIMEOUT:
                    break
                await sleep(DIG_CLICK_TIMEOUT - timeSinceLastDig)

        window = bot.currentWindow or bot.inventory
        assert 0 <= mode <= 6
        actionId = createActionNumber()

        click = {
            'slot': slot, 'mouseButton': mouseButton, 'mode': mode, 'id': actionId,
            'windowId': window.id, 'item': None if slot == -999 else window.slots[slot],
        }

        changedSlots = None
        if bot.supportFeature('transactionPacketExists'):
            windowClickQueue.append(click)
        else:
            if click['mode'] in (0, 3, 4):  # clicks that return changedSlots
                changedSlots = window.acceptClick(click)
            else:
                oldSlots = json.loads(json.dumps([_slot_to_json(s) for s in window.slots]))
                window.acceptClick(click)
                changedSlots = getChangedSlots(oldSlots, [_slot_to_json(s) for s in window.slots])
            changedSlots = [{'location': slot_idx, 'item': _toHashedSlotSafe(window.slots[slot_idx])}
                            for slot_idx in changedSlots]

        # WHEN ADDING SUPPORT FOR OTHER CLICKS, MAKE SURE TO CHANGE changedSlots TO SUPPORT THEM
        if bot.supportFeature('stateIdUsed'):  # 1.17.1+
            bot._client.write('window_click', {
                'windowId': window.id, 'stateId': state['stateId'], 'slot': slot, 'mouseButton': mouseButton,
                'mode': mode, 'changedSlots': changedSlots, 'cursorItem': _toHashedSlotSafe(window.selectedItem),
            })
        elif bot.supportFeature('actionIdUsed'):  # <= 1.16.5
            bot._client.write('window_click', {
                'windowId': window.id, 'slot': slot, 'mouseButton': mouseButton, 'action': actionId, 'mode': mode,
                'item': Item.toNotch(None if mode in (2, 4) else click['item']),
            })
        else:  # 1.17
            bot._client.write('window_click', {
                'windowId': window.id, 'slot': slot, 'mouseButton': mouseButton, 'mode': mode,
                'changedSlots': changedSlots, 'cursorItem': _toHashedSlotSafe(window.selectedItem),
            })

        if bot.supportFeature('transactionPacketExists'):
            response = once(bot, f'confirmTransaction{actionId}')
            if not window.transactionRequiresConfirmation(click):
                confirmTransaction(window.id, actionId, True)
            try:
                result = await withTimeout(response, WINDOW_TIMEOUT)
            except Exception:
                raise Exception(
                    f"Server didn't respond to transaction for clicking on slot {slot} "
                    f"on window with id {getattr(window, 'id', None)}.")
            success = result[0]
            if not success:
                raise Exception(
                    f"Server rejected transaction for clicking on slot {slot}, "
                    f"on window with id {getattr(window, 'id', None)}.")
        else:
            await waitForWindowUpdate(window, slot)
    bot.clickWindow = clickWindow

    async def putAway(slot):
        window = bot.currentWindow or bot.inventory
        promisePutAway = once(window, f'updateSlot:{slot}')
        await clickWindow(slot, 0, 0)
        start = window.inventoryStart
        end = window.inventoryEnd
        await putSelectedItemRange(start, end, window, None)
        await promisePutAway
    bot.putAway = putAway

    async def moveSlotItem(sourceSlot, destSlot):
        await clickWindow(sourceSlot, 0, 0)
        await clickWindow(destSlot, 0, 0)
        # if we're holding an item, put it back where the source item was. Otherwise done.
        updateHeldItem()
        if bot.inventory.selectedItem:
            await clickWindow(sourceSlot, 0, 0)
    bot.moveSlotItem = moveSlotItem

    def _on_transaction(packet, *_):
        confirmTransaction(packet['windowId'], packet['action'], packet['accepted'])
    bot._client.on('transaction', _on_transaction)

    def _on_held_item_slot(packet, *_):
        bot.setQuickBarSlot(packet['slot'])
    bot._client.on('held_item_slot', _on_held_item_slot)

    def prepareWindow(window):
        wi = state['windowItems']
        if not wi or window.id != wi['windowId']:
            # don't emit windowOpen until we have the slot data
            def _on_items(*_):
                extendWindow(window)
                bot.emit('windowOpen', window)
            bot.once(f'setWindowItems:{window.id}', _on_items)
        else:
            for i, raw in enumerate(wi['items']):
                item = Item.fromNotch(raw)
                window.updateSlot(i, item)
            updateHeldItem()
            extendWindow(window)
            bot.emit('windowOpen', window)

    def _on_open_window(packet, *_):
        bot.currentWindow = windows.createWindow(
            packet['windowId'], packet['inventoryType'], packet['windowTitle'], packet.get('slotCount'))
        prepareWindow(bot.currentWindow)
    bot._client.on('open_window', _on_open_window)

    def _on_open_horse_window(packet, *_):
        bot.currentWindow = windows.createWindow(packet['windowId'], 'HorseWindow', 'Horse', packet['nbSlots'])
        prepareWindow(bot.currentWindow)
    bot._client.on('open_horse_window', _on_open_horse_window)

    def _on_close_window(packet, *_):
        oldWindow = bot.currentWindow
        bot.currentWindow = None
        bot.emit('windowClose', oldWindow)
    bot._client.on('close_window', _on_close_window)

    def _on_login(*_):
        # close window when switching subserver
        oldWindow = bot.currentWindow
        if not oldWindow:
            return
        bot.currentWindow = None
        bot.emit('windowClose', oldWindow)
    bot._client.on('login', _on_login)

    def _setSlot(slotId, newItem, window=None):
        window = window if window is not None else bot.inventory
        oldItem = window.slots[slotId]
        window.updateSlot(slotId, newItem)
        updateHeldItem()
        bot.emit(f'setSlot:{window.id}', oldItem, newItem)
    bot._setSlot = _setSlot

    def _on_set_slot(packet, *_):
        window = bot.inventory if packet['windowId'] == 0 else bot.currentWindow
        if not window or window.id != packet['windowId']:
            return
        newItem = Item.fromNotch(packet['item'])
        bot._setSlot(packet['slot'], newItem, window)
    bot._client.on('set_slot', _on_set_slot)

    # 1.21.9+ uses set_player_inventory for server-initiated inventory changes
    # (e.g. console /give) instead of set_slot
    def _on_set_player_inventory(packet, *_):
        newItem = Item.fromNotch(packet['contents'])
        bot._setSlot(packet['slotId'], newItem)
    bot._client.on('set_player_inventory', _on_set_player_inventory)

    def _on_inventory_update_slot(index, *_):
        if bot.quickBarSlot is not None and index == bot.quickBarSlot + bot.inventory.hotbarStart:
            bot.emit('heldItemChanged', bot.heldItem)
    bot.inventory.on('updateSlot', _on_inventory_update_slot)

    def _on_window_items(packet, *_):
        window = bot.inventory if packet['windowId'] == 0 else bot.currentWindow
        if not window or window.id != packet['windowId']:
            state['windowItems'] = packet
            return
        for i, raw in enumerate(packet['items']):
            item = Item.fromNotch(raw)
            window.updateSlot(i, item)
        updateHeldItem()
        bot.emit(f'setWindowItems:{window.id}')
    bot._client.on('window_items', _on_window_items)


def _slot_to_json(item):
    if item is None:
        return None
    return {'type': item.type, 'count': item.count, 'metadata': item.metadata, 'nbt': item.nbt}
