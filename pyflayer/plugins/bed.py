# Ported from mineflayer/lib/plugins/bed.js
import asyncio

from pyflayer.events import clearTimeout, setTimeout
from pyflayer.vec3 import Vec3

CARDINAL_DIRECTIONS = ['south', 'west', 'north', 'east']

_BEDS = {
    'white_bed', 'orange_bed', 'magenta_bed', 'light_blue_bed', 'yellow_bed', 'lime_bed',
    'pink_bed', 'gray_bed', 'light_gray_bed', 'cyan_bed', 'purple_bed', 'blue_bed',
    'brown_bed', 'green_bed', 'red_bed', 'black_bed', 'bed',
}


def inject(bot, options=None):
    bot.isSleeping = False

    def isABed(block):
        return block.name in _BEDS
    bot.isABed = isABed

    def parseBedMetadata(bedBlock):
        metadata = {
            'part': False,  # True: head, False: foot
            'occupied': 0,
            'facing': 0,  # 0: south, 1: west, 2: north, 3: east
            'headOffset': Vec3(0, 0, 1),
        }

        if bot.supportFeature('blockStateId'):
            state = bedBlock.stateId - bot.registry.blocksByStateId[bedBlock.stateId]['minStateId']
            # FACING (first 2 bits), PART (3rd bit), OCCUPIED (4th bit)
            bitMetadata = format(state, '04b')
            metadata['part'] = bitMetadata[3] == '0'
            metadata['occupied'] = bitMetadata[2] == '0'

            facingBits = bitMetadata[0:2]
            if facingBits == '00':
                metadata['facing'] = 2
                metadata['headOffset'].set(0, 0, -1)
            elif facingBits == '10':
                metadata['facing'] = 1
                metadata['headOffset'].set(-1, 0, 0)
            elif facingBits == '11':
                metadata['facing'] = 3
                metadata['headOffset'].set(1, 0, 0)
        elif bot.supportFeature('blockMetadata'):
            # PART (1st bit), OCCUPIED (2nd bit), FACING (last 2 bits)
            bitMetadata = format(bedBlock.metadata, '04b')
            metadata['part'] = bitMetadata[0] == '1'
            metadata['occupied'] = bitMetadata[1] == '1'

            facingBits = bitMetadata[2:4]
            if facingBits == '01':
                metadata['facing'] = 1
                metadata['headOffset'].set(-1, 0, 0)
            elif facingBits == '10':
                metadata['facing'] = 2
                metadata['headOffset'].set(0, 0, -1)
            elif facingBits == '11':
                metadata['facing'] = 3
                metadata['headOffset'].set(1, 0, 0)

        return metadata
    bot.parseBedMetadata = parseBedMetadata

    async def wake():
        if not bot.isSleeping:
            raise Exception('already awake')
        else:
            bot._client.write('entity_action', {'entityId': bot.entity.id, 'actionId': 2, 'jumpBoost': 0})
    bot.wake = wake

    async def waitUntilSleep():
        future = asyncio.get_event_loop().create_future()

        def on_timeout():
            if not future.done():
                future.set_exception(Exception('bot is not sleeping'))
        timeoutForSleep = setTimeout(on_timeout, 3000)

        def _once_sleep(*_):
            clearTimeout(timeoutForSleep)
            if not future.done():
                future.set_result(None)
        bot.once('sleep', _once_sleep)

        await future

    async def sleep(bedBlock):
        thunderstorm = bot.isRaining and bot.thunderState > 0
        if not thunderstorm and not (12541 <= bot.time['timeOfDay'] <= 23458):
            raise Exception("it's not night and it's not a thunderstorm")
        elif bot.isSleeping:
            raise Exception('already sleeping')
        elif not isABed(bedBlock):
            raise Exception('wrong block : not a bed block')
        else:
            botPos = bot.entity.position.floored()
            metadata = parseBedMetadata(bedBlock)
            headPoint = bedBlock.position

            if metadata['occupied']:
                raise Exception('the bed is occupied')

            if not metadata['part']:  # Is foot
                upperBlock = bot.blockAt(bedBlock.position.plus(metadata['headOffset']))

                if upperBlock and isABed(upperBlock):
                    headPoint = upperBlock.position
                else:
                    lowerBlock = bot.blockAt(bedBlock.position.plus(metadata['headOffset'].scaled(-1)))

                    if lowerBlock and isABed(lowerBlock):
                        # If there are 2 foot parts, minecraft only lets you sleep if you
                        # click on the lower one
                        headPoint = bedBlock.position
                        bedBlock = lowerBlock
                    else:
                        raise Exception("there's only half bed")

            if not bot.canDigBlock(bedBlock):
                raise Exception('cant click the bed')

            clickRange = [2, -3, -3, 2]  # [south, west, north, east]
            monsterRange = [7, -8, -8, 7]
            oppositeCardinal = (metadata['facing'] + 2) % len(CARDINAL_DIRECTIONS)

            if clickRange[oppositeCardinal] < 0:
                clickRange[oppositeCardinal] -= 1
            else:
                clickRange[oppositeCardinal] += 1

            nwClickCorner = headPoint.offset(clickRange[1], -2, clickRange[2])  # North-West lower corner
            seClickCorner = headPoint.offset(clickRange[3], 2, clickRange[0])  # South-East upper corner
            if (botPos.x > seClickCorner.x or botPos.x < nwClickCorner.x or botPos.y > seClickCorner.y
                    or botPos.y < nwClickCorner.y or botPos.z > seClickCorner.z or botPos.z < nwClickCorner.z):
                raise Exception('the bed is too far')

            # If in creative mode the bot should be able to sleep even if there are
            # monsters nearby (starting in 1.13)
            if bot.game.get('gameMode') != 'creative' or bot.supportFeature('creativeSleepNearMobs'):
                nwMonsterCorner = headPoint.offset(monsterRange[1], -6, monsterRange[2])  # North-West lower corner
                seMonsterCorner = headPoint.offset(monsterRange[3], 4, monsterRange[0])  # South-East upper corner

                for entity in list(bot.entities.values()):
                    if getattr(entity, 'kind', None) == 'Hostile mobs':
                        entityPos = entity.position.floored()
                        if (entityPos.x <= seMonsterCorner.x and entityPos.x >= nwMonsterCorner.x
                                and entityPos.y <= seMonsterCorner.y and entityPos.y >= nwMonsterCorner.y
                                and entityPos.z <= seMonsterCorner.z and entityPos.z >= nwMonsterCorner.z):
                            raise Exception('there are monsters nearby')

            # We need to register the listener before actually going to sleep to avoid
            # race conditions. JS doesn't await activateBlock here either -- it's fired
            # and only the sleep-wait is awaited.
            waitingTask = asyncio.ensure_future(waitUntilSleep())
            asyncio.ensure_future(bot.activateBlock(bedBlock))
            await waitingTask
    bot.sleep = sleep

    def _on_game_state_change(packet, *_):
        if packet['reason'] in (0, 'no_respawn_block_available'):
            # occurs when you can't spawn in your bed and your spawn point gets reset
            bot.emit('spawnReset')
    bot._client.on('game_state_change', _on_game_state_change)

    def _on_entitySleep(entity, *_):
        if entity is bot.entity:
            bot.isSleeping = True
            bot.emit('sleep')
    bot.on('entitySleep', _on_entitySleep)

    def _on_entityWake(entity, *_):
        if entity is bot.entity:
            bot.isSleeping = False
            bot.emit('wake')
    bot.on('entityWake', _on_entityWake)
