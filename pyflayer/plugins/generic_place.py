# Ported from mineflayer/lib/plugins/generic_place.js
import math


def _vectorToDirection(v):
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


def inject(bot, options=None):
    from pyflayer.prismarine import item as item_mod
    Item = item_mod.loader(bot.registry)

    async def _genericPlace(referenceBlock, faceVector, placeOptions):
        placeOptions = placeOptions or {}
        handToPlaceWith = 0
        if placeOptions.get('offhand'):
            if not bot.inventory.slots[45]:
                raise Exception('must be holding an item in the off-hand to place')
            handToPlaceWith = 1
        elif not bot.heldItem:
            raise Exception('must be holding an item to place')

        # Look at the center of the face
        dx = 0.5 + faceVector.x * 0.5
        dy = 0.5 + faceVector.y * 0.5
        dz = 0.5 + faceVector.z * 0.5
        if dy == 0.5:
            if placeOptions.get('half') == 'top':
                dy += 0.25
            elif placeOptions.get('half') == 'bottom':
                dy -= 0.25
        if placeOptions.get('delta'):
            dx, dy, dz = placeOptions['delta'].x, placeOptions['delta'].y, placeOptions['delta'].z
        if placeOptions.get('forceLook') != 'ignore':
            await bot.lookAt(referenceBlock.position.offset(dx, dy, dz), placeOptions.get('forceLook'))
        # TODO: tell the server that we are sneaking while doing this
        pos = referenceBlock.position

        if placeOptions.get('swingArm'):
            bot.swingArm(placeOptions['swingArm'], placeOptions.get('showHand'))

        if bot.supportFeature('blockPlaceHasHeldItem'):
            bot._client.write('block_place', {
                'location': pos, 'direction': _vectorToDirection(faceVector),
                'heldItem': Item.toNotch(bot.heldItem),
                'cursorX': math.floor(dx * 16), 'cursorY': math.floor(dy * 16), 'cursorZ': math.floor(dz * 16),
            })
        elif bot.supportFeature('blockPlaceHasHandAndIntCursor'):
            bot._client.write('block_place', {
                'location': pos, 'direction': _vectorToDirection(faceVector), 'hand': handToPlaceWith,
                'cursorX': math.floor(dx * 16), 'cursorY': math.floor(dy * 16), 'cursorZ': math.floor(dz * 16),
            })
        elif bot.supportFeature('blockPlaceHasHandAndFloatCursor'):
            bot._client.write('block_place', {
                'location': pos, 'direction': _vectorToDirection(faceVector), 'hand': handToPlaceWith,
                'cursorX': dx, 'cursorY': dy, 'cursorZ': dz,
            })
        elif bot.supportFeature('blockPlaceHasInsideBlock'):
            bot._client.write('block_place', {
                'location': pos, 'direction': _vectorToDirection(faceVector), 'hand': handToPlaceWith,
                'cursorX': dx, 'cursorY': dy, 'cursorZ': dz,
                'insideBlock': False, 'sequence': 0, 'worldBorderHit': False,
            })

        return pos
    bot._genericPlace = _genericPlace
