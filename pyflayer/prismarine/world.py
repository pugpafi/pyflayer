# Ported from prismarine-world@3.6.
#
# World combines prismarine-world's sync and async wrappers. ``sync`` and
# ``async_`` both refer to the same instance.
import math
import sys
from types import SimpleNamespace

from pyflayer.events import EventEmitter, clearInterval, setInterval
from pyflayer.vec3 import Vec3

_MAX_VALUE = sys.float_info.max  # JS Number.MAX_VALUE


def _sign(x):
    # JS Math.sign (we only ever compare the result with 0 / add it to ints)
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


# src/iterators.js

class BlockFace:
    UNKNOWN = -999
    BOTTOM = 0
    TOP = 1
    NORTH = 2
    SOUTH = 3
    WEST = 4
    EAST = 5


# 2D spiral iterator, useful to iterate on
# columns that are centered on bot position
# https://en.wikipedia.org/wiki/Taxicab_geometry
class ManhattanIterator:
    def __init__(self, x, y, maxDistance):
        self.maxDistance = math.floor(maxDistance)
        self.startx = x
        self.starty = y
        self.x = 2
        self.y = -1
        self.layer = 1
        self.leg = -1

    def next(self):
        """Returns the next position. If the iterator is at the end, returns
        None. Position will be 2d along the x z plane and y always being 0."""
        if self.leg == -1:
            # use -1 as the center
            self.leg = 0
            return Vec3(self.startx, 0, self.starty)
        elif self.leg == 0:
            if self.maxDistance == 1:
                return None
            self.x -= 1
            self.y += 1
            if self.x == 0:
                self.leg = 1
        elif self.leg == 1:
            self.x -= 1
            self.y -= 1
            if self.y == 0:
                self.leg = 2
        elif self.leg == 2:
            self.x += 1
            self.y -= 1
            if self.x == 0:
                self.leg = 3
        elif self.leg == 3:
            self.x += 1
            self.y += 1
            if self.y == 0:
                self.x += 1
                self.leg = 0
                self.layer += 1
                if self.layer == self.maxDistance:
                    return None
        return Vec3(self.startx + self.x, 0, self.starty + self.y)


class OctahedronIterator:
    def __init__(self, start, maxDistance):
        self.start = start.floored()
        self.maxDistance = maxDistance
        self.apothem = 1
        self.x = -1
        self.y = -1
        self.z = -1
        self.L = self.apothem
        self.R = self.L + 1

    def next(self):
        if self.apothem > self.maxDistance:
            return None
        self.R -= 1
        if self.R < 0:
            self.L -= 1
            if self.L < 0:
                self.z += 2
                if self.z > 1:
                    self.y += 2
                    if self.y > 1:
                        self.x += 2
                        if self.x > 1:
                            self.apothem += 1
                            self.x = -1
                        self.y = -1
                    self.z = -1
                self.L = self.apothem
            self.R = self.L
        X = self.x * self.R
        Y = self.y * (self.apothem - self.L)
        Z = self.z * (self.apothem - (abs(X) + abs(Y)))
        return self.start.offset(X, Y, Z)


class _RaycastBlock:
    # JS: plain mutable object { x, y, z, face } reused across next() calls
    __slots__ = ('x', 'y', 'z', 'face')

    def __init__(self, x, y, z, face):
        self.x = x
        self.y = y
        self.z = z
        self.face = face


