# Ported from mineflayer/lib/plugins/block_actions.js
import math

from pyflayer.vec3 import Vec3

CARDINALS = {'north': Vec3(0, 0, -1), 'south': Vec3(0, 0, 1), 'west': Vec3(-1, 0, 0), 'east': Vec3(1, 0, 0)}

FACING_MAP = {
    'north': {'west': 'right', 'east': 'left'},
    'south': {'west': 'left', 'east': 'right'},
    'west': {'north': 'left', 'south': 'right'},
    'east': {'north': 'right', 'south': 'left'},
}


def inject(bot, options=None):
    instruments = bot.registry.instruments
    blocks = bot.registry.blocks

    # Stores how many players currently have a container open at a certain position
    openCountByPos = {}

    def parseChestMetadata(chestBlock):
        chestTypes = ['single', 'right', 'left']
        cardinalKeys = list(CARDINALS.keys())
        if bot.supportFeature('doesntHaveChestType'):
            idx = chestBlock.metadata - 2
            return {'facing': cardinalKeys[idx] if 0 <= idx < len(cardinalKeys) else None}
        else:
            return {
                'waterlogged': not (chestBlock.metadata & 1),
                'type': chestTypes[(chestBlock.metadata >> 1) % 3],
                'facing': cardinalKeys[math.floor(chestBlock.metadata / 6)] if math.floor(chestBlock.metadata / 6) < len(cardinalKeys) else None,
            }

    def getChestType(chestBlock):  # Returns 'single', 'right' or 'left'
        if bot.supportFeature('doesntHaveChestType'):
            facing = parseChestMetadata(chestBlock)['facing']
            if not facing:
                return 'single'

            # Check if the adjacent blocks in the perpendicular cardinals are the same type
            perpendicularCardinals = list(FACING_MAP[facing].keys())
            for cardinal in perpendicularCardinals:
                cardinalOffset = CARDINALS[cardinal]
                adjBlock = bot.blockAt(chestBlock.position.plus(cardinalOffset))
                if adjBlock and adjBlock.type == chestBlock.type:
                    return FACING_MAP[cardinal][facing]
            return 'single'
        else:
            return parseChestMetadata(chestBlock)['type']

    def _on_block_action(packet, *_):
        loc = packet['location']
        pt = Vec3(loc['x'], loc['y'], loc['z'])
        block = bot.blockAt(pt)

        # Ignore on non-vanilla blocks
        if block is None or packet['blockId'] not in blocks:
            return

        blockName = blocks[packet['blockId']]['name']

        if blockName == 'noteblock':  # Pre 1.13
            bot.emit('noteHeard', block, instruments[packet['byte1']], packet['byte2'])
        elif blockName == 'note_block':  # 1.13 onward
            bot.emit('noteHeard', block, instruments[math.floor(block.metadata / 50)],
                    math.floor((block.metadata % 50) / 2))
        elif blockName in ('sticky_piston', 'piston'):
            bot.emit('pistonMove', block, packet['byte1'], packet['byte2'])
        else:
            block2 = None

            if blockName in ('chest', 'trapped_chest'):
                chestType = getChestType(block)
                if chestType == 'right':
                    facing = parseChestMetadata(block)['facing']
                    facingMap = FACING_MAP[facing]
                    cardinalBlock2 = next((k for k, v in facingMap.items() if v == 'left'), None)
                    if cardinalBlock2:
                        block2Position = block.position.plus(CARDINALS[cardinalBlock2])
                        block2 = bot.blockAt(block2Position)
                elif chestType == 'left':
                    return  # Omit left part so 'chestLidMove' doesn't emit twice for a double chest

            # Emit 'chestLidMove' only if the number of players with the lid open changes
            posKey = str(block.position)
            if openCountByPos.get(posKey) != packet['byte2']:
                bot.emit('chestLidMove', block, packet['byte2'], block2)
                if packet['byte2'] > 0:
                    openCountByPos[posKey] = packet['byte2']
                else:
                    openCountByPos.pop(posKey, None)
    bot._client.on('block_action', _on_block_action)

    def _on_block_break_animation(packet, *_):
        destroyStage = packet['destroyStage']
        loc = packet['location']
        pt = Vec3(loc['x'], loc['y'], loc['z'])
        block = bot.blockAt(pt)
        entity = bot.entities.get(packet['entityId'])

        if destroyStage < 0 or destroyStage > 9:
            # http://minecraft.wiki/w/Protocol#Block_Break_Progress
            # "0-9 to set it, any other value to remove it"
            bot.emit('blockBreakProgressEnd', block, entity)
        else:
            bot.emit('blockBreakProgressObserved', block, destroyStage, entity)
    bot._client.on('block_break_animation', _on_block_break_animation)
