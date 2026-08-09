# Ported from mineflayer/lib/plugins/simple_inventory.js
QUICK_BAR_COUNT = 9
QUICK_BAR_START = 36


def inject(bot, options=None):
    state = {'nextQuickBarSlot': 0}

    armorSlots = {'head': 5, 'torso': 6, 'legs': 7, 'feet': 8}
    if not bot.supportFeature('doesntHaveOffHandSlot'):
        armorSlots['off-hand'] = 45

    async def tossStack(item):
        assert item
        await bot.clickWindow(item.slot, 0, 0)
        await bot.clickWindow(-999, 0, 0)
        bot.closeWindow(bot.currentWindow or bot.inventory)
    bot.tossStack = tossStack

    async def toss(itemType, metadata=None, count=None):
        window = bot.currentWindow or bot.inventory
        await bot.transfer({
            'window': window, 'itemType': itemType, 'metadata': metadata, 'count': count,
            'sourceStart': window.inventoryStart, 'sourceEnd': window.inventoryEnd, 'destStart': -999,
        })
    bot.toss = toss

    def getDestSlot(destination):
        if destination == 'hand':
            # JS: `QUICK_BAR_START + bot.quickBarSlot` coerces a null quickBarSlot to 0
            # rather than throwing.
            return QUICK_BAR_START + (0 if bot.quickBarSlot is None else bot.quickBarSlot)
        destSlot = armorSlots.get(destination)
        assert destSlot is not None, f'invalid destination: {destination}'
        return destSlot
    bot.getEquipmentDestSlot = getDestSlot

    def setQuickBarSlot(slot):
        assert slot >= 0
        assert slot < 9
        if bot.quickBarSlot == slot:
            return
        bot.quickBarSlot = slot
        bot._client.write('held_item_slot', {'slotId': slot})
        bot.updateHeldItem()
    bot.setQuickBarSlot = setQuickBarSlot

    async def equipEmpty():
        for i in range(QUICK_BAR_COUNT):
            if not bot.inventory.slots[QUICK_BAR_START + i]:
                setQuickBarSlot(i)
                return
        slot = bot.inventory.firstEmptyInventorySlot()
        if not slot:
            await bot.tossStack(bot.heldItem)
            return
        equipSlot = QUICK_BAR_START + (0 if bot.quickBarSlot is None else bot.quickBarSlot)
        await bot.clickWindow(equipSlot, 0, 0)
        await bot.clickWindow(slot, 0, 0)
        if bot.inventory.selectedItem:
            await bot.clickWindow(-999, 0, 0)

    async def disrobe(destination):
        assert bot.currentWindow is None
        destSlot = getDestSlot(destination)
        await bot.putAway(destSlot)

    async def unequip(destination):
        if destination == 'hand':
            await equipEmpty()
        else:
            await disrobe(destination)
    bot.unequip = unequip

    async def equip(item, destination=None):
        if isinstance(item, int):
            item = bot.inventory.findInventoryItem(item)
        if item is None or not hasattr(item, 'slot'):
            raise Exception('Invalid item object in equip (item is None or not an item object)')
        if not destination:
            destination = 'hand'
        sourceSlot = item.slot
        destSlot = getDestSlot(destination)

        if sourceSlot == destSlot:
            return  # don't need to do anything

        if destination != 'hand':
            await bot.moveSlotItem(sourceSlot, destSlot)
            return

        if (QUICK_BAR_START <= destSlot < QUICK_BAR_START + QUICK_BAR_COUNT
                and QUICK_BAR_START <= sourceSlot < QUICK_BAR_START + QUICK_BAR_COUNT):
            # all we have to do is change the quick bar selection
            bot.setQuickBarSlot(sourceSlot - QUICK_BAR_START)
            return

        # find an empty slot on the quick bar to put the source item in
        destSlot = bot.inventory.firstEmptySlotRange(QUICK_BAR_START, QUICK_BAR_START + QUICK_BAR_COUNT)
        if destSlot is None:
            # LRU cache for the quick bar items
            destSlot = QUICK_BAR_START + state['nextQuickBarSlot']
            state['nextQuickBarSlot'] = (state['nextQuickBarSlot'] + 1) % QUICK_BAR_COUNT
        setQuickBarSlot(destSlot - QUICK_BAR_START)
        await bot.moveSlotItem(sourceSlot, destSlot)
    bot.equip = equip

    def leftMouse(slot):
        return bot.clickWindow(slot, 0, 0)

    def rightMouse(slot):
        return bot.clickWindow(slot, 1, 0)

    bot.simpleClick = {'leftMouse': leftMouse, 'rightMouse': rightMouse}

    # constants
    bot.QUICK_BAR_START = QUICK_BAR_START
