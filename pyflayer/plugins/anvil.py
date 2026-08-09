# Ported from mineflayer/lib/plugins/anvil.js
import re

from pyflayer.promise_utils import once, sleep

_ANVIL_TYPE_RE = re.compile(r'minecraft:(?:chipped_|damaged_)?anvil')


def inject(bot, options=None):
    from pyflayer.prismarine import item as item_mod
    Item = item_mod.loader(bot.registry)

    def matchWindowType(window):
        return bool(_ANVIL_TYPE_RE.search(window.type))

    async def openAnvil(anvilBlock):
        anvil = await bot.openBlock(anvilBlock)
        if not matchWindowType(anvil):
            raise Exception('Not a anvil-like window: ' + str(anvil))

        def err(name):
            anvil.close()
            raise Exception(name)

        def sendItemName(name):
            if bot.supportFeature('useMCItemName'):
                bot._client.writeChannel('MC|ItemName', name)
            else:
                bot._client.write('name_item', {'name': name})

        async def addCustomName(name):
            if not name:
                return
            for i in range(1, len(name) + 1):
                sendItemName(name[:i])
                await sleep(50)

        async def putSomething(destSlot, itemId, metadata, count, nbt):
            await bot.transfer({
                'window': anvil, 'itemType': itemId, 'metadata': metadata, 'count': count, 'nbt': nbt,
                'sourceStart': anvil.inventoryStart, 'sourceEnd': anvil.inventoryEnd,
                'destStart': destSlot, 'destEnd': destSlot + 1,
            })

        async def putInAnvil(itemOne, itemTwo):
            await putSomething(0, itemOne.type, itemOne.metadata, itemOne.count, itemOne.nbt)
            sendItemName('')  # sent like this by vanilla
            if not bot.supportFeature('useMCItemName'):
                sendItemName('')
            await putSomething(1, itemTwo.type, itemTwo.metadata, itemTwo.count, itemTwo.nbt)

        async def combine(itemOne, itemTwo, name=None):
            if name and len(name) > 35:
                err('Name is too long.')
            if bot.supportFeature('useMCItemName'):
                bot._client.registerChannel('MC|ItemName', 'string')

            assert itemOne and itemTwo
            creative = bot.game.get('gameMode') == 'creative'
            normalCost = Item.anvil(itemOne, itemTwo, creative, name)['xpCost']
            inverseCost = Item.anvil(itemTwo, itemOne, creative, name)['xpCost']
            if normalCost == 0 and inverseCost == 0:
                err('Not anvil-able (in either direction), cancelling.')

            smallest = inverseCost if min(normalCost, inverseCost) == 0 else 0
            if not creative and bot.experience['level'] < smallest:
                err('Player does not have enough xp to do action, cancelling.')

            xpTask = None if creative else once(bot, 'experience')
            if normalCost == 0:
                await putInAnvil(itemTwo, itemOne)
            elif inverseCost == 0:
                await putInAnvil(itemOne, itemTwo)
            elif normalCost < inverseCost:
                await putInAnvil(itemOne, itemTwo)
            else:
                await putInAnvil(itemTwo, itemOne)

            await addCustomName(name)
            await bot.putAway(2)
            if xpTask is not None:
                await xpTask
        anvil.combine = combine

        async def rename(item, name=None):
            if name and len(name) > 35:
                err('Name is too long.')
            if bot.supportFeature('useMCItemName'):
                bot._client.registerChannel('MC|ItemName', 'string')
            assert item
            creative = bot.game.get('gameMode') == 'creative'
            normalCost = Item.anvil(item, None, creative, name)['xpCost']
            if normalCost == 0:
                err('Not valid rename, cancelling.')

            if not creative and bot.experience['level'] < normalCost:
                err('Player does not have enough xp to do action, cancelling.')
            xpTask = once(bot, 'experience')
            await putSomething(0, item.type, item.metadata, item.count, item.nbt)
            sendItemName('')  # sent like this by vanilla
            if not bot.supportFeature('useMCItemName'):
                sendItemName('')
            await addCustomName(name)
            await bot.putAway(2)
            await xpTask
        anvil.rename = rename

        return anvil
    bot.openAnvil = openAnvil
