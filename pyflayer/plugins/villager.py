# Ported from mineflayer/lib/plugins/villager.js
import asyncio
import copy

from pyflayer.promise_utils import once

_tradeListSchema = ['container', [
    {'type': 'i32', 'name': 'windowId'},
    {'name': 'trades', 'type': ['array', {'countType': 'i8', 'type': ['container', [
        {'type': 'slot', 'name': 'inputItem1'},
        {'type': 'slot', 'name': 'outputItem'},
        {'type': 'bool', 'name': 'hasItem2'},
        {'name': 'inputItem2', 'type': ['switch', {
            'compareTo': 'hasItem2', 'fields': {True: 'slot', False: 'void'},
        }]},
        {'type': 'bool', 'name': 'tradeDisabled'},
        {'type': 'i32', 'name': 'nbTradeUses'},
        {'type': 'i32', 'name': 'maximumNbTradeUses'},
    ]]}]},
]]


def inject(bot, options=None):
    entitiesByName = bot.registry.entitiesByName
    from pyflayer.prismarine import item as item_mod
    Item = item_mod.loader(bot.registry)

    if bot.supportFeature('useMCTrSel'):
        bot._client.registerChannel('MC|TrSel', 'i32')

        def selectTrade(choice):
            bot._client.writeChannel('MC|TrSel', choice)
    else:
        def selectTrade(choice):
            bot._client.write('select_trade', {'slot': choice})

    if bot.supportFeature('useMCTrList'):
        tradeListPacket = 'MC|TrList'
        bot._client.registerChannel('MC|TrList', _tradeListSchema)
    elif bot.supportFeature('usetraderlist'):
        tradeListPacket = 'minecraft:trader_list'
        bot._client.registerChannel('minecraft:trader_list', _tradeListSchema)
    else:
        tradeListPacket = 'trade_list'

    async def openVillager(villagerEntity):
        villagerType = entitiesByName['villager']['id'] if 'villager' in entitiesByName else entitiesByName['Villager']['id']
        assert villagerEntity.entityType == villagerType
        state = {'ready': False}

        villagerTask = asyncio.ensure_future(bot.openEntity(villagerEntity))

        async def gotTrades(packet, *_):
            villager = await villagerTask
            if packet['windowId'] != villager.id:
                return
            assert packet['trades'] is not None
            trades = []
            for trade in packet['trades']:
                trade = dict(trade)
                inputItem1 = Item.fromNotch(trade.get('inputItem1') or {'blockId': -1})
                trade['inputItem1'] = inputItem1
                trade['inputs'] = [inputItem1]
                if trade.get('inputItem2') and trade['inputItem2'].get('itemCount') is not None:
                    inputItem2 = Item.fromNotch(trade.get('inputItem2') or {'blockId': -1})
                    trade['inputItem2'] = inputItem2
                    trade['inputs'].append(inputItem2)

                inputItem2 = trade.get('inputItem2')
                trade['hasItem2'] = bool(inputItem2 and getattr(inputItem2, 'type', None)
                                        and getattr(inputItem2, 'count', None))
                outputItem = Item.fromNotch(trade.get('outputItem') or {'blockId': -1})
                trade['outputItem'] = outputItem
                trade['outputs'] = [outputItem]

                if trade.get('demand') is not None and trade.get('specialPrice') is not None:
                    # the price is affected by demand and reputation
                    demandDiff = max(0, int(inputItem1.count * trade['demand'] * trade['priceMultiplier']))
                    trade['realPrice'] = min(max(inputItem1.count + trade['specialPrice'] + demandDiff, 1),
                                            inputItem1.stackSize)
                else:
                    trade['realPrice'] = inputItem1.count
                trades.append(trade)
            villager.trades = trades
            if not state['ready']:
                state['ready'] = True
                villager.emit('ready')

        bot._client.on(tradeListPacket, gotTrades)
        villager = await villagerTask
        if villager.type != 'minecraft:villager' and villager.type != 'minecraft:merchant':
            raise Exception('Expected minecraft:villager or minecraft:mechant type, but got ' + villager.type)

        villager.trades = None
        villager.selectedTrade = None

        def _on_close(*_):
            bot._client.removeListener(tradeListPacket, gotTrades)
        villager.once('close', _on_close)

        async def villagerTrade(index, count=None):
            await bot.trade(villager, index, count)
        villager.trade = villagerTrade

        if not state['ready']:
            await once(villager, 'ready')
        return villager
    bot.openVillager = openVillager

    async def putRequirements(window, Trade):
        slot1 = window.slots[0]
        slot2 = window.slots[1]
        type1, metadata1 = Trade['inputItem1'].type, Trade['inputItem1'].metadata

        input1 = max(0, Trade['realPrice'] - slot1.count) if slot1 else Trade['realPrice']
        if input1:
            await deposit(window, type1, metadata1, input1, 0)
        if Trade['hasItem2']:
            tradeCount2, type2, metadata2 = (Trade['inputItem2'].count, Trade['inputItem2'].type,
                                            Trade['inputItem2'].metadata)
            input2 = max(0, tradeCount2 - slot2.count) if slot2 else tradeCount2
            if input2:
                await deposit(window, type2, metadata2, input2, 1)

    async def deposit(window, itemType, metadata, count, slot):
        await bot.transfer({
            'window': window, 'itemType': itemType, 'metadata': metadata, 'count': count,
            'sourceStart': window.inventoryStart, 'sourceEnd': window.inventoryEnd,
            'destStart': slot, 'destEnd': slot + 1,
        })

    async def trade(villager, index, count=None):
        choice = int(index)  # allow string argument
        assert villager.trades is not None
        assert villager.trades[choice] is not None
        Trade = villager.trades[choice]
        villager.selectedTrade = Trade
        count = count or (Trade['maximumNbTradeUses'] - Trade['nbTradeUses'])
        assert Trade['maximumNbTradeUses'] - Trade['nbTradeUses'] > 0, 'trade blocked'
        assert Trade['maximumNbTradeUses'] - Trade['nbTradeUses'] >= count

        itemCount1 = villager.count(Trade['inputItem1'].type, Trade['inputItem1'].metadata)
        hasEnoughItem1 = itemCount1 >= Trade['realPrice'] * count
        hasEnoughItem2 = True
        if Trade['hasItem2']:
            itemCount2 = villager.count(Trade['inputItem2'].type, Trade['inputItem2'].metadata)
            hasEnoughItem2 = itemCount2 >= Trade['inputItem2'].count * count
        if not hasEnoughItem1:
            raise Exception('Not enough item 1 to trade')
        if not hasEnoughItem2:
            raise Exception('Not enough item 2 to trade')

        selectTrade(choice)
        if bot.supportFeature('selectingTradeMovesItems'):  # 1.14+: server moves items itself
            proms = [once(villager, 'updateSlot:0')]
            if Trade['hasItem2']:
                proms.append(once(villager, 'updateSlot:1'))
            if bot.supportFeature('setSlotAsTransaction'):
                proms.append(once(villager, 'updateSlot:2'))
            await asyncio.gather(*proms)

        for _ in range(count):
            await putRequirements(villager, Trade)
            # ToDo: See if this does anything kappa
            Trade['nbTradeUses'] += 1
            if Trade['maximumNbTradeUses'] - Trade['nbTradeUses'] == 0:
                Trade['tradeDisabled'] = True
            if not bot.supportFeature('setSlotAsTransaction'):
                villager.updateSlot(2, copy.copy(Trade['outputItem']))

                slot1, slot2 = villager.slots[0], villager.slots[1]
                if slot1:
                    assert slot1.type == Trade['inputItem1'].type
                    updatedCount1 = slot1.count - Trade['realPrice']
                    updatedSlot1 = None if updatedCount1 <= 0 else _with_count(slot1, updatedCount1)
                    villager.updateSlot(0, updatedSlot1)

                if slot2:
                    assert slot2.type == Trade['inputItem2'].type
                    updatedCount2 = slot2.count - Trade['inputItem2'].count
                    updatedSlot2 = None if updatedCount2 <= 0 else _with_count(slot2, updatedCount2)
                    villager.updateSlot(1, updatedSlot2)

            await bot.putAway(2)

        for i in (0, 1):
            if villager.slots[i]:
                await bot.putAway(i)  # 1.14+ whole stacks placed automatically; some may remain
    bot.trade = trade


def _with_count(item, count):
    new_item = copy.copy(item)
    new_item.count = count
    return new_item
