# Ported from mineflayer/lib/plugins/place_entity.js
import asyncio
import re

from pyflayer.events import setTimeout


def inject(bot, options=None):
    from pyflayer.prismarine import item as item_mod
    Item = item_mod.loader(bot.registry)

    def waitForEntitySpawn(name, placePosition):
        maxDistance = 4 if name == 'bat' else (3 if name == 'boat' else 2)
        mobName = name
        if name == 'end_crystal':
            if bot.supportFeature('enderCrystalNameEndsInErNoCaps'):
                mobName = 'ender_crystal'
            elif bot.supportFeature('entityNameLowerCaseNoUnderscore'):
                mobName = 'endercrystal'
            elif bot.supportFeature('enderCrystalNameNoCapsWithUnderscore'):
                mobName = 'end_crystal'
            else:
                mobName = 'EnderCrystal'
        elif name == 'boat':
            mobName = 'Boat' if bot.supportFeature('entityNameUpperCaseNoUnderscore') else 'boat'
        elif name == 'armor_stand':
            if bot.supportFeature('entityNameUpperCaseNoUnderscore'):
                mobName = 'ArmorStand'
            elif bot.supportFeature('entityNameLowerCaseNoUnderscore'):
                mobName = 'armorstand'
            else:
                mobName = 'armor_stand'

        future = asyncio.get_event_loop().create_future()

        def listener(entity, *_):
            dist = entity.position.distanceTo(placePosition)
            if entity.name == mobName and dist < maxDistance:
                if not future.done():
                    future.set_result(entity)
            bot.off('entitySpawn', listener)

        def on_timeout():
            bot.off('entitySpawn', listener)
            if not future.done():
                future.set_exception(Exception('Failed to place entity'))
        setTimeout(on_timeout, 5000)  # reject after 5s

        bot.on('entitySpawn', listener)
        return future

    async def placeEntityWithOptions(referenceBlock, faceVector, placeOptions):
        placeOptions = dict(placeOptions or {})
        if not bot.heldItem:
            raise Exception('must be holding an item to place an entity')

        # used for assert
        type_ = re.sub(r'.+_boat', 'boat', re.sub(r'.+_spawn_egg', 'spawn_egg', bot.heldItem.name))
        if type_ not in ('end_crystal', 'boat', 'spawn_egg', 'armor_stand'):
            raise Exception('Unimplemented')

        # used for finding entity after spawn
        name = re.sub(r'.+_boat', 'boat', bot.heldItem.name)

        if name.endswith('spawn_egg'):
            name = bot.heldItem.spawnEggMobName

        if type_ == 'spawn_egg':
            placeOptions['showHand'] = False

        if not placeOptions.get('swingArm'):
            placeOptions['swingArm'] = 'left' if placeOptions.get('offhand') else 'right'

        pos = await bot._genericPlace(referenceBlock, faceVector, placeOptions)

        if type_ == 'boat':
            if bot.supportFeature('useItemWithOwnPacket'):
                bot._client.write('use_item', {'hand': 1 if placeOptions.get('offhand') else 0})
            else:
                bot._client.write('block_place', {
                    'location': {'x': -1, 'y': -1, 'z': -1}, 'direction': -1,
                    'heldItem': Item.toNotch(bot.heldItem), 'cursorX': 0, 'cursorY': 0, 'cursorZ': 0,
                })

        dest = pos.plus(faceVector)
        entity = await waitForEntitySpawn(name, dest)
        bot.emit('entityPlaced', entity)
        return entity
    bot._placeEntityWithOptions = placeEntityWithOptions

    async def placeEntity(referenceBlock, faceVector):
        return await placeEntityWithOptions(referenceBlock, faceVector, {})
    bot.placeEntity = placeEntity
