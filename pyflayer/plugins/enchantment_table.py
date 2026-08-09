# Ported from mineflayer/lib/plugins/enchantment_table.js
from pyflayer.promise_utils import once


def inject(bot, options=None):
    async def openEnchantmentTable(enchantmentTableBlock):
        assert enchantmentTableBlock.name == 'enchanting_table'
        state = {'ready': False}
        enchantmentTable = await bot.openBlock(enchantmentTableBlock)
        if not enchantmentTable.type.startswith('minecraft:enchant'):
            raise Exception('Expected minecraft:enchant when opening table but got ' + enchantmentTable.type)

        def resetEnchantmentOptions():
            enchantmentTable.xpseed = -1
            enchantmentTable.enchantments = []
            for _ in range(3):
                enchantmentTable.enchantments.append({'level': -1, 'expected': {'enchant': -1, 'level': -1}})
            state['ready'] = False
        resetEnchantmentOptions()

        def onUpdateWindowProperty(packet, *_):
            if packet['windowId'] != enchantmentTable.id:
                return
            assert packet['property'] >= 0

            slots = enchantmentTable.enchantments

            if packet['property'] < 3:
                slot = slots[packet['property']]
                slot['level'] = packet['value']
            elif packet['property'] == 3:
                enchantmentTable.xpseed = packet['value']
            elif packet['property'] < 7:
                slot = slots[packet['property'] - 4]
                slot['expected']['enchant'] = packet['value']
            elif packet['property'] < 10:
                slot = slots[packet['property'] - 7]
                slot['expected']['level'] = packet['value']

            if slots[0]['level'] >= 0 and slots[1]['level'] >= 0 and slots[2]['level'] >= 0:
                if not state['ready']:
                    state['ready'] = True
                    enchantmentTable.emit('ready')
            else:
                state['ready'] = False

        bot._client.on('craft_progress_bar', onUpdateWindowProperty)

        def _on_close(*_):
            bot._client.removeListener('craft_progress_bar', onUpdateWindowProperty)
        enchantmentTable.once('close', _on_close)

        async def enchant(choice):
            if not state['ready']:
                await once(enchantmentTable, 'ready')
            choice = int(choice)  # allow string argument
            assert enchantmentTable.enchantments[choice]['level'] != -1
            bot._client.write('enchant_item', {'windowId': enchantmentTable.id, 'enchantment': choice})
            _, newItem = await once(enchantmentTable, 'updateSlot:0')
            return newItem
        enchantmentTable.enchant = enchant

        async def takeTargetItem():
            item = enchantmentTable.targetItem()
            assert item
            await bot.putAway(item.slot)
            return item
        enchantmentTable.takeTargetItem = takeTargetItem

        async def putTargetItem(item):
            await bot.moveSlotItem(item.slot, 0)
        enchantmentTable.putTargetItem = putTargetItem

        async def putLapis(item):
            await bot.moveSlotItem(item.slot, 1)
        enchantmentTable.putLapis = putLapis

        enchantmentTable.targetItem = lambda: enchantmentTable.slots[0]

        return enchantmentTable
    bot.openEnchantmentTable = openEnchantmentTable