# This iterate along a ray starting at `pos` in `dir` direction
# It steps exactly 1 block at a time, returning the block coordinates
# and the face by which the ray entered the block.
class RaycastIterator:
    def __init__(self, pos, dir, maxDistance):
        self.block = _RaycastBlock(
            math.floor(pos.x),
            math.floor(pos.y),
            math.floor(pos.z),
            BlockFace.UNKNOWN)

        self.pos = pos
        self.dir = dir

        self.invDirX = _MAX_VALUE if dir.x == 0 else 1 / dir.x
        self.invDirY = _MAX_VALUE if dir.y == 0 else 1 / dir.y
        self.invDirZ = _MAX_VALUE if dir.z == 0 else 1 / dir.z

        self.stepX = _sign(dir.x)
        self.stepY = _sign(dir.y)
        self.stepZ = _sign(dir.z)

        self.tDeltaX = _MAX_VALUE if dir.x == 0 else abs(1 / dir.x)
        self.tDeltaY = _MAX_VALUE if dir.y == 0 else abs(1 / dir.y)
        self.tDeltaZ = _MAX_VALUE if dir.z == 0 else abs(1 / dir.z)

        self.tMaxX = _MAX_VALUE if dir.x == 0 else abs((self.block.x + (1 if dir.x > 0 else 0) - pos.x) / dir.x)
        self.tMaxY = _MAX_VALUE if dir.y == 0 else abs((self.block.y + (1 if dir.y > 0 else 0) - pos.y) / dir.y)
        self.tMaxZ = _MAX_VALUE if dir.z == 0 else abs((self.block.z + (1 if dir.z > 0 else 0) - pos.z) / dir.z)

        self.maxDistance = maxDistance

    # Returns None if none of the shapes is intersected, otherwise returns intersect pos and face
    # shapes are translated by offset
    def intersect(self, shapes, offset):
        # Shapes is an array of shapes, each in the form of: [x0, y0, z0, x1, y1, z1]
        t = _MAX_VALUE
        f = BlockFace.UNKNOWN
        p = self.pos.minus(offset)
        for shape in shapes:
            tmin = (shape[0 if self.invDirX > 0 else 3] - p.x) * self.invDirX
            tmax = (shape[3 if self.invDirX > 0 else 0] - p.x) * self.invDirX
            tymin = (shape[1 if self.invDirY > 0 else 4] - p.y) * self.invDirY
            tymax = (shape[4 if self.invDirY > 0 else 1] - p.y) * self.invDirY

            face = BlockFace.WEST if self.stepX > 0 else BlockFace.EAST

            if (tmin > tymax) or (tymin > tmax):
                continue
            if tymin > tmin:
                tmin = tymin
                face = BlockFace.BOTTOM if self.stepY > 0 else BlockFace.TOP
            if tymax < tmax:
                tmax = tymax

            tzmin = (shape[2 if self.invDirZ > 0 else 5] - p.z) * self.invDirZ
            tzmax = (shape[5 if self.invDirZ > 0 else 2] - p.z) * self.invDirZ

            if (tmin > tzmax) or (tzmin > tmax):
                continue
            if tzmin > tmin:
                tmin = tzmin
                face = BlockFace.NORTH if self.stepZ > 0 else BlockFace.SOUTH
            if tzmax < tmax:
                tmax = tzmax

            if tmin < t:
                t = tmin
                f = face
        if t == _MAX_VALUE:
            return None
        return SimpleNamespace(pos=self.pos.plus(self.dir.scaled(t)), face=f)

    def next(self):
        if min(min(self.tMaxX, self.tMaxY), self.tMaxZ) > self.maxDistance:
            return None

        if self.tMaxX < self.tMaxY:
            if self.tMaxX < self.tMaxZ:
                self.block.x += self.stepX
                self.tMaxX += self.tDeltaX
                self.block.face = BlockFace.WEST if self.stepX > 0 else BlockFace.EAST
            else:
                self.block.z += self.stepZ
                self.tMaxZ += self.tDeltaZ
                self.block.face = BlockFace.NORTH if self.stepZ > 0 else BlockFace.SOUTH
        else:
            if self.tMaxY < self.tMaxZ:
                self.block.y += self.stepY
                self.tMaxY += self.tDeltaY
                self.block.face = BlockFace.BOTTOM if self.stepY > 0 else BlockFace.TOP
            else:
                self.block.z += self.stepZ
                self.tMaxZ += self.tDeltaZ
                self.block.face = BlockFace.NORTH if self.stepZ > 0 else BlockFace.SOUTH

        return self.block


