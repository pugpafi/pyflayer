# Ported from mineflayer/lib/plugins/blocks.js
import asyncio
import json
import math
import time
import warnings

from pyflayer.events import clearTimeout, setTimeout
from pyflayer.painting import Painting
from pyflayer.promise_utils import onceWithCleanup
from pyflayer.vec3 import Vec3

_paintingFaceToVec = [Vec3(0, 0, -1), Vec3(-1, 0, 0), Vec3(0, 0, 1), Vec3(1, 0, 0)]

_dimensionNames = {-1: 'minecraft:nether', 0: 'minecraft:overworld', 1: 'minecraft:end'}


def inject(bot, options=None):
    options = options or {}
    storageBuilder = options.get('storageBuilder')
    hideErrors = options.get('hideErrors')

    from pyflayer.prismarine import block as block_mod
    from pyflayer.prismarine import chunk as chunk_mod
    from pyflayer.prismarine import world as world_mod

    Block = block_mod.loader(bot.registry)
    Chunk = chunk_mod.loader(bot.registry)
    World = world_mod.World

    paintingsByPos = {}
    paintingsById = {}

    def addPainting(painting):
        paintingsById[painting.id] = painting
        paintingsByPos[str(painting.position)] = painting

    def deletePainting(painting):
        paintingsById.pop(painting.id, None)
        paintingsByPos.pop(str(painting.position), None)

    def delColumn(chunkX, chunkZ):
        bot.world.unloadColumn(chunkX, chunkZ)

    def addColumn(args):
        if not args.get('bitMap') and args.get('groundUp'):
            delColumn(args['x'], args['z'])  # stop storing the chunk column
            return
        column = bot.world.getColumn(args['x'], args['z'])
        if not column:
            # Allocates new chunk object while taking world's custom min/max height into account
            column = Chunk({'minY': bot.game['minY'], 'worldHeight': bot.game['height']})

        try:
            column.load(args['data'], args.get('bitMap'), args.get('skyLightSent'), args.get('groundUp'))
            if args.get('biomes') is not None:
                column.loadBiomes(args['biomes'])
            if args.get('skyLight') is not None:
                column.loadParsedLight(args['skyLight'], args.get('blockLight'), args.get('skyLightMask'),
                                       args.get('blockLightMask'), args.get('emptySkyLightMask'),
                                       args.get('emptyBlockLightMask'))
            bot.world.setColumn(args['x'], args['z'], column)
        except Exception as e:
            bot.emit('error', e)

    async def waitForChunksToLoad():
        dist = 2
        # make sure the bot's real position has already been sent
        if not bot.entity.height:
            await onceWithCleanup(bot, 'chunkColumnLoad', timeout=10000)
        pos = bot.entity.position
        center = Vec3((math.floor(pos.x) >> 4) << 4, 0, (math.floor(pos.z) >> 4) << 4)
        chunkPosToCheck = set()
        for x in range(-dist, dist + 1):
            for y in range(-dist, dist + 1):
                p = center.plus(Vec3(x, 0, y).scaled(16))
                if not bot.world.getColumnAt(p):
                    chunkPosToCheck.add(str(p))

        if chunkPosToCheck:
            future = asyncio.get_event_loop().create_future()

            def waitForLoadEvents(columnCorner, *_):
                chunkPosToCheck.discard(str(columnCorner))
                if not chunkPosToCheck:
                    if timeout_handle[0] is not None:
                        clearTimeout(timeout_handle[0])
                    bot.world.off('chunkColumnLoad', waitForLoadEvents)
                    if not future.done():
                        future.set_result(None)

            def on_timeout():
                bot.world.off('chunkColumnLoad', waitForLoadEvents)
                if not future.done():
                    future.set_exception(
                        Exception(f'Timeout waiting for {len(chunkPosToCheck)} chunks to load after 10000ms'))

            timeout_handle = [setTimeout(on_timeout, 10000)]
            bot.world.on('chunkColumnLoad', waitForLoadEvents)
            await future
    bot.waitForChunksToLoad = waitForChunksToLoad

    def getMatchingFunction(matching):
        if not callable(matching):
            if not isinstance(matching, list):
                matching = [matching]

            def isMatchingType(block):
                return False if block is None else block.type in matching
            return isMatchingType
        return matching

    def isBlockInSection(section, matcher):
        if not section:
            return False  # section is empty, skip it (yay!)
        # If the chunk uses a palette we can speed up the search by first checking the
        # palette (usually < 20 ids) vs checking the 4096 blocks of the section.
        palette = getattr(section, 'palette', None)
        if palette:
            for stateId in palette:
                if matcher(Block.fromStateId(stateId, 0)):
                    return True  # the block is in the palette
            return False  # skip
        return True  # global palette, the block might be in there

    def getFullMatchingFunction(matcher, useExtraInfo):
        if isinstance(useExtraInfo, bool):
            def fullSearchMatcher(point):
                return matcher(bot.blockAt(point, useExtraInfo))
            return fullSearchMatcher

        def nonFullSearchMatcher(point):
            block = blockAt(point, True)
            return matcher(block) and useExtraInfo(block)
        return nonFullSearchMatcher

    def findBlocks(findOptions):
        matcher = getMatchingFunction(findOptions['matching'])
        point = (findOptions.get('point') or bot.entity.position).floored()
        maxDistance = findOptions.get('maxDistance') or 16
        count = findOptions.get('count') or 1
        useExtraInfo = findOptions.get('useExtraInfo') or False
        fullMatcher = getFullMatchingFunction(matcher, useExtraInfo)
        start = Vec3(math.floor(point.x / 16), math.floor(point.y / 16), math.floor(point.z / 16))
        it = world_mod.OctahedronIterator(start, math.ceil((maxDistance + 8) / 16))
        # the octahedron iterator can sometimes go through the same section again;
        # use a set to keep track of visited sections
        visitedSections = set()

        blocks = []
        startedLayer = 0
        next_ = start
        while next_ is not None:
            column = bot.world.getColumn(next_.x, next_.z)
            sectionY = next_.y + abs(bot.game['minY'] >> 4)
            totalSections = bot.game['height'] >> 4
            if (0 <= sectionY < totalSections and column and str(next_) not in visitedSections):
                section = column.sections[sectionY]
                if useExtraInfo is True or isBlockInSection(section, matcher):
                    begin = Vec3(next_.x * 16, sectionY * 16 + bot.game['minY'], next_.z * 16)
                    cursor = begin.clone()
                    end = cursor.offset(16, 16, 16)
                    x = begin.x
                    while x < end.x:
                        y = begin.y
                        while y < end.y:
                            z = begin.z
                            while z < end.z:
                                cursor.x, cursor.y, cursor.z = x, y, z
                                if fullMatcher(cursor) and cursor.distanceTo(point) <= maxDistance:
                                    blocks.append(cursor.clone())
                                z += 1
                            y += 1
                        x += 1
                visitedSections.add(str(next_))
            # If we started a layer, we have to finish it otherwise we might miss closer blocks
            if startedLayer != it.apothem and len(blocks) >= count:
                break
            startedLayer = it.apothem
            next_ = it.next()
        blocks.sort(key=lambda b: b.distanceTo(point))
        if len(blocks) > count:  # found more blocks than needed; trim
            blocks = blocks[:count]
        return blocks
    bot.findBlocks = findBlocks

    def findBlock(findOptions):
        found = bot.findBlocks(findOptions)
        if not found:
            return None
        return bot.blockAt(found[0])
    bot.findBlock = findBlock

    def blockAt(absolutePoint, extraInfos=True):
        block = bot.world.getBlock(absolutePoint)
        if not block:
            return None  # null block means chunk not loaded
        if extraInfos:
            block.painting = paintingsByPos.get(str(block.position))
        return block
    bot.blockAt = blockAt

    def canSeeBlock(block):
        # if passed-in block is within line of sight to the bot, returns True.
        # Also works on anything with a position value.
        headPos = bot.entity.position.offset(0, bot.entity.eyeHeight, 0)
        range_ = headPos.distanceTo(block.position)
        dir_ = block.position.offset(0.5, 0.5, 0.5).minus(headPos)

        def match(inputBlock, iter_):
            intersect = iter_.intersect(inputBlock.shapes, inputBlock.position)
            if intersect:
                return True
            return block.position.equals(inputBlock.position)

        blockAtCursor = bot.world.raycast(headPos, dir_.normalize(), range_, match)
        return bool(blockAtCursor) and blockAtCursor.position.equals(block.position)
    bot.canSeeBlock = canSeeBlock

    def _on_unload_chunk(packet, *_):
        delColumn(packet['chunkX'], packet['chunkZ'])
    bot._client.on('unload_chunk', _on_unload_chunk)

    def updateBlockState(point, stateId):
        oldBlock = blockAt(point)
        bot.world.setBlockStateId(point, stateId)

        newBlock = blockAt(point)
        # sometimes the server sends block updates before the column that block is in;
        # ignore this.
        if newBlock is None:
            return
        if oldBlock.type != newBlock.type:
            pos = point.floored()
            painting = paintingsByPos.get(str(pos))
            if painting:
                deletePainting(painting)
    bot._updateBlockState = updateBlockState

    def _on_update_light(packet, *_):
        column = bot.world.getColumn(packet['chunkX'], packet['chunkZ'])
        if not column:
            column = Chunk({'minY': bot.game['minY'], 'worldHeight': bot.game['height']})
            bot.world.setColumn(packet['chunkX'], packet['chunkZ'], column)

        if bot.supportFeature('newLightingDataFormat'):
            column.loadParsedLight(packet['skyLight'], packet['blockLight'], packet['skyLightMask'],
                                   packet['blockLightMask'], packet['emptySkyLightMask'], packet['emptyBlockLightMask'])
        else:
            column.loadLight(packet['data'], packet['skyLightMask'], packet['blockLightMask'],
                             packet['emptySkyLightMask'], packet['emptyBlockLightMask'])
    bot._client.on('update_light', _on_update_light)

    # Chunk batches are used by the server to throttle chunks per tick based on connection
    # speed. The Vanilla client uses nanoseconds with weighted average starting at
    # 2000000, converted to milliseconds that is 2.
    chunkBatch = {'startTime': 0, 'weightedAverage': 2, 'oldSampleWeight': 1}

    def _on_chunk_batch_start(packet, *_):
        chunkBatch['startTime'] = time.time() * 1000
    bot._client.on('chunk_batch_start', _on_chunk_batch_start)

    def _on_chunk_batch_finished(packet, *_):
        milliPerChunk = (time.time() * 1000 - chunkBatch['startTime']) / packet['batchSize']
        # keep milliPerChunk from being hugely different than the average (Vanilla uses 3)
        clampedMilliPerChunk = min(max(milliPerChunk, chunkBatch['weightedAverage'] / 3.0),
                                   chunkBatch['weightedAverage'] * 3.0)
        chunkBatch['weightedAverage'] = ((chunkBatch['weightedAverage'] * chunkBatch['oldSampleWeight'])
                                        + clampedMilliPerChunk) / (chunkBatch['oldSampleWeight'] + 1)
        chunkBatch['oldSampleWeight'] = min(49, chunkBatch['oldSampleWeight'] + 1)  # Vanilla limits to 50 samples
        bot._client.write('chunk_batch_received', {
            # Vanilla uses 7000000ns; in milliseconds that's 7.
            'chunksPerTick': 7 / chunkBatch['weightedAverage'],
        })
    bot._client.on('chunk_batch_finished', _on_chunk_batch_finished)

    def _on_map_chunk(packet, *_):
        addColumn({
            'x': packet['x'], 'z': packet['z'], 'bitMap': packet.get('bitMap'),
            'heightmaps': packet.get('heightmaps'), 'biomes': packet.get('biomes'),
            'skyLightSent': bot.game.get('dimension') == 'overworld', 'groundUp': packet.get('groundUp'),
            'data': packet['chunkData'], 'trustEdges': packet.get('trustEdges'),
            'skyLightMask': packet.get('skyLightMask'), 'blockLightMask': packet.get('blockLightMask'),
            'emptySkyLightMask': packet.get('emptySkyLightMask'), 'emptyBlockLightMask': packet.get('emptyBlockLightMask'),
            'skyLight': packet.get('skyLight'), 'blockLight': packet.get('blockLight'),
        })

        if packet.get('blockEntities') is not None:
            column = bot.world.getColumn(packet['x'], packet['z'])
            if not column:
                if not hideErrors:
                    warnings.warn(
                        f"Ignoring block entities because chunk "
                        f"({packet['x']}, {packet['z']}) failed to load",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                return
            for blockEntity in packet['blockEntities']:
                if blockEntity.get('x') is not None:  # 1.17+
                    column.setBlockEntity(blockEntity, blockEntity['nbtData'])
                else:
                    v = blockEntity['value']
                    pos = Vec3(v['x']['value'] & 0xF, v['y']['value'], v['z']['value'] & 0xF)
                    column.setBlockEntity(pos, blockEntity)
    bot._client.on('map_chunk', _on_map_chunk)

    def _on_map_chunk_bulk(packet, *_):
        offset = 0
        for meta in packet['meta']:
            size = ((8192 + (2048 if packet.get('skyLightSent') else 0)) * _onesInShort(meta['bitMap'])  # block ids
                   + 2048 * _onesInShort(meta['bitMap'])  # (two bytes per block id)
                   + 256)  # biomes
            addColumn({
                'x': meta['x'], 'z': meta['z'], 'bitMap': meta['bitMap'], 'heightmaps': packet.get('heightmaps'),
                'skyLightSent': packet.get('skyLightSent'), 'groundUp': True,
                'data': packet['data'][offset:offset + size],
            })
            offset += size
        assert offset == len(packet['data'])
    bot._client.on('map_chunk_bulk', _on_map_chunk_bulk)

    def _on_multi_block_change(packet, *_):
        for record in packet['records']:
            if bot.supportFeature('usesMultiblockSingleLong'):
                blockZ = (record >> 4) & 0x0F
                blockX = (record >> 8) & 0x0F
                blockY = record & 0x0F
            else:
                blockZ = record['horizontalPos'] & 0x0F
                blockX = (record['horizontalPos'] >> 4) & 0x0F
                blockY = record['y']

            if bot.supportFeature('usesMultiblock3DChunkCoords'):
                cc = packet['chunkCoordinates']
                pt = Vec3(cc['x'], cc['y'], cc['z'])
            else:
                pt = Vec3(packet['chunkX'], 0, packet['chunkZ'])

            pt = pt.scale(16).offset(blockX, blockY, blockZ)

            if bot.supportFeature('usesMultiblockSingleLong'):
                updateBlockState(pt, record >> 12)
            else:
                updateBlockState(pt, record['blockId'])
    bot._client.on('multi_block_change', _on_multi_block_change)

    def _on_block_change(packet, *_):
        loc = packet['location']
        pt = Vec3(loc['x'], loc['y'], loc['z'])
        updateBlockState(pt, packet['type'])
    bot._client.on('block_change', _on_block_change)

    def _on_explosion(packet, *_):
        p = Vec3(packet['x'], packet['y'], packet['z'])
        if packet.get('affectedBlockOffsets'):
            # TODO: server no longer sends this in 1.21.3. Is the client supposed to
            # compute it, or is it sent via normal block updates?
            for offset in packet['affectedBlockOffsets']:
                pt = p.offset(offset['x'], offset['y'], offset['z'])
                updateBlockState(pt, 0)
    bot._client.on('explosion', _on_explosion)

    def _on_spawn_entity_painting(packet, *_):
        loc = packet['location']
        pos = Vec3(loc['x'], loc['y'], loc['z'])
        painting = Painting(packet['entityId'], pos, packet['title'], _paintingFaceToVec[packet['direction']])
        addPainting(painting)
    bot._client.on('spawn_entity_painting', _on_spawn_entity_painting)

    def _on_entity_destroy(packet, *_):
        for id in packet['entityIds']:
            painting = paintingsById.get(id)
            if painting:
                deletePainting(painting)
    bot._client.on('entity_destroy', _on_entity_destroy)

    def _on_update_sign(packet, *_):
        loc = packet['location']
        pos = Vec3(loc['x'] & 0xF, loc['y'], loc['z'] & 0xF)

        # TODO: warn if out of loaded world?
        column = bot.world.getColumn(loc['x'] >> 4, loc['z'] >> 4)
        if not column:
            return

        block = column.getBlock(pos)

        def parseLine(text):
            if text in ('null', ''):
                return ''
            return json.loads(text)
        block.signText = [parseLine(packet['text1']), parseLine(packet['text2']),
                          parseLine(packet['text3']), parseLine(packet['text4'])]
        column.setBlock(pos, block)
    bot._client.on('update_sign', _on_update_sign)

    def _on_tile_entity_data(packet, *_):
        if packet.get('location') is not None:
            loc = packet['location']
            column = bot.world.getColumn(loc['x'] >> 4, loc['z'] >> 4)
            if not column:
                return
            pos = Vec3(loc['x'] & 0xF, loc['y'], loc['z'] & 0xF)
            column.setBlockEntity(pos, packet['nbtData'])
        else:
            tag = packet['nbtData']
            v = tag['value']
            column = bot.world.getColumn(v['x']['value'] >> 4, v['z']['value'] >> 4)
            if not column:
                return
            pos = Vec3(v['x']['value'] & 0xF, v['y']['value'], v['z']['value'] & 0xF)
            column.setBlockEntity(pos, tag)
    bot._client.on('tile_entity_data', _on_tile_entity_data)

    def updateSign(block, text, back=False):
        lines = text.split('\n')
        if len(lines) > 4:
            bot.emit('error', Exception('too many lines for sign text'))
            return
        for line in lines:
            if len(line) > 45:
                bot.emit('error', Exception('Signs have a maximum of 45 characters per line'))
                return

        def line_or(i):
            return lines[i] if i < len(lines) else None

        if bot.supportFeature('sendStringifiedSignText'):
            signData = {
                'text1': json.dumps(lines[0]) if len(lines) > 0 and lines[0] else '""',
                'text2': json.dumps(lines[1]) if len(lines) > 1 and lines[1] else '""',
                'text3': json.dumps(lines[2]) if len(lines) > 2 and lines[2] else '""',
                'text4': json.dumps(lines[3]) if len(lines) > 3 and lines[3] else '""',
            }
        else:
            signData = {
                'text1': line_or(0) or '', 'text2': line_or(1) or '',
                'text3': line_or(2) or '', 'text4': line_or(3) or '',
            }

        bot._client.write('update_sign', {'location': block.position, 'isFrontText': not back, **signData})
    bot.updateSign = updateSign

    # if we get a respawn packet and the dimension has changed, unload all chunks from memory.
    dimState = {'dimension': None, 'worldName': None}

    def dimensionToFolderName(dimension):
        if bot.supportFeature('dimensionIsAnInt'):
            return _dimensionNames.get(dimension)
        elif bot.supportFeature('dimensionIsAString') or bot.supportFeature('dimensionIsAWorld'):
            return dimState['worldName']
        return None

    bot._getDimensionName = lambda: dimState['worldName']  # only exposed for testing

    listenerState = {'listener': None, 'listenerRemove': None}

    def startListenerProxy():
        if listenerState['listener']:
            bot.off('newListener', listenerState['listener'])
            bot.off('removeListener', listenerState['listenerRemove'])

        for event in ('blockUpdate', 'chunkColumnLoad', 'chunkColumnUnload'):
            def forward(*args, event=event):
                bot.emit(event, *args)
            bot.world.on(event, forward)

        import re
        blockUpdateRegex = re.compile(r'blockUpdate:\(-?\d+, -?\d+, -?\d+\)')

        def listener(event, fn):
            if blockUpdateRegex.search(event):
                bot.world.on(event, fn)
        listenerState['listener'] = listener

        def listenerRemove(event, fn):
            if blockUpdateRegex.search(event):
                bot.world.off(event, fn)
        listenerState['listenerRemove'] = listenerRemove

        bot.on('newListener', listener)
        bot.on('removeListener', listenerRemove)

    async def switchWorld():
        if getattr(bot, 'world', None):
            if storageBuilder:
                await bot.world.waitSaving()  # JS: bot.world.async.waitSaving() (merged sync/async World)

            for name in list(getattr(bot, '_events', {}).keys()):
                if isinstance(name, str) and name.startswith('blockUpdate:'):
                    for fn in list(bot.listeners(name)):
                        bot.emit(name, None, None)
                        bot.off(name, fn)

            for key in list(bot.world.columns.keys()):
                x, z = (int(v) for v in key.split(','))
                bot.world.unloadColumn(x, z)

            if storageBuilder:
                bot.world.storageProvider = storageBuilder(
                    {'version': bot.version, 'worldName': dimensionToFolderName(dimState['dimension'])})
        else:
            bot.world = World(
                None, storageBuilder({'version': bot.version, 'worldName': dimensionToFolderName(dimState['dimension'])})
                if storageBuilder else None)
            startListenerProxy()

    def _on_login(packet, *_):
        if bot.supportFeature('dimensionIsAnInt'):
            dimState['dimension'] = packet['dimension']
            dimState['worldName'] = dimensionToFolderName(dimState['dimension'])
        elif bot.supportFeature('spawnRespawnWorldDataField'):  # 1.20.5+
            dimState['dimension'] = packet['worldState']['dimension']
            dimState['worldName'] = packet['worldState']['name']
        else:
            dimState['dimension'] = packet['dimension']
            worldName = packet['worldName']
            dimState['worldName'] = worldName if worldName.startswith('minecraft:') else f'minecraft:{worldName}'
        asyncio.ensure_future(switchWorld())
    bot._client.on('login', _on_login)

    def _on_respawn(packet, *_):
        if bot.supportFeature('dimensionIsAnInt'):  # <=1.15.2
            if dimState['dimension'] == packet['dimension']:
                return
            dimState['dimension'] = packet['dimension']
        elif bot.supportFeature('spawnRespawnWorldDataField'):  # 1.20.5+
            if dimState['dimension'] == packet['worldState']['dimension']:
                return
            if dimState['worldName'] == packet['worldState']['name'] and packet.get('copyMetadata') is True:
                return  # don't unload chunks if in same world and metadata is True
            dimState['dimension'] = packet['worldState']['dimension']
            dimState['worldName'] = packet['worldState']['name']
        else:  # >= 1.15.2
            if dimState['dimension'] == packet['dimension']:
                return
            if dimState['worldName'] == packet.get('worldName') and packet.get('copyMetadata') is True:
                return  # metadata True when switching dimensions, but world name differs
            dimState['dimension'] = packet['dimension']
            dimState['worldName'] = packet['worldName']
        asyncio.ensure_future(switchWorld())
    bot._client.on('respawn', _on_respawn)


def _onesInShort(n):
    n &= 0xFFFF
    count = 0
    for i in range(16):
        if (1 << i) & n:
            count += 1
    return count
