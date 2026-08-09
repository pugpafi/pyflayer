# Ported from mineflayer/lib/plugins/furnace.js
_allowedWindowTypes = ['minecraft:furnace', 'minecraft:blast_furnace', 'minecraft:smoker']


def _ticksToSeconds(ticks):
    return ticks * 0.05


def inject(bot, options=None):
    def matchWindowType(window):
        return any(window.type.startswith(t) for t in _allowedWindowTypes)

    async def openFurnace(furnaceBlock):
        furnace = await bot.openBlock(furnaceBlock)
        if not matchWindowType(furnace):
            raise Exception('This is not a furnace-like window')

        furnace.totalFuel = None
        furnace.fuel = None
        furnace.fuelSeconds = None
        furnace.totalProgress = None
        furnace.progress = None
        furnace.progressSeconds = None
        furnace.totalFuelSeconds = None
        furnace.totalProgressSeconds = None

        furnace.inputItem = lambda: furnace.slots[0]
        furnace.fuelItem = lambda: furnace.slots[1]
        furnace.outputItem = lambda: furnace.slots[2]

        def onUpdateWindowProperty(packet, *_):
            if packet['windowId'] != furnace.id:
                return

            prop = packet['property']
            if prop == 0:  # Current fuel
                furnace.fuel = 0
                furnace.fuelSeconds = 0
                if furnace.totalFuel:
                    furnace.fuel = packet['value'] / furnace.totalFuel
                    furnace.fuelSeconds = furnace.fuel * furnace.totalFuelSeconds
            elif prop == 1:  # Total fuel
                furnace.totalFuel = packet['value']
                furnace.totalFuelSeconds = _ticksToSeconds(furnace.totalFuel)
            elif prop == 2:  # Current progress
                furnace.progress = 0
                furnace.progressSeconds = 0
                if furnace.totalProgress:
                    furnace.progress = packet['value'] / furnace.totalProgress
                    furnace.progressSeconds = furnace.totalProgressSeconds - (furnace.progress * furnace.totalProgressSeconds)
            elif prop == 3:  # Total progress
                furnace.totalProgress = packet['value']
                furnace.totalProgressSeconds = _ticksToSeconds(furnace.totalProgress)

            furnace.emit('update')

        bot._client.on('craft_progress_bar', onUpdateWindowProperty)

        def _on_close(*_):
            bot._client.removeListener('craft_progress_bar', onUpdateWindowProperty)
        furnace.once('close', _on_close)

        async def takeSomething(item):
            assert item
            await bot.putAway(item.slot)
            return item

        async def takeInput():
            return await takeSomething(furnace.inputItem())
        furnace.takeInput = takeInput

        async def takeFuel():
            return await takeSomething(furnace.fuelItem())
        furnace.takeFuel = takeFuel

        async def takeOutput():
            return await takeSomething(furnace.outputItem())
        furnace.takeOutput = takeOutput

        async def putSomething(destSlot, itemType, metadata, count):
            await bot.transfer({
                'window': furnace, 'itemType': itemType, 'metadata': metadata, 'count': count,
                'sourceStart': furnace.inventoryStart, 'sourceEnd': furnace.inventoryEnd,
                'destStart': destSlot, 'destEnd': destSlot + 1,
            })

        async def putInput(itemType, metadata=None, count=None):
            await putSomething(0, itemType, metadata, count)
        furnace.putInput = putInput

        async def putFuel(itemType, metadata=None, count=None):
            await putSomething(1, itemType, metadata, count)
        furnace.putFuel = putFuel

        return furnace
    bot.openFurnace = openFurnace