class SpiralIterator2d:
    """Spiral outwards from a central position in growing squares.

    Every point has a constant distance to its previous and following position
    of 1. First point returned is the starting position. Generates positions
    like this::

        16 15 14 13 12
        17  4  3  2 11
        18  5  0  1 10
        19  6  7  8  9
        20 21 22 23 24
        (maxDistance = 2; points returned = 25)

    Copy and paste warrior source:
    https://stackoverflow.com/questions/3706219/algorithm-for-iterating-over-an-outward-spiral-on-a-discrete-2d-grid-from-the-or
    """

    def __init__(self, pos, maxDistance):
        self.start = pos
        self.maxDistance = maxDistance

        self.NUMBER_OF_POINTS = math.floor(((math.floor(maxDistance) - 0.5) * 2) ** 2)

        # (di, dj) is a vector - direction in which we move right now
        self.di = 1
        self.dj = 0
        # length of current segment
        self.segment_length = 1
        # current position (i, j) and how much of current segment we passed
        self.i = 0
        self.j = 0
        self.segment_passed = 0
        # current iteration
        self.k = 0

    def next(self):
        if self.k >= self.NUMBER_OF_POINTS:
            return None
        output = self.start.offset(self.i, 0, self.j)

        # make a step, add 'direction' vector (di, dj) to current position (i, j)
        self.i += self.di
        self.j += self.dj
        self.segment_passed += 1

        if self.segment_passed == self.segment_length:
            # done with current segment
            self.segment_passed = 0

            # 'rotate' directions
            buffer = self.di
            self.di = -self.dj
            self.dj = buffer

            # increase segment length if necessary
            if self.dj == 0:
                self.segment_length += 1
        self.k += 1
        return output


# JS: require('prismarine-world').iterators
iterators = SimpleNamespace(
    ManhattanIterator=ManhattanIterator,
    ManathanIterator=ManhattanIterator,  # backward compatibility
    OctahedronIterator=OctahedronIterator,
    RaycastIterator=RaycastIterator,
    SpiralIterator2d=SpiralIterator2d,
    BlockFace=BlockFace,
)


# src/world.js + src/worldsync.js (merged, sync API)

def columnKeyXZ(chunkX, chunkZ):
    return str(chunkX) + ',' + str(chunkZ)


def posInChunk(pos):
    # JS bit ops work on negative ints the same way Python's do here:
    # floor(-1.2) & 15 === 14 in both languages.
    return Vec3(math.floor(pos.x) & 15, math.floor(pos.y), math.floor(pos.z) & 15)


class World(EventEmitter):
    """Sync world (JS WorldSync API implemented directly, async-lite).

    Mirrors `new World(chunkGenerator, storageProvider).sync` from JS:
    `World(...).sync is World(...)`. The pieces of the JS *async* world that
    mineflayer's blocks.js reaches through `bot.world.async` (`columns`,
    `storageProvider`, `waitSaving()`) live on this same object, exposed as
    `.async_` (and getattr(world, 'async')).
    """

    def __init__(self, chunkGenerator=None, storageProvider=None, savingInterval=1000):
        super().__init__()
        self.savingQueue = {}   # key -> (chunkX, chunkZ); insertion ordered like JS Map
        self.unloadQueue = {}   # key -> (chunkX, chunkZ)
        self.currentlySaving = False  # semaphore for saving
        self.columns = {}
        self.chunkGenerator = chunkGenerator
        self.storageProvider = storageProvider
        self.savingInterval = savingInterval
        self.savingInt = None
        # JS: this.sync = new WorldSync(this) -- merged here, both views are self
        self.sync = self
        self.async_ = self
        setattr(self, 'async', self)  # allows getattr(world, 'async') like JS world.async
        if storageProvider is not None and savingInterval != 0:
            self.startSaving()

    # WorldSync API

    def initialize(self, iniFunc, length, width, height=256, iniPos=None):
        if iniPos is None:
            iniPos = Vec3(0, 0, 0)

        def inZone(x, y, z):
            if x >= width or x < 0:
                return False
            if z >= length or z < 0:
                return False
            if y >= height or y < 0:
                return False
            return True

        iniPosInChunk = posInChunk(iniPos)
        chunkLength = math.ceil((length + iniPosInChunk.z) / 16)
        chunkWidth = math.ceil((width + iniPosInChunk.x) / 16)
        for chunkZ in range(chunkLength):
            actualChunkZ = chunkZ + math.floor(iniPos.z / 16)
            for chunkX in range(chunkWidth):
                actualChunkX = chunkX + math.floor(iniPos.x / 16)
                chunk = self.getColumn(actualChunkX, actualChunkZ)
                offsetX = chunkX * 16 - iniPosInChunk.x
                offsetZ = chunkZ * 16 - iniPosInChunk.z
                chunk.initialize(
                    lambda x, y, z, offsetX=offsetX, offsetZ=offsetZ:
                        iniFunc(x + offsetX, y - iniPos.y, z + offsetZ)
                        if inZone(x + offsetX, y - iniPos.y, z + offsetZ) else None)
                self.setColumn(actualChunkX, actualChunkZ, chunk)

    def raycast(self, from_, direction, range, matcher=None):
        iter = RaycastIterator(from_, direction, range)
        pos = iter.next()
        while pos is not None:
            position = Vec3(pos.x, pos.y, pos.z)
            block = self.getBlock(position)
            if block:
                if matcher:
                    if matcher(block, iter):
                        return block
                else:
                    intersect = iter.intersect(block.shapes, position)
                    if intersect:
                        block.face = intersect.face
                        block.intersect = intersect.pos
                        return block
            pos = iter.next()
        return None

    def _emitBlockUpdate(self, oldBlock, newBlock, position):
        oldBlock.position = position.floored()
        newBlock.position = oldBlock.position
        self.emit('blockUpdate', oldBlock, newBlock)
        self.emit(f'blockUpdate:{position}', oldBlock, newBlock)

    def unloadColumn(self, chunkX, chunkZ):
        key = columnKeyXZ(chunkX, chunkZ)
        if self.storageProvider is not None and key in self.savingQueue:
            # deferred until the pending save completes (see saveNow)
            self.unloadQueue[key] = (chunkX, chunkZ)
        else:
            self.forceUnloadColumn(key, chunkX, chunkZ)

    def getColumns(self):
        result = []
        for key, column in self.columns.items():
            parts = key.split(',')
            # JS keeps chunkX/chunkZ as the raw key strings here
            result.append(SimpleNamespace(chunkX=parts[0], chunkZ=parts[1], column=column))
        return result

    def getColumn(self, chunkX, chunkZ):
        key = columnKeyXZ(chunkX, chunkZ)
        return self.columns.get(key)

    # JS async-world name for the same lookup (kept for API parity)
    getLoadedColumn = getColumn

    def getColumnAt(self, pos):
        chunkX = math.floor(pos.x / 16)
        chunkZ = math.floor(pos.z / 16)
        return self.getColumn(chunkX, chunkZ)

    getLoadedColumnAt = getColumnAt

    def setColumn(self, chunkX, chunkZ, chunk, save=True):
        self.setLoadedColumn(chunkX, chunkZ, chunk, save)

    def setLoadedColumn(self, chunkX, chunkZ, chunk, save=True):
        key = columnKeyXZ(chunkX, chunkZ)
        self.columns[key] = chunk

        columnCorner = Vec3(chunkX * 16, 0, chunkZ * 16)
        self.emit('chunkColumnLoad', columnCorner)

        if self.storageProvider is not None and save:
            self.queueSaving(chunkX, chunkZ)

    def forceUnloadColumn(self, key, chunkX, chunkZ):
        self.unloadQueue.pop(key, None)
        self.columns.pop(key, None)
        columnCorner = Vec3(chunkX * 16, 0, chunkZ * 16)
        self.emit('chunkColumnUnload', columnCorner)

    # Block accessors

    def getBlock(self, pos):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return None
        block = chunk.getBlock(posInChunk(pos))
        block.position = pos.floored()
        return block

    def getBlockStateId(self, pos):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return 0
        return chunk.getBlockStateId(posInChunk(pos))

    def getBlockType(self, pos):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return 0
        return chunk.getBlockType(posInChunk(pos))

    def getBlockData(self, pos):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return 0
        return chunk.getBlockData(posInChunk(pos))

    def getBlockLight(self, pos):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return 0
        return chunk.getBlockLight(posInChunk(pos))

    def getSkyLight(self, pos):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return 0
        return chunk.getSkyLight(posInChunk(pos))

    def getBiome(self, pos):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return 0
        return chunk.getBiome(posInChunk(pos))

    def setBlock(self, pos, block):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return
        pInChunk = posInChunk(pos)
        oldBlock = chunk.getBlock(pInChunk)
        chunk.setBlock(pInChunk, block)
        self.saveAt(pos)
        self._emitBlockUpdate(oldBlock, block, pos)

    def setBlockStateId(self, pos, stateId):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return
        pInChunk = posInChunk(pos)
        oldBlock = chunk.getBlock(pInChunk)
        chunk.setBlockStateId(pInChunk, stateId)
        self.saveAt(pos)
        self._emitBlockUpdate(oldBlock, chunk.getBlock(pInChunk), pos)

    def setBlockType(self, pos, blockType):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return
        pInChunk = posInChunk(pos)
        oldBlock = chunk.getBlock(pInChunk)
        chunk.setBlockType(pInChunk, blockType)
        self.saveAt(pos)
        self._emitBlockUpdate(oldBlock, chunk.getBlock(pInChunk), pos)

    def setBlockData(self, pos, data):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return
        pInChunk = posInChunk(pos)
        oldBlock = chunk.getBlock(pInChunk)
        chunk.setBlockData(pInChunk, data)
        self.saveAt(pos)
        self._emitBlockUpdate(oldBlock, chunk.getBlock(pInChunk), pos)

    def setBlockLight(self, pos, light):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return
        pInChunk = posInChunk(pos)
        oldBlock = chunk.getBlock(pInChunk)
        chunk.setBlockLight(pInChunk, light)
        self.saveAt(pos)
        self._emitBlockUpdate(oldBlock, chunk.getBlock(pInChunk), pos)

    def setSkyLight(self, pos, light):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return
        pInChunk = posInChunk(pos)
        oldBlock = chunk.getBlock(pInChunk)
        chunk.setSkyLight(pInChunk, light)
        self.saveAt(pos)
        self._emitBlockUpdate(oldBlock, chunk.getBlock(pInChunk), pos)

    def setBiome(self, pos, biome):
        chunk = self.getColumnAt(pos)
        if not chunk:
            return
        pInChunk = posInChunk(pos)
        oldBlock = chunk.getBlock(pInChunk)
        chunk.setBiome(pInChunk, biome)
        self.saveAt(pos)
        self._emitBlockUpdate(oldBlock, chunk.getBlock(pInChunk), pos)

    # storage provider machinery (JS async world; used via bot.world.async)

    async def saveNow(self):
        if len(self.savingQueue) == 0:
            return
        # The dict structure is maintaining the order of insertion (like JS Map)
        for key, (chunkX, chunkZ) in list(self.savingQueue.items()):
            await self.storageProvider.save(chunkX, chunkZ, self.columns.get(key))
        self.savingQueue.clear()
        for key, (chunkX, chunkZ) in list(self.unloadQueue.items()):
            self.forceUnloadColumn(key, chunkX, chunkZ)
        self.emit('doneSaving')

    def startSaving(self):
        async def save_tick():
            if self.currentlySaving is False:
                self.currentlySaving = True
                await self.saveNow()
                self.currentlySaving = False

        self.savingInt = setInterval(save_tick, self.savingInterval)

    async def waitSaving(self):
        await self.saveNow()
        if len(self.savingQueue) > 0:
            await self.wait_for('doneSaving')

    def stopSaving(self):
        clearInterval(self.savingInt)

    def queueSaving(self, chunkX, chunkZ):
        self.savingQueue[columnKeyXZ(chunkX, chunkZ)] = (chunkX, chunkZ)

    def saveAt(self, pos):
        chunkX = math.floor(pos.x / 16)
        chunkZ = math.floor(pos.z / 16)
        if self.storageProvider is not None:
            self.queueSaving(chunkX, chunkZ)


# Async-lite: the sync world *is* the world
WorldSync = World
# Namespace-style access on the loader result (loader returns the class itself,
# exactly like JS `require('prismarine-world')(registry)`)
World.World = World
World.WorldSync = World


def loader(registry):
    # JS: function loader (mcVersion) { return World } -- registry independent,
    # so no per-registry caching is needed; every call returns the same class.
    return World
