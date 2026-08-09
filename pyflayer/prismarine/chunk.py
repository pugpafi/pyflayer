# Ported from prismarine-chunk@1 (Java Edition).
# The 1.18 chunk implementation also handles later protocol versions, as upstream does.
import math
from weakref import WeakKeyDictionary

from pyflayer import registry as _registry_mod
from pyflayer.prismarine import block as _block_mod

__all__ = ['loader']

_cache = WeakKeyDictionary()


# common/constants.js
CHUNK_HEIGHT = 256
CHUNK_WIDTH = 16
SECTION_HEIGHT = 16
SECTION_WIDTH = 16
BLOCK_SECTION_VOLUME = SECTION_HEIGHT * SECTION_WIDTH * SECTION_WIDTH
NUM_SECTIONS = 16
MIN_BITS_PER_BLOCK = 4
MAX_BITS_PER_BLOCK = 8
GLOBAL_BITS_PER_BLOCK = 16
BIOME_SECTION_VOLUME = BLOCK_SECTION_VOLUME // (4 * 4 * 4)
MIN_BITS_PER_BIOME = 1
MAX_BITS_PER_BIOME = 3
GLOBAL_BITS_PER_BIOME = 6


# minimal SmartBuffer stand-in (only the methods prismarine-chunk actually uses)
class _SmartBuffer:
    def __init__(self, data=b''):
        self._buf = bytearray(data)
        self._read = 0

    @staticmethod
    def fromBuffer(data):
        return _SmartBuffer(data)

    def toBuffer(self):
        return bytes(self._buf)

    def writeUInt8(self, value):
        self._buf.append(value & 0xFF)

    def readUInt8(self):
        v = self._buf[self._read]
        self._read += 1
        return v

    def writeInt16BE(self, value):
        v = value & 0xFFFF
        self._buf.append((v >> 8) & 0xFF)
        self._buf.append(v & 0xFF)

    def readInt16BE(self):
        v = (self._buf[self._read] << 8) | self._buf[self._read + 1]
        self._read += 2
        if v & 0x8000:
            v -= 0x10000
        return v

    def writeInt32BE(self, value):
        v = value & 0xFFFFFFFF
        self._buf.extend(v.to_bytes(4, 'big'))

    def readInt32BE(self):
        v = int.from_bytes(self._buf[self._read:self._read + 4], 'big')
        self._read += 4
        if v & 0x80000000:
            v -= 0x100000000
        return v

    def writeUInt32BE(self, value):
        self._buf.extend((value & 0xFFFFFFFF).to_bytes(4, 'big'))

    def readUInt32BE(self):
        v = int.from_bytes(self._buf[self._read:self._read + 4], 'big')
        self._read += 4
        return v

    def writeBytes(self, data):
        self._buf.extend(data)

    def readBytes(self, n):
        v = bytes(self._buf[self._read:self._read + n])
        self._read += n
        return v

    def copy(self, target, targetStart, sourceStart, sourceEnd):
        chunk = self._buf[sourceStart:sourceEnd]
        target[targetStart:targetStart + len(chunk)] = chunk
        return len(chunk)


# common/neededBits.js
def neededBits(value):
    if value <= 0:
        return 0
    return value.bit_length()


def _px(pos):
    return pos.x if hasattr(pos, 'x') else pos['x']


def _py(pos):
    return pos.y if hasattr(pos, 'y') else pos['y']


def _pz(pos):
    return pos.z if hasattr(pos, 'z') else pos['z']



# common/varInt.js
class varInt:
    @staticmethod
    def write(buffer, value):
        value &= 0xFFFFFFFF
        while True:
            temp = value & 0x7F
            value >>= 7
            if value != 0:
                temp |= 0x80
            buffer.writeUInt8(temp)
            if value == 0:
                break

    @staticmethod
    def read(buffer):
        numRead = 0
        result = 0
        while True:
            read = buffer.readUInt8()
            value = read & 0x7F
            result |= value << (7 * numRead)
            numRead += 1
            if numRead > 5:
                raise Exception('varint is too big')
            if (read & 0x80) == 0:
                break
        return result


# uint4 nibble helpers (npm 'uint4', used by the 1.8 section format)
def _readUInt4LE(buf, cursor):
    nibble_index = round(cursor * 2)
    byte_index = nibble_index // 2
    byte = buf[byte_index]
    return (byte & 0x0F) if nibble_index % 2 == 0 else ((byte >> 4) & 0x0F)


def _writeUInt4LE(buf, value, cursor):
    nibble_index = round(cursor * 2)
    byte_index = nibble_index // 2
    if nibble_index % 2 == 0:
        buf[byte_index] = (buf[byte_index] & 0xF0) | (value & 0x0F)
    else:
        buf[byte_index] = (buf[byte_index] & 0x0F) | ((value & 0x0F) << 4)


def _mask32(v):
    return v & 0xFFFFFFFF


def _to_signed32(v):
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


# common/BitArray.js (span-across-longs variant; used by CommonChunkSection, 1.13)
class BitArray:
    def __init__(self, options=None, _blank=False):
        if _blank:
            return
        data = options.get('data')
        capacity = options['capacity']
        bitsPerValue = options['bitsPerValue']
        if data is None:
            data = [0] * (math.ceil((capacity * bitsPerValue) / 64) * 2)
        self.data = list(data)
        self.capacity = capacity
        self.bitsPerValue = bitsPerValue
        self.valueMask = (1 << bitsPerValue) - 1

    def toJson(self):
        return {'data': list(self.data), 'capacity': self.capacity,
                'bitsPerValue': self.bitsPerValue, 'valueMask': self.valueMask}

    @staticmethod
    def fromJson(j):
        return BitArray(j)

    def toArray(self):
        return [self.get(i) for i in range(self.capacity)]

    @staticmethod
    def fromArray(array, bitsPerValue):
        data = []
        i = 0
        curLong = 0
        curBit = 0
        while i < len(array):
            curLong |= array[i] << curBit
            curBit += bitsPerValue
            if curBit > 32:
                data.append(_mask32(curLong))
                curBit -= 32
                curLong = array[i] >> (bitsPerValue - curBit)
            i += 1
        if curBit > 0:
            data.append(_mask32(curLong))
        bitarray = BitArray(_blank=True)
        bitarray.data = data
        bitarray.capacity = len(array)
        bitarray.bitsPerValue = bitsPerValue
        bitarray.valueMask = (1 << bitsPerValue) - 1
        return bitarray

    def get(self, index):
        bitIndex = index * self.bitsPerValue
        startLongIndex = bitIndex >> 5
        startLong = self.data[startLongIndex]
        indexInStartLong = bitIndex & 31
        result = startLong >> indexInStartLong
        endBitOffset = indexInStartLong + self.bitsPerValue
        if endBitOffset > 32:
            endLong = self.data[startLongIndex + 1]
            result |= endLong << (32 - indexInStartLong)
        return result & self.valueMask

    def set(self, index, value):
        bitIndex = index * self.bitsPerValue
        startLongIndex = bitIndex >> 5
        indexInStartLong = bitIndex & 31
        self.data[startLongIndex] = _mask32(
            (self.data[startLongIndex] & ~(self.valueMask << indexInStartLong))
            | ((value & self.valueMask) << indexInStartLong))
        endBitOffset = indexInStartLong + self.bitsPerValue
        if endBitOffset > 32:
            self.data[startLongIndex + 1] = _mask32(
                (self.data[startLongIndex + 1] & ~((1 << (endBitOffset - 32)) - 1))
                | (value >> (32 - indexInStartLong)))

    def resizeTo(self, newBitsPerValue):
        newArr = BitArray({'bitsPerValue': newBitsPerValue, 'capacity': self.capacity})
        for i in range(self.capacity):
            value = self.get(i)
            if neededBits(value) > newBitsPerValue:
                raise Exception("existing value in BitArray can't fit in new bits per value")
            newArr.set(i, value)
        return newArr

    def length(self):
        return len(self.data) // 2

    def readBuffer(self, smartBuffer, size=None):
        if size is None:
            size = len(self.data)
        if size != len(self.data):
            self.data = [0] * size
            return
        for i in range(0, len(self.data), 2):
            self.data[i + 1] = smartBuffer.readUInt32BE()
            self.data[i] = smartBuffer.readUInt32BE()
        return self

    def writeBuffer(self, smartBuffer):
        for i in range(0, len(self.data), 2):
            smartBuffer.writeUInt32BE(self.data[i + 1])
            smartBuffer.writeUInt32BE(self.data[i])
        return self

    def getBitsPerValue(self):
        return self.bitsPerValue


# common/BitArrayNoSpan.js (used by PaletteContainer, 1.18+)
class BitArrayNoSpan:
    def __init__(self, options=None, _blank=False):
        if _blank:
            return
        bitsPerValue = options['bitsPerValue']
        capacity = options['capacity']
        valuesPerLong = 64 // bitsPerValue
        bufferSize = math.ceil(capacity / valuesPerLong) * 2
        data = options.get('data')
        self.data = list(data) if data is not None else [0] * bufferSize
        self.capacity = capacity
        self.bitsPerValue = bitsPerValue
        self.valuesPerLong = valuesPerLong
        self.valueMask = (1 << bitsPerValue) - 1

    def toJson(self):
        return {'data': list(self.data), 'capacity': self.capacity, 'bitsPerValue': self.bitsPerValue,
                'valuesPerLong': self.valuesPerLong, 'valueMask': self.valueMask}

    @staticmethod
    def fromJson(j):
        return BitArrayNoSpan(j)

    def toArray(self):
        return [self.get(i) for i in range(self.capacity)]

    @staticmethod
    def fromArray(array, bitsPerValue):
        bitarray = BitArrayNoSpan({'capacity': len(array), 'bitsPerValue': bitsPerValue})
        for i, v in enumerate(array):
            bitarray.set(i, v)
        return bitarray

    def toLongArray(self):
        # [[MSB, LSB]] as signed 32-bit halves
        return [[_to_signed32(self.data[i + 1]), _to_signed32(self.data[i])]
               for i in range(0, len(self.data), 2)]

    @staticmethod
    def fromLongArray(array, bitsPerValue):
        # `array` is a plain list of Python ints (each a full 64-bit signed
        # long, straight from this port's native 'i64' decode) - not the
        # JS-style [hi32, lo32] pair representation JS needs to avoid
        # precision loss on values that don't fit in a double. Split each
        # value into its low/high 32-bit halves directly.
        bitArray = BitArrayNoSpan({'capacity': (64 // bitsPerValue) * len(array), 'bitsPerValue': bitsPerValue})
        for i, value in enumerate(array):
            j = i * 2
            unsignedValue = value & 0xFFFFFFFFFFFFFFFF
            bitArray.data[j] = _mask32(unsignedValue)
            bitArray.data[j + 1] = _mask32(unsignedValue >> 32)
        return bitArray

    def get(self, index):
        # JS reads past the end of `data` as `undefined`, and `undefined >>> n`
        # coerces to 0 -- mirror that instead of raising IndexError (light masks
        # off the wire are often shorter than the section count).
        def _at(i):
            return self.data[i] if i < len(self.data) else 0
        startLongIndex = index // self.valuesPerLong
        indexInLong = (index - startLongIndex * self.valuesPerLong) * self.bitsPerValue
        if indexInLong >= 32:
            indexInStartLong = indexInLong - 32
            startLong = _at(startLongIndex * 2 + 1)
            return (startLong >> indexInStartLong) & self.valueMask
        startLong = _at(startLongIndex * 2)
        indexInStartLong = indexInLong
        result = startLong >> indexInStartLong
        endBitOffset = indexInStartLong + self.bitsPerValue
        if endBitOffset > 32:
            endLong = _at(startLongIndex * 2 + 1)
            result |= endLong << (32 - indexInStartLong)
        return result & self.valueMask

    def set(self, index, value):
        startLongIndex = index // self.valuesPerLong
        indexInLong = (index - startLongIndex * self.valuesPerLong) * self.bitsPerValue
        if indexInLong >= 32:
            indexInStartLong = indexInLong - 32
            self.data[startLongIndex * 2 + 1] = _mask32(
                (self.data[startLongIndex * 2 + 1] & ~(self.valueMask << indexInStartLong))
                | ((value & self.valueMask) << indexInStartLong))
            return
        indexInStartLong = indexInLong
        self.data[startLongIndex * 2] = _mask32(
            (self.data[startLongIndex * 2] & ~(self.valueMask << indexInStartLong))
            | ((value & self.valueMask) << indexInStartLong))
        endBitOffset = indexInStartLong + self.bitsPerValue
        if endBitOffset > 32:
            self.data[startLongIndex * 2 + 1] = _mask32(
                (self.data[startLongIndex * 2 + 1] & ~((1 << (endBitOffset - 32)) - 1))
                | (value >> (32 - indexInStartLong)))

    def resize(self, newCapacity):
        newArr = BitArrayNoSpan({'bitsPerValue': self.bitsPerValue, 'capacity': newCapacity})
        for i in range(min(newCapacity, self.capacity)):
            newArr.set(i, self.get(i))
        return newArr

    def resizeTo(self, newBitsPerValue):
        newArr = BitArrayNoSpan({'bitsPerValue': newBitsPerValue, 'capacity': self.capacity})
        for i in range(self.capacity):
            value = self.get(i)
            if neededBits(value) > newBitsPerValue:
                raise Exception("existing value in BitArray can't fit in new bits per value")
            newArr.set(i, value)
        return newArr

    def length(self):
        return len(self.data) // 2

    def readBuffer(self, smartBuffer, size=None):
        if size is None:
            size = len(self.data)
        if not isinstance(size, int) or size < 0 or size > 1000000:
            size = len(self.data)
        if size != len(self.data):
            self.data = [0] * size
            for i in range(0, size, 2):
                self.data[i + 1] = smartBuffer.readUInt32BE()
                self.data[i] = smartBuffer.readUInt32BE()
            return
        for i in range(0, len(self.data), 2):
            self.data[i + 1] = smartBuffer.readUInt32BE()
            self.data[i] = smartBuffer.readUInt32BE()
        return self

    def writeBuffer(self, smartBuffer):
        for i in range(0, len(self.data), 2):
            smartBuffer.writeUInt32BE(self.data[i + 1])
            smartBuffer.writeUInt32BE(self.data[i])
        return self

    def getBitsPerValue(self):
        return self.bitsPerValue


# common/PaletteContainer.js
class DirectPaletteContainer:
    def __init__(self, options=None):
        options = options or {}
        self.noSizePrefix = options.get('noSizePrefix')
        self.data = BitArrayNoSpan({
            'bitsPerValue': options.get('bitsPerValue', GLOBAL_BITS_PER_BLOCK),
            'capacity': options.get('capacity', BLOCK_SECTION_VOLUME),
        })

    def get(self, index):
        return self.data.get(index)

    def set(self, index, value):
        self.data.set(index, value)
        return self

    def write(self, smartBuffer):
        smartBuffer.writeUInt8(self.data.bitsPerValue)
        if not self.noSizePrefix:
            varInt.write(smartBuffer, self.data.length())
        self.data.writeBuffer(smartBuffer)

    def readBuffer(self, smartBuffer, bitsPerValue):
        longs = (math.ceil(self.data.capacity / (64 // bitsPerValue)) if self.noSizePrefix
                else varInt.read(smartBuffer))
        self.data.readBuffer(smartBuffer, longs * 2)
        return self


class IndirectPaletteContainer:
    def __init__(self, options=None):
        options = options or {}
        self.noSizePrefix = options.get('noSizePrefix')
        self.data = options.get('data') or BitArrayNoSpan({
            'bitsPerValue': options.get('bitsPerValue', MIN_BITS_PER_BLOCK),
            'capacity': options.get('capacity', BLOCK_SECTION_VOLUME),
        })
        self.palette = options.get('palette') if options.get('palette') is not None else [0]
        self.maxBits = options.get('maxBits', MAX_BITS_PER_BLOCK)
        self.maxBitsPerBlock = options.get('maxBitsPerBlock', MAX_BITS_PER_BLOCK)

    def get(self, index):
        return self.palette[self.data.get(index)]

    def set(self, index, value):
        try:
            paletteIndex = self.palette.index(value)
        except ValueError:
            paletteIndex = len(self.palette)
            self.palette.append(value)
            bitsPerValue = neededBits(paletteIndex)
            if bitsPerValue > self.data.bitsPerValue:
                if bitsPerValue <= self.maxBits:
                    self.data = self.data.resizeTo(bitsPerValue)
                else:
                    return self.convertToDirect(self.maxBitsPerBlock).set(index, value)
        self.data.set(index, paletteIndex)
        return self

    def convertToDirect(self, bitsPerValue=None):
        direct = DirectPaletteContainer({
            'noSizePrefix': self.noSizePrefix,
            'bitsPerValue': bitsPerValue if bitsPerValue is not None else GLOBAL_BITS_PER_BLOCK,
            'capacity': self.data.capacity,
        })
        for i in range(self.data.capacity):
            direct.data.set(i, self.get(i))
        return direct

    def write(self, smartBuffer):
        smartBuffer.writeUInt8(self.data.bitsPerValue)
        varInt.write(smartBuffer, len(self.palette))
        for paletteElement in self.palette:
            varInt.write(smartBuffer, paletteElement)
        if not self.noSizePrefix:
            varInt.write(smartBuffer, self.data.length())
        self.data.writeBuffer(smartBuffer)

    def readBuffer(self, smartBuffer, bitsPerValue):
        longs = (math.ceil(self.data.capacity / (64 // bitsPerValue)) if self.noSizePrefix
                else varInt.read(smartBuffer))
        self.data.readBuffer(smartBuffer, longs * 2)
        return self


class SingleValueContainer:
    def __init__(self, options=None):
        options = options or {}
        self.noSizePrefix = options.get('noSizePrefix')
        self.value = options.get('value', 0)
        self.bitsPerValue = options.get('bitsPerValue', MIN_BITS_PER_BLOCK)
        self.capacity = options.get('capacity', BLOCK_SECTION_VOLUME)
        self.maxBits = options.get('maxBits', MAX_BITS_PER_BLOCK)
        self.maxBitsPerBlock = options.get('maxBitsPerBlock', MAX_BITS_PER_BLOCK)

    def get(self, index):
        return self.value

    def set(self, index, value):
        if value == self.value:
            return self
        data = BitArrayNoSpan({'bitsPerValue': self.bitsPerValue, 'capacity': self.capacity})
        data.set(index, 1)
        return IndirectPaletteContainer({
            'noSizePrefix': self.noSizePrefix, 'data': data,
            'palette': [self.value, value], 'capacity': self.capacity,
            'bitsPerValue': self.bitsPerValue, 'maxBits': self.maxBits,
            'maxBitsPerBlock': self.maxBitsPerBlock,
        })

    def write(self, smartBuffer):
        smartBuffer.writeUInt8(0)
        varInt.write(smartBuffer, self.value)
        if not self.noSizePrefix:
            smartBuffer.writeUInt8(0)


def _paletteContainer_fromJson(parsed):
    t = parsed.get('type')
    if t == 'direct':
        c = DirectPaletteContainer({'noSizePrefix': parsed.get('noSizePrefix')})
        c.data = BitArrayNoSpan.fromJson(parsed['data'])
        return c
    elif t == 'indirect':
        return IndirectPaletteContainer({
            'noSizePrefix': parsed.get('noSizePrefix'), 'palette': parsed['palette'],
            'maxBits': parsed.get('maxBits'), 'data': BitArrayNoSpan.fromJson(parsed['data']),
            'maxBitsPerBlock': parsed.get('maxBitsPerBlock'),
        })
    elif t == 'single':
        return SingleValueContainer(parsed)
    return None


# common/PaletteChunkSection.js (post-1.18 block sections)
def _getBlockIndex(pos):
    return (_py(pos) << 8) | (_pz(pos) << 4) | _px(pos)


class PaletteChunkSection:
    def __init__(self, options=None):
        options = options or {}
        self.noSizePrefix = options.get('noSizePrefix')
        self.data = options.get('data')
        if self.data is None:
            value = options.get('singleValue', 0)
            self.data = SingleValueContainer({
                'value': value, 'bitsPerValue': MIN_BITS_PER_BLOCK, 'capacity': BLOCK_SECTION_VOLUME,
                'maxBits': MAX_BITS_PER_BLOCK,
                'maxBitsPerBlock': options.get('maxBitsPerBlock', GLOBAL_BITS_PER_BLOCK),
                'noSizePrefix': self.noSizePrefix,
            })
            self.solidBlockCount = BLOCK_SECTION_VOLUME if value else 0
        else:
            self.solidBlockCount = options.get('solidBlockCount', 0)
            if options.get('solidBlockCount') is None:
                self.solidBlockCount = sum(1 for i in range(BLOCK_SECTION_VOLUME) if self.data.get(i))
        self.palette = getattr(self.data, 'palette', None)

    def get(self, pos):
        return self.data.get(_getBlockIndex(pos))

    def set(self, pos, stateId):
        blockIndex = _getBlockIndex(pos)
        oldBlock = self.get(pos)
        if stateId == 0 and oldBlock != 0:
            self.solidBlockCount -= 1
        elif stateId != 0 and oldBlock == 0:
            self.solidBlockCount += 1
        self.data = self.data.set(blockIndex, stateId)
        self.palette = getattr(self.data, 'palette', None)

    def isEmpty(self):
        return self.solidBlockCount == 0

    def write(self, smartBuffer):
        smartBuffer.writeInt16BE(self.solidBlockCount)
        self.data.write(smartBuffer)

    @staticmethod
    def fromLocalPalette(data, palette, noSizePrefix=None):
        if len(palette) == 1:
            container = SingleValueContainer({
                'noSizePrefix': noSizePrefix, 'value': palette[0],
                'bitsPerValue': MIN_BITS_PER_BLOCK, 'capacity': BIOME_SECTION_VOLUME,
                'maxBits': MAX_BITS_PER_BLOCK,
            })
        else:
            container = IndirectPaletteContainer({'noSizePrefix': noSizePrefix, 'data': data, 'palette': palette})
        return PaletteChunkSection({'noSizePrefix': noSizePrefix, 'data': container})

    @staticmethod
    def read(smartBuffer, maxBitsPerBlock=GLOBAL_BITS_PER_BLOCK, noSizePrefix=None):
        solidBlockCount = smartBuffer.readInt16BE()
        bitsPerBlock = smartBuffer.readUInt8()
        if bitsPerBlock > 16:
            raise Exception(f'Bits per block is too big: {bitsPerBlock}')
        if bitsPerBlock == 0:
            section = PaletteChunkSection({
                'noSizePrefix': noSizePrefix, 'solidBlockCount': solidBlockCount,
                'singleValue': varInt.read(smartBuffer), 'maxBitsPerBlock': maxBitsPerBlock,
            })
            if not noSizePrefix:
                smartBuffer.readUInt8()
            return section
        if bitsPerBlock > MAX_BITS_PER_BLOCK:
            data = DirectPaletteContainer({
                'noSizePrefix': noSizePrefix, 'bitsPerValue': maxBitsPerBlock, 'capacity': BLOCK_SECTION_VOLUME,
            }).readBuffer(smartBuffer, bitsPerBlock)
            return PaletteChunkSection({'noSizePrefix': noSizePrefix, 'solidBlockCount': solidBlockCount, 'data': data})
        palette = [varInt.read(smartBuffer) for _ in range(varInt.read(smartBuffer))]
        data = IndirectPaletteContainer({
            'noSizePrefix': noSizePrefix, 'bitsPerValue': bitsPerBlock, 'capacity': BLOCK_SECTION_VOLUME,
            'maxBits': MAX_BITS_PER_BLOCK, 'maxBitsPerBlock': maxBitsPerBlock, 'palette': palette,
        }).readBuffer(smartBuffer, bitsPerBlock)
        return PaletteChunkSection({'noSizePrefix': noSizePrefix, 'solidBlockCount': solidBlockCount, 'data': data})


# common/PaletteBiome.js (post-1.18 biome sections)
def _getBiomeIndex3(pos):
    return (_py(pos) << 4) | (_pz(pos) << 2) | _px(pos)


class PaletteBiomeSection:
    def __init__(self, options=None):
        options = options or {}
        self.noSizePrefix = options.get('noSizePrefix')
        self.data = options.get('data') or SingleValueContainer({
            'noSizePrefix': self.noSizePrefix, 'value': options.get('singleValue', 0),
            'bitsPerValue': MIN_BITS_PER_BIOME, 'capacity': BIOME_SECTION_VOLUME, 'maxBits': MAX_BITS_PER_BIOME,
        })

    def get(self, pos):
        return self.data.get(_getBiomeIndex3(pos))

    def set(self, pos, biomeId):
        self.data = self.data.set(_getBiomeIndex3(pos), biomeId)

    @staticmethod
    def fromLocalPalette(palette, data, noSizePrefix=None):
        if len(palette) == 1:
            container = SingleValueContainer({
                'noSizePrefix': noSizePrefix, 'value': palette[0],
                'bitsPerValue': MIN_BITS_PER_BIOME, 'capacity': BIOME_SECTION_VOLUME, 'maxBits': MAX_BITS_PER_BIOME,
            })
        else:
            container = IndirectPaletteContainer({'noSizePrefix': noSizePrefix, 'palette': palette, 'data': data})
        return PaletteBiomeSection({'noSizePrefix': noSizePrefix, 'data': container})

    def write(self, smartBuffer):
        self.data.write(smartBuffer)

    @staticmethod
    def read(smartBuffer, maxBitsPerBiome=GLOBAL_BITS_PER_BIOME, noSizePrefix=None):
        bitsPerBiome = smartBuffer.readUInt8()
        if bitsPerBiome > 8:
            raise Exception(f'Bits per biome is too big: {bitsPerBiome}')
        if bitsPerBiome == 0:
            section = PaletteBiomeSection({'noSizePrefix': noSizePrefix, 'singleValue': varInt.read(smartBuffer)})
            if not noSizePrefix:
                smartBuffer.readUInt8()
            return section
        if bitsPerBiome > MAX_BITS_PER_BIOME:
            data = DirectPaletteContainer({
                'noSizePrefix': noSizePrefix, 'bitsPerValue': maxBitsPerBiome, 'capacity': BIOME_SECTION_VOLUME,
            }).readBuffer(smartBuffer, bitsPerBiome)
            return PaletteBiomeSection({'noSizePrefix': noSizePrefix, 'data': data})
        palette = [varInt.read(smartBuffer) for _ in range(varInt.read(smartBuffer))]
        data = IndirectPaletteContainer({
            'noSizePrefix': noSizePrefix, 'bitsPerValue': bitsPerBiome, 'capacity': BIOME_SECTION_VOLUME,
            'maxBits': MAX_BITS_PER_BIOME, 'palette': palette,
        }).readBuffer(smartBuffer, bitsPerBiome)
        return PaletteBiomeSection({'data': data})


# common/CommonChunkColumn.js
def _posKey(pos):
    return f"{_px(pos)},{_py(pos)},{_pz(pos)}"


class CommonChunkColumn:
    def __init__(self, registry):
        self.registry = registry
        self.blockEntities = {}
        self.minY = 0

    def getSection(self, pos):
        return self.sections[(_py(pos) - self.minY) >> 4]

    def getSectionAtIndex(self, index):
        minY = self.minY >> 4
        return self.sections[index - minY]

    def getBiomeId(self, pos):
        return self.getBiome(pos)

    def setBiomeId(self, pos, biome):
        self.setBiome(pos, biome)

    def getBiomeData(self, pos):
        biome = self.getBiome(pos)
        return self.registry[biome]

    def getBiomeColor(self, pos):
        color = self.getBiomeData(pos)['color']
        r = color >> 16
        g = (color >> 8) & 0xFF
        b = color & 0xFF
        return {'r': r, 'g': g, 'b': b}

    def setBiomeColor(self, *args):
        raise Exception('Cannot change biome color, update the biome instead')

    def getBlockEntity(self, pos):
        return self.blockEntities.get(_posKey(pos))

    def setBlockEntity(self, pos, tag):
        self.blockEntities[_posKey(pos)] = tag

    def removeBlockEntity(self, pos):
        self.blockEntities.pop(_posKey(pos), None)

    def loadBlockEntities(self, entities):
        for entity in entities:
            v = entity['value']
            self.setBlockEntity({'x': v['x']['value'] >> 4, 'y': v['y']['value'], 'z': v['z']['value'] >> 4}, entity)


# common/CommonChunkSection.js (legacy palette section factory, used by 1.13)
def _commonChunkSection_factory(BitArrayCls):
    class ChunkSection:
        def __init__(self, options=None):
            options = dict(options or {})
            if 'solidBlockCount' not in options:
                solidBlockCount = 0
                if options.get('data'):
                    for i in range(BLOCK_SECTION_VOLUME):
                        if options['data'].get(i) != 0:
                            solidBlockCount += 1
                options['solidBlockCount'] = solidBlockCount
            if not options.get('data'):
                options['data'] = BitArrayCls({'bitsPerValue': 4, 'capacity': BLOCK_SECTION_VOLUME})
            if options.get('palette') is None and 'palette' not in options:
                options['palette'] = [0]

            self.data = options['data']
            self.palette = options.get('palette', [0])
            self.isDirty = False
            self.solidBlockCount = options['solidBlockCount']
            self.maxBitsPerBlock = options.get('maxBitsPerBlock') or GLOBAL_BITS_PER_BLOCK

        def getBlock(self, pos):
            stateId = self.data.get(_getBlockIndex(pos))
            if self.palette is not None:
                stateId = self.palette[stateId]
            return stateId

        def setBlock(self, pos, stateId):
            blockIndex = _getBlockIndex(pos)
            if self.palette is not None:
                try:
                    palettedIndex = self.palette.index(stateId)
                except ValueError:
                    self.palette.append(stateId)
                    palettedIndex = len(self.palette) - 1
                    bitsPerValue = neededBits(palettedIndex)
                    if bitsPerValue > self.data.getBitsPerValue():
                        if bitsPerValue <= MAX_BITS_PER_BLOCK:
                            self.data = self.data.resizeTo(bitsPerValue)
                        else:
                            newData = BitArrayCls({'bitsPerValue': self.maxBitsPerBlock, 'capacity': BLOCK_SECTION_VOLUME})
                            for i in range(BLOCK_SECTION_VOLUME):
                                newData.set(i, self.palette[self.data.get(i)])
                            self.palette = None
                            palettedIndex = stateId
                            self.data = newData
            else:
                palettedIndex = stateId

            oldBlock = self.getBlock(pos)
            if stateId == 0 and oldBlock != 0:
                self.solidBlockCount -= 1
            elif stateId != 0 and oldBlock == 0:
                self.solidBlockCount += 1
            self.data.set(blockIndex, palettedIndex)

        def isEmpty(self):
            return self.solidBlockCount == 0

        def write(self, smartBuffer):
            smartBuffer.writeInt16BE(self.solidBlockCount)
            smartBuffer.writeUInt8(self.data.getBitsPerValue())
            if self.palette is not None:
                varInt.write(smartBuffer, len(self.palette))
                for paletteElement in self.palette:
                    varInt.write(smartBuffer, paletteElement)
            varInt.write(smartBuffer, self.data.length())
            self.data.writeBuffer(smartBuffer)

    return ChunkSection


# pc/1.13/ChunkSection.js (adds per-section block/sky light, unlike Common*)
_GLOBAL_BITS_PER_BLOCK_113 = 13


class ChunkSection113:
    def __init__(self, options=None):
        options = dict(options or {})
        if 'solidBlockCount' not in options:
            solidBlockCount = 0
            if options.get('data'):
                for i in range(BLOCK_SECTION_VOLUME):
                    if options['data'].get(i) != 0:
                        solidBlockCount += 1
            options['solidBlockCount'] = solidBlockCount
        if not options.get('data'):
            options['data'] = BitArray({'bitsPerValue': 4, 'capacity': BLOCK_SECTION_VOLUME})
        if 'palette' not in options:
            options['palette'] = [0]
        if not options.get('blockLight'):
            options['blockLight'] = BitArray({'bitsPerValue': 4, 'capacity': BLOCK_SECTION_VOLUME})
        if 'skyLight' not in options:
            options['skyLight'] = BitArray({'bitsPerValue': 4, 'capacity': BLOCK_SECTION_VOLUME})

        self.data = options['data']
        self.palette = options['palette']
        self.isDirty = False
        self.blockLight = options['blockLight']
        self.skyLight = options['skyLight']
        self.solidBlockCount = options['solidBlockCount']
        self.maxBitsPerBlock = options.get('maxBitsPerBlock') or _GLOBAL_BITS_PER_BLOCK_113

    def getBlock(self, pos):
        stateId = self.data.get(_getBlockIndex(pos))
        if self.palette is not None:
            stateId = self.palette[stateId]
        return stateId

    def setBlock(self, pos, stateId):
        blockIndex = _getBlockIndex(pos)
        if self.palette is not None:
            try:
                palettedIndex = self.palette.index(stateId)
            except ValueError:
                self.palette.append(stateId)
                palettedIndex = len(self.palette) - 1
                bitsPerValue = neededBits(palettedIndex)
                if bitsPerValue > self.data.getBitsPerValue():
                    if bitsPerValue <= MAX_BITS_PER_BLOCK:
                        self.data = self.data.resizeTo(bitsPerValue)
                    else:
                        newData = BitArray({'bitsPerValue': self.maxBitsPerBlock, 'capacity': BLOCK_SECTION_VOLUME})
                        for i in range(BLOCK_SECTION_VOLUME):
                            newData.set(i, self.palette[self.data.get(i)])
                        self.palette = None
                        palettedIndex = stateId
                        self.data = newData
        else:
            palettedIndex = stateId

        oldBlock = self.getBlock(pos)
        if stateId == 0 and oldBlock != 0:
            self.solidBlockCount -= 1
        elif stateId != 0 and oldBlock == 0:
            self.solidBlockCount += 1
        self.data.set(blockIndex, palettedIndex)

    def getBlockLight(self, pos):
        return self.blockLight.get(_getBlockIndex(pos))

    def getSkyLight(self, pos):
        return self.skyLight.get(_getBlockIndex(pos)) if self.skyLight else 0

    def setBlockLight(self, pos, light):
        return self.blockLight.set(_getBlockIndex(pos), light)

    def setSkyLight(self, pos, light):
        return self.skyLight.set(_getBlockIndex(pos), light) if self.skyLight else 0

    def isEmpty(self):
        return self.solidBlockCount == 0

    def write(self, smartBuffer):
        smartBuffer.writeUInt8(self.data.getBitsPerValue())
        if self.palette is not None:
            varInt.write(smartBuffer, len(self.palette))
            for paletteElement in self.palette:
                varInt.write(smartBuffer, paletteElement)
        varInt.write(smartBuffer, self.data.length())
        self.data.writeBuffer(smartBuffer)
        self.blockLight.writeBuffer(smartBuffer)
        if self.skyLight is not None:
            self.skyLight.writeBuffer(smartBuffer)


def _toSectionPos(pos):
    return {'x': _px(pos), 'y': _py(pos) & 15, 'z': _pz(pos)}


def _getBiomeIndex2(pos):
    return (_pz(pos) * 16) | _px(pos)


def _chunkColumn113_factory(Block, mcData):
    maxBitsPerBlock113 = neededBits(max((b['maxStateId'] for b in mcData.blocks.values()), default=0))

    class ChunkColumn113(CommonChunkColumn):
        section = ChunkSection113

        def __init__(self, options=None):
            super().__init__(mcData)
            self.sectionMask = 0
            self.skyLightSent = True
            self.sections = [None] * NUM_SECTIONS
            self.biomes = [1] * (SECTION_WIDTH * SECTION_WIDTH)
            self.maxBitsPerBlock = maxBitsPerBlock113

        def initialize(self, func):
            for y in range(CHUNK_HEIGHT):
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        block = func(x, y, z)
                        if block is None:
                            continue
                        self.setBlock({'x': x, 'y': y, 'z': z}, block)

        def getBlock(self, pos):
            section = self.sections[_py(pos) >> 4]
            biome = self.getBiome(pos)
            if not section:
                return Block.fromStateId(0, biome)
            stateId = section.getBlock(_toSectionPos(pos))
            block = Block.fromStateId(stateId, biome)
            block.light = self.getBlockLight(pos)
            block.skyLight = self.getSkyLight(pos)
            block.entity = self.getBlockEntity(pos)
            return block

        def setBlock(self, pos, block):
            if getattr(block, 'stateId', None) is not None:
                self.setBlockStateId(pos, block.stateId)
            if getattr(block, 'biome', None) is not None:
                self.setBiome(pos, block.biome.id)
            if getattr(block, 'skyLight', None) is not None and self.skyLightSent:
                self.setSkyLight(pos, block.skyLight)
            if getattr(block, 'light', None) is not None:
                self.setBlockLight(pos, block.light)
            if getattr(block, 'entity', None):
                self.setBlockEntity(pos, block.entity)
            else:
                self.removeBlockEntity(pos)

        def getBlockType(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['id']

        def getBlockData(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['metadata']

        def getBlockStateId(self, pos):
            section = self.sections[_py(pos) >> 4]
            return section.getBlock(_toSectionPos(pos)) if section else 0

        def getBlockLight(self, pos):
            section = self.sections[_py(pos) >> 4]
            return section.getBlockLight(_toSectionPos(pos)) if section else 15

        def getSkyLight(self, pos):
            section = self.sections[_py(pos) >> 4]
            return section.getSkyLight(_toSectionPos(pos)) if section else 15

        def getBiome(self, pos):
            return self.biomes[_getBiomeIndex2(pos)]

        def getBiomeColor(self, pos):
            return {'r': 0, 'g': 0, 'b': 0}

        def setBlockType(self, pos, id):
            self.setBlockStateId(pos, mcData.blocks[id]['minStateId'])

        def setBlockData(self, pos, data):
            self.setBlockStateId(pos, mcData.blocksByStateId[self.getBlockStateId(pos)]['minStateId'] + data)

        def setBlockStateId(self, pos, stateId):
            sectionIndex = _py(pos) >> 4
            if sectionIndex < 0 or sectionIndex >= 16:
                return
            section = self.sections[sectionIndex]
            if not section:
                if stateId == 0:
                    return
                section = ChunkSection113({'maxBitsPerBlock': self.maxBitsPerBlock})
                self.sectionMask |= 1 << sectionIndex
                self.sections[sectionIndex] = section
            section.setBlock(_toSectionPos(pos), stateId)

        def setBlockLight(self, pos, light):
            section = self.sections[_py(pos) >> 4]
            return section.setBlockLight(_toSectionPos(pos), light) if section else None

        def setSkyLight(self, pos, light):
            section = self.sections[_py(pos) >> 4]
            return section.setSkyLight(_toSectionPos(pos), light) if section else None

        def setBiome(self, pos, biome):
            self.biomes[_getBiomeIndex2(pos)] = biome

        def getMask(self):
            return self.sectionMask

        def dumpBiomes(self):
            pass

        def dumpLight(self):
            pass

        def loadLight(self):
            pass

        def loadBiomes(self):
            pass

        def dump(self):
            smartBuffer = _SmartBuffer()
            for section in self.sections:
                if section is not None and not section.isEmpty():
                    section.write(smartBuffer)
            for biome in self.biomes:
                smartBuffer.writeInt32BE(biome)
            return smartBuffer.toBuffer()

        def load(self, data, bitMap=0xFFFF, skyLightSent=True, fullChunk=True):
            reader = _SmartBuffer.fromBuffer(data)
            self.skyLightSent = skyLightSent
            self.sectionMask |= bitMap
            for y in range(NUM_SECTIONS):
                if not ((bitMap >> y) & 1):
                    continue
                bitsPerBlock = reader.readUInt8()
                if bitsPerBlock <= MAX_BITS_PER_BLOCK:
                    numPaletteItems = varInt.read(reader)
                    palette = [varInt.read(reader) for _ in range(numPaletteItems)]
                else:
                    palette = None

                dataArray = BitArray({
                    'bitsPerValue': self.maxBitsPerBlock if bitsPerBlock > MAX_BITS_PER_BLOCK else bitsPerBlock,
                    'capacity': 4096,
                })
                dataArray.readBuffer(reader, varInt.read(reader) * 2)

                blockLight = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                blockLight.readBuffer(reader)

                skyLight = None
                if skyLightSent:
                    skyLight = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                    skyLight.readBuffer(reader)

                self.sections[y] = ChunkSection113({
                    'data': dataArray, 'palette': palette, 'blockLight': blockLight,
                    'maxBitsPerBlock': self.maxBitsPerBlock,
                    'skyLight': skyLight if skyLightSent else None,
                })

            if fullChunk:
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        self.setBiome({'x': x, 'y': 0, 'z': z}, reader.readInt32BE())

    return ChunkColumn113


# pc/1.9/ChunkSection.js (covers 1.9, 1.10, 1.11, 1.12)
# Unlike 1.13, this format always includes the palette-length VarInt. ``load`` must
# consume the zero prefix used with the global palette.
_GLOBAL_BITS_PER_BLOCK_9 = 13


class ChunkSection9:
    def __init__(self, options=None):
        options = dict(options or {})
        if 'solidBlockCount' not in options:
            solidBlockCount = 0
            if options.get('data'):
                for i in range(BLOCK_SECTION_VOLUME):
                    if options['data'].get(i) != 0:
                        solidBlockCount += 1
            options['solidBlockCount'] = solidBlockCount
        if not options.get('data'):
            options['data'] = BitArray({'bitsPerValue': 4, 'capacity': BLOCK_SECTION_VOLUME})
        if 'palette' not in options:
            options['palette'] = [0]
        if not options.get('blockLight'):
            options['blockLight'] = BitArray({'bitsPerValue': 4, 'capacity': BLOCK_SECTION_VOLUME})
        if 'skyLight' not in options:
            options['skyLight'] = BitArray({'bitsPerValue': 4, 'capacity': BLOCK_SECTION_VOLUME})

        self.data = options['data']
        self.palette = options['palette']
        self.isDirty = False
        self.blockLight = options['blockLight']
        self.skyLight = options['skyLight']
        self.solidBlockCount = options['solidBlockCount']
        self.maxBitsPerBlock = options.get('maxBitsPerBlock') or _GLOBAL_BITS_PER_BLOCK_9

    def getBlock(self, pos):
        stateId = self.data.get(_getBlockIndex(pos))
        if self.palette is not None:
            stateId = self.palette[stateId]
        return stateId

    def setBlock(self, pos, stateId):
        blockIndex = _getBlockIndex(pos)
        if self.palette is not None:
            try:
                palettedIndex = self.palette.index(stateId)
            except ValueError:
                self.palette.append(stateId)
                palettedIndex = len(self.palette) - 1
                bitsPerValue = neededBits(palettedIndex)
                if bitsPerValue > self.data.getBitsPerValue():
                    if bitsPerValue <= MAX_BITS_PER_BLOCK:
                        self.data = self.data.resizeTo(bitsPerValue)
                    else:
                        newData = BitArray({'bitsPerValue': self.maxBitsPerBlock, 'capacity': BLOCK_SECTION_VOLUME})
                        for i in range(BLOCK_SECTION_VOLUME):
                            newData.set(i, self.palette[self.data.get(i)])
                        self.palette = None
                        palettedIndex = stateId
                        self.data = newData
        else:
            palettedIndex = stateId

        oldBlock = self.getBlock(pos)
        if stateId == 0 and oldBlock != 0:
            self.solidBlockCount -= 1
        elif stateId != 0 and oldBlock == 0:
            self.solidBlockCount += 1
        self.data.set(blockIndex, palettedIndex)

    def getBlockLight(self, pos):
        return self.blockLight.get(_getBlockIndex(pos))

    def getSkyLight(self, pos):
        return self.skyLight.get(_getBlockIndex(pos)) if self.skyLight else 0

    def setBlockLight(self, pos, light):
        return self.blockLight.set(_getBlockIndex(pos), light)

    def setSkyLight(self, pos, light):
        return self.skyLight.set(_getBlockIndex(pos), light) if self.skyLight else 0

    def isEmpty(self):
        return self.solidBlockCount == 0

    def write(self, smartBuffer):
        smartBuffer.writeUInt8(self.data.getBitsPerValue())
        if self.palette is not None:
            varInt.write(smartBuffer, len(self.palette))
            for paletteElement in self.palette:
                varInt.write(smartBuffer, paletteElement)
        else:
            varInt.write(smartBuffer, 0)  # write 0 length for missing palette
        varInt.write(smartBuffer, self.data.length())
        self.data.writeBuffer(smartBuffer)
        self.blockLight.writeBuffer(smartBuffer)
        if self.skyLight is not None:
            self.skyLight.writeBuffer(smartBuffer)


def _chunkColumn9_factory(Block, mcData):
    maxBitsPerBlock9 = neededBits(max((b['maxStateId'] for b in mcData.blocks.values()), default=0))

    class ChunkColumn9(CommonChunkColumn):
        section = ChunkSection9

        def __init__(self, options=None):
            super().__init__(mcData)
            self.sectionMask = 0
            self.skyLightSent = True
            self.sections = [None] * NUM_SECTIONS
            self.biomes = [1] * (SECTION_WIDTH * SECTION_WIDTH)
            self.maxBitsPerBlock = maxBitsPerBlock9

        def initialize(self, func):
            for y in range(CHUNK_HEIGHT):
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        block = func(x, y, z)
                        if block is None:
                            continue
                        self.setBlock({'x': x, 'y': y, 'z': z}, block)

        def getBlock(self, pos):
            block = Block(self.getBlockType(pos), self.getBiome(pos), self.getBlockData(pos))
            block.light = self.getBlockLight(pos)
            block.skyLight = self.getSkyLight(pos)
            block.entity = self.getBlockEntity(pos)
            return block

        def setBlock(self, pos, block):
            if getattr(block, 'type', None) is not None:
                self.setBlockType(pos, block.type)
            if getattr(block, 'metadata', None) is not None:
                self.setBlockData(pos, block.metadata)
            if getattr(block, 'biome', None) is not None:
                self.setBiome(pos, block.biome.id)
            if getattr(block, 'skyLight', None) is not None and self.skyLightSent:
                self.setSkyLight(pos, block.skyLight)
            if getattr(block, 'light', None) is not None:
                self.setBlockLight(pos, block.light)
            if getattr(block, 'entity', None):
                self.setBlockEntity(pos, block.entity)
            else:
                self.removeBlockEntity(pos)

        def getBlockType(self, pos):
            return self.getBlockStateId(pos) >> 4

        def getBlockData(self, pos):
            return self.getBlockStateId(pos) & 15

        def getBlockStateId(self, pos):
            section = self.sections[_py(pos) >> 4]
            return section.getBlock(_toSectionPos(pos)) if section else 0

        def getBlockLight(self, pos):
            section = self.sections[_py(pos) >> 4]
            return section.getBlockLight(_toSectionPos(pos)) if section else 15

        def getSkyLight(self, pos):
            section = self.sections[_py(pos) >> 4]
            return section.getSkyLight(_toSectionPos(pos)) if section else 15

        def getBiome(self, pos):
            return self.biomes[_getBiomeIndex2(pos)]

        def setBlockType(self, pos, id):
            data = self.getBlockData(pos)
            self.setBlockStateId(pos, (id << 4) | data)

        def setBlockData(self, pos, data):
            id = self.getBlockType(pos)
            self.setBlockStateId(pos, (id << 4) | data)

        def setBlockStateId(self, pos, stateId):
            sectionIndex = _py(pos) >> 4
            if sectionIndex < 0 or sectionIndex >= 16:
                return
            section = self.sections[sectionIndex]
            if not section:
                if stateId == 0:
                    return
                section = ChunkSection9({'maxBitsPerBlock': self.maxBitsPerBlock})
                self.sectionMask |= 1 << sectionIndex
                self.sections[sectionIndex] = section
            section.setBlock(_toSectionPos(pos), stateId)

        def setBlockLight(self, pos, light):
            section = self.sections[_py(pos) >> 4]
            return section.setBlockLight(_toSectionPos(pos), light) if section else None

        def setSkyLight(self, pos, light):
            section = self.sections[_py(pos) >> 4]
            return section.setSkyLight(_toSectionPos(pos), light) if section else None

        def setBiome(self, pos, biome):
            self.biomes[_getBiomeIndex2(pos)] = biome

        def getMask(self):
            return self.sectionMask

        def dumpBiomes(self):
            pass

        def dumpLight(self):
            pass

        def loadLight(self):
            pass

        def loadBiomes(self):
            pass

        def dump(self):
            smartBuffer = _SmartBuffer()
            for section in self.sections:
                if section is not None and not section.isEmpty():
                    section.write(smartBuffer)
            for biome in self.biomes:
                smartBuffer.writeUInt8(biome)  # 1.9-1.12: biomes are 1 byte (vs 4 in 1.13+)
            return smartBuffer.toBuffer()

        def load(self, data, bitMap=0xFFFF, skyLightSent=True, fullChunk=True):
            reader = _SmartBuffer.fromBuffer(data)
            self.skyLightSent = skyLightSent
            self.sectionMask |= bitMap
            for y in range(NUM_SECTIONS):
                if not ((bitMap >> y) & 1):
                    continue
                bitsPerBlock = reader.readUInt8()
                if bitsPerBlock <= MAX_BITS_PER_BLOCK:
                    numPaletteItems = varInt.read(reader)
                    palette = [varInt.read(reader) for _ in range(numPaletteItems)]
                else:
                    varInt.read(reader)  # consume the 0-length marker for the missing palette
                    palette = None

                dataArray = BitArray({
                    'bitsPerValue': self.maxBitsPerBlock if bitsPerBlock > MAX_BITS_PER_BLOCK else bitsPerBlock,
                    'capacity': 4096,
                })
                dataArray.readBuffer(reader, varInt.read(reader) * 2)

                blockLight = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                blockLight.readBuffer(reader)

                skyLight = None
                if skyLightSent:
                    skyLight = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                    skyLight.readBuffer(reader)

                self.sections[y] = ChunkSection9({
                    'data': dataArray, 'palette': palette, 'blockLight': blockLight,
                    'skyLight': skyLight if skyLightSent else None,
                    'maxBitsPerBlock': self.maxBitsPerBlock,
                })

            if fullChunk:
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        self.setBiome({'x': x, 'y': 0, 'z': z}, reader.readUInt8())  # 1 byte, not int32BE

    return ChunkColumn9


def _getLightSectionIndex14(pos):
    return math.floor(_py(pos) / 16) + 1


def _getSectionBlockIndex14(pos):
    return ((_py(pos) & 15) << 8) | (_pz(pos) << 4) | _px(pos)


# pc/1.14/ChunkColumn.js -- block sections use common/CommonChunkSection(BitArray)
# (span-based); light stored separately per-section (not embedded, unlike 1.9-1.13);
# biomes are a flat 16-entry array of ints, embedded in dump()/load() as int32BE
# (dumpBiomes/loadBiomes are no-op stubs, kept only for API compatibility).
def _chunkColumn14_factory(Block, mcData):
    ChunkSection = _commonChunkSection_factory(BitArray)
    maxBitsPerBlock14 = neededBits(max((b['maxStateId'] for b in mcData.blocks.values()), default=0))

    class ChunkColumn14(CommonChunkColumn):
        section = ChunkSection

        def __init__(self, options=None):
            super().__init__(mcData)
            self.sectionMask = 0
            self.sections = [None] * NUM_SECTIONS
            self.biomes = [1] * (SECTION_WIDTH * SECTION_WIDTH)
            self.skyLightMask = 0
            self.blockLightMask = 0
            self.skyLightSections = [None] * (NUM_SECTIONS + 2)
            self.blockLightSections = [None] * (NUM_SECTIONS + 2)
            self.maxBitsPerBlock = maxBitsPerBlock14

        def initialize(self, func):
            for y in range(CHUNK_HEIGHT):
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        block = func(x, y, z)
                        if block is None:
                            continue
                        self.setBlock({'x': x, 'y': y, 'z': z}, block)

        def getBlock(self, pos):
            section = self.sections[_py(pos) >> 4]
            biome = self.getBiome(pos)
            if not section:
                return Block.fromStateId(0, biome)
            stateId = section.getBlock(_toSectionPos(pos))
            block = Block.fromStateId(stateId, biome)
            block.light = self.getBlockLight(pos)
            block.skyLight = self.getSkyLight(pos)
            block.entity = self.getBlockEntity(pos)
            return block

        def setBlock(self, pos, block):
            if getattr(block, 'stateId', None) is not None:
                self.setBlockStateId(pos, block.stateId)
            if getattr(block, 'biome', None) is not None:
                self.setBiome(pos, block.biome.id)
            if getattr(block, 'skyLight', None) is not None:
                self.setSkyLight(pos, block.skyLight)
            if getattr(block, 'light', None) is not None:
                self.setBlockLight(pos, block.light)
            if getattr(block, 'entity', None):
                self.setBlockEntity(pos, block.entity)
            else:
                self.removeBlockEntity(pos)

        def getBlockType(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['id']

        def getBlockData(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['metadata']

        def getBlockStateId(self, pos):
            section = self.sections[_py(pos) >> 4]
            return section.getBlock(_toSectionPos(pos)) if section else 0

        def getBlockLight(self, pos):
            section = self.blockLightSections[_getLightSectionIndex14(pos)]
            return section.get(_getSectionBlockIndex14(pos)) if section else 0

        def getSkyLight(self, pos):
            section = self.skyLightSections[_getLightSectionIndex14(pos)]
            return section.get(_getSectionBlockIndex14(pos)) if section else 0

        def getBiome(self, pos):
            return self.biomes[_getBiomeIndex2(pos)]

        def getBiomeColor(self, pos):
            return {'r': 0, 'g': 0, 'b': 0}

        def setBlockType(self, pos, id):
            self.setBlockStateId(pos, mcData.blocks[id]['minStateId'])

        def setBlockData(self, pos, data):
            self.setBlockStateId(pos, mcData.blocksByStateId[self.getBlockStateId(pos)]['minStateId'] + data)

        def setBlockStateId(self, pos, stateId):
            sectionIndex = _py(pos) >> 4
            if sectionIndex < 0 or sectionIndex >= 16:
                return
            section = self.sections[sectionIndex]
            if not section:
                if stateId == 0:
                    return
                section = ChunkSection({'maxBitsPerBlock': self.maxBitsPerBlock})
                self.sectionMask |= 1 << sectionIndex
                self.sections[sectionIndex] = section
            section.setBlock(_toSectionPos(pos), stateId)

        def setBlockLight(self, pos, light):
            sectionIndex = _getLightSectionIndex14(pos)
            section = self.blockLightSections[sectionIndex]
            if section is None:
                if light == 0:
                    return
                section = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                self.blockLightMask |= 1 << sectionIndex
                self.blockLightSections[sectionIndex] = section
            section.set(_getSectionBlockIndex14(pos), light)

        def setSkyLight(self, pos, light):
            sectionIndex = _getLightSectionIndex14(pos)
            section = self.skyLightSections[sectionIndex]
            if section is None:
                if light == 0:
                    return
                section = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                self.skyLightMask |= 1 << sectionIndex
                self.skyLightSections[sectionIndex] = section
            section.set(_getSectionBlockIndex14(pos), light)

        def setBiome(self, pos, biome):
            self.biomes[_getBiomeIndex2(pos)] = biome

        def getMask(self):
            return self.sectionMask

        def dump(self):
            smartBuffer = _SmartBuffer()
            for section in self.sections:
                if section is not None and not section.isEmpty():
                    section.write(smartBuffer)
            for biome in self.biomes:
                smartBuffer.writeInt32BE(biome)
            return smartBuffer.toBuffer()

        def load(self, data, bitMap=0xFFFF, skyLightSent=True, fullChunk=True):
            reader = _SmartBuffer.fromBuffer(data)
            self.sectionMask |= bitMap
            for y in range(NUM_SECTIONS):
                if not ((bitMap >> y) & 1):
                    continue
                solidBlockCount = reader.readInt16BE()
                bitsPerBlock = reader.readUInt8()
                if bitsPerBlock <= MAX_BITS_PER_BLOCK:
                    numPaletteItems = varInt.read(reader)
                    palette = [varInt.read(reader) for _ in range(numPaletteItems)]
                else:
                    palette = None

                dataArray = BitArray({
                    'bitsPerValue': self.maxBitsPerBlock if bitsPerBlock > MAX_BITS_PER_BLOCK else bitsPerBlock,
                    'capacity': 4096,
                })
                dataArray.readBuffer(reader, varInt.read(reader) * 2)

                self.sections[y] = ChunkSection({
                    'data': dataArray, 'palette': palette, 'solidBlockCount': solidBlockCount,
                    'maxBitsPerBlock': self.maxBitsPerBlock,
                })

            if fullChunk:
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        self.setBiome({'x': x, 'y': 0, 'z': z}, reader.readInt32BE())

        def loadLight(self, data, skyLightMask, blockLightMask, emptySkyLightMask=0, emptyBlockLightMask=0):
            reader = _SmartBuffer.fromBuffer(data)

            self.skyLightMask |= skyLightMask
            for y in range(NUM_SECTIONS + 2):
                if not ((skyLightMask >> y) & 1):
                    continue
                varInt.read(reader)  # always 2048
                section = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                section.readBuffer(reader)
                self.skyLightSections[y] = section

            self.blockLightMask |= blockLightMask
            for y in range(NUM_SECTIONS + 2):
                if not ((blockLightMask >> y) & 1):
                    continue
                varInt.read(reader)  # always 2048
                section = BitArray({'bitsPerValue': 4, 'capacity': 4096})
                section.readBuffer(reader)
                self.blockLightSections[y] = section

        def dumpBiomes(self):
            pass

        def loadBiomes(self):
            pass

        def dumpLight(self):
            smartBuffer = _SmartBuffer()
            for section in self.skyLightSections:
                if section is not None:
                    varInt.write(smartBuffer, 2048)
                    section.writeBuffer(smartBuffer)
            for section in self.blockLightSections:
                if section is not None:
                    varInt.write(smartBuffer, 2048)
                    section.writeBuffer(smartBuffer)
            return smartBuffer.toBuffer()

    return ChunkColumn14


# pc/1.15/ChunkColumn.js -- block and light storage match 1.14; biomes use a
# separate 4x4x64 array handled by dumpBiomes()/loadBiomes().
def _getBiomeIndex15(pos):
    return (((_py(pos) >> 2) & 63) << 4) | (((_pz(pos) >> 2) & 3) << 2) | ((_px(pos) >> 2) & 3)


def _make_chunkColumn15_16_factory(BitArrayCls):
    def factory(Block, mcData):
        ChunkSection = _commonChunkSection_factory(BitArrayCls)
        maxBitsPerBlockX = neededBits(max((b['maxStateId'] for b in mcData.blocks.values()), default=0))

        class ChunkColumn1516(CommonChunkColumn):
            section = ChunkSection

            def __init__(self, options=None):
                super().__init__(mcData)
                self.sectionMask = 0
                self.sections = [None] * NUM_SECTIONS
                self.biomes = [127] * (4 * 4 * 64)
                self.skyLightMask = 0
                self.blockLightMask = 0
                self.skyLightSections = [None] * (NUM_SECTIONS + 2)
                self.blockLightSections = [None] * (NUM_SECTIONS + 2)
                self.maxBitsPerBlock = maxBitsPerBlockX

            def initialize(self, func):
                for y in range(CHUNK_HEIGHT):
                    for z in range(SECTION_WIDTH):
                        for x in range(SECTION_WIDTH):
                            block = func(x, y, z)
                            if block is None:
                                continue
                            self.setBlock({'x': x, 'y': y, 'z': z}, block)

            def getBlock(self, pos):
                section = self.sections[_py(pos) >> 4]
                biome = self.getBiome(pos)
                if not section:
                    return Block.fromStateId(0, biome)
                stateId = section.getBlock(_toSectionPos(pos))
                block = Block.fromStateId(stateId, biome)
                block.light = self.getBlockLight(pos)
                block.skyLight = self.getSkyLight(pos)
                block.entity = self.getBlockEntity(pos)
                return block

            def setBlock(self, pos, block):
                if getattr(block, 'stateId', None) is not None:
                    self.setBlockStateId(pos, block.stateId)
                if getattr(block, 'biome', None) is not None:
                    self.setBiome(pos, block.biome.id)
                if getattr(block, 'skyLight', None) is not None:
                    self.setSkyLight(pos, block.skyLight)
                if getattr(block, 'light', None) is not None:
                    self.setBlockLight(pos, block.light)
                if getattr(block, 'entity', None):
                    self.setBlockEntity(pos, block.entity)
                else:
                    self.removeBlockEntity(pos)

            def getBlockType(self, pos):
                return mcData.blocksByStateId[self.getBlockStateId(pos)]['id']

            def getBlockData(self, pos):
                return mcData.blocksByStateId[self.getBlockStateId(pos)]['metadata']

            def getBlockStateId(self, pos):
                section = self.sections[_py(pos) >> 4]
                return section.getBlock(_toSectionPos(pos)) if section else 0

            def getBlockLight(self, pos):
                section = self.blockLightSections[_getLightSectionIndex14(pos)]
                return section.get(_getSectionBlockIndex14(pos)) if section else 0

            def getSkyLight(self, pos):
                section = self.skyLightSections[_getLightSectionIndex14(pos)]
                return section.get(_getSectionBlockIndex14(pos)) if section else 0

            def getBiome(self, pos):
                if _py(pos) < 0 or _py(pos) >= 256:
                    return 0
                return self.biomes[_getBiomeIndex15(pos)]

            def setBlockType(self, pos, id):
                self.setBlockStateId(pos, mcData.blocks[id]['minStateId'])

            def setBlockData(self, pos, data):
                self.setBlockStateId(pos, mcData.blocksByStateId[self.getBlockStateId(pos)]['minStateId'] + data)

            def setBlockStateId(self, pos, stateId):
                sectionIndex = _py(pos) >> 4
                if sectionIndex < 0 or sectionIndex >= 16:
                    return
                section = self.sections[sectionIndex]
                if not section:
                    if stateId == 0:
                        return
                    section = ChunkSection({'maxBitsPerBlock': self.maxBitsPerBlock})
                    self.sectionMask |= 1 << sectionIndex
                    self.sections[sectionIndex] = section
                section.setBlock(_toSectionPos(pos), stateId)

            def setBlockLight(self, pos, light):
                sectionIndex = _getLightSectionIndex14(pos)
                section = self.blockLightSections[sectionIndex]
                if section is None:
                    if light == 0:
                        return
                    section = BitArrayCls({'bitsPerValue': 4, 'capacity': 4096})
                    self.blockLightMask |= 1 << sectionIndex
                    self.blockLightSections[sectionIndex] = section
                section.set(_getSectionBlockIndex14(pos), light)

            def setSkyLight(self, pos, light):
                sectionIndex = _getLightSectionIndex14(pos)
                section = self.skyLightSections[sectionIndex]
                if section is None:
                    if light == 0:
                        return
                    section = BitArrayCls({'bitsPerValue': 4, 'capacity': 4096})
                    self.skyLightMask |= 1 << sectionIndex
                    self.skyLightSections[sectionIndex] = section
                section.set(_getSectionBlockIndex14(pos), light)

            def setBiome(self, pos, biome):
                if _py(pos) < 0 or _py(pos) >= 256:
                    return
                self.biomes[_getBiomeIndex15(pos)] = biome

            def getMask(self):
                return self.sectionMask

            def dump(self):
                smartBuffer = _SmartBuffer()
                for section in self.sections:
                    if section is not None and not section.isEmpty():
                        section.write(smartBuffer)
                return smartBuffer.toBuffer()

            def loadBiomes(self, biomes):
                self.biomes = biomes

            def dumpBiomes(self, biomes=None):
                return self.biomes

            def load(self, data, bitMap=0xFFFF):
                reader = _SmartBuffer.fromBuffer(data)
                self.sectionMask |= bitMap
                for y in range(NUM_SECTIONS):
                    if not ((bitMap >> y) & 1):
                        continue
                    solidBlockCount = reader.readInt16BE()
                    bitsPerBlock = reader.readUInt8()
                    if bitsPerBlock <= MAX_BITS_PER_BLOCK:
                        numPaletteItems = varInt.read(reader)
                        palette = [varInt.read(reader) for _ in range(numPaletteItems)]
                    else:
                        palette = None

                    dataArray = BitArrayCls({
                        'bitsPerValue': self.maxBitsPerBlock if bitsPerBlock > MAX_BITS_PER_BLOCK else bitsPerBlock,
                        'capacity': 4096,
                    })
                    dataArray.readBuffer(reader, varInt.read(reader) * 2)

                    self.sections[y] = ChunkSection({
                        'data': dataArray, 'palette': palette, 'solidBlockCount': solidBlockCount,
                        'maxBitsPerBlock': self.maxBitsPerBlock,
                    })

            def loadLight(self, data, skyLightMask, blockLightMask, emptySkyLightMask=0, emptyBlockLightMask=0):
                reader = _SmartBuffer.fromBuffer(data)

                self.skyLightMask |= skyLightMask
                for y in range(NUM_SECTIONS + 2):
                    if not ((skyLightMask >> y) & 1):
                        continue
                    varInt.read(reader)  # always 2048
                    section = BitArrayCls({'bitsPerValue': 4, 'capacity': 4096})
                    section.readBuffer(reader)
                    self.skyLightSections[y] = section

                self.blockLightMask |= blockLightMask
                for y in range(NUM_SECTIONS + 2):
                    if not ((blockLightMask >> y) & 1):
                        continue
                    varInt.read(reader)  # always 2048
                    section = BitArrayCls({'bitsPerValue': 4, 'capacity': 4096})
                    section.readBuffer(reader)
                    self.blockLightSections[y] = section

            def dumpLight(self):
                smartBuffer = _SmartBuffer()
                for section in self.skyLightSections:
                    if section is not None:
                        varInt.write(smartBuffer, 2048)
                        section.writeBuffer(smartBuffer)
                for section in self.blockLightSections:
                    if section is not None:
                        varInt.write(smartBuffer, 2048)
                        section.writeBuffer(smartBuffer)
                return smartBuffer.toBuffer()

        return ChunkColumn1516
    return factory


# 1.15 uses span-based BitArray for sections/light; 1.16 uses BitArrayNoSpan (the only
# source difference between the two files upstream).
_chunkColumn15_factory = _make_chunkColumn15_16_factory(BitArray)
_chunkColumn16_factory = _make_chunkColumn15_16_factory(BitArrayNoSpan)


# pc/1.17/ChunkColumn.js -- adds optional minY/worldHeight (early support for what
# became the 1.18 world-height change), sparse BitArrayNoSpan-based section/light
# masks (vs. plain ints in 1.14-1.16), and the loadParsedLight/dumpLight "separate
# light packets" format shared with 1.18 (vs. the single varint+2048-byte-per-section
# blob format used by 1.14-1.16's loadLight/dumpLight).
def _chunkColumn17_factory(Block, mcData):
    ChunkSection = _commonChunkSection_factory(BitArrayNoSpan)
    maxBitsPerBlock17 = neededBits(max((b['maxStateId'] for b in mcData.blocks.values()), default=0))

    class ChunkColumn17(CommonChunkColumn):
        section = ChunkSection

        def __init__(self, options=None):
            options = options or {}
            super().__init__(mcData)
            self.minY = options.get('minY', 0)
            self.worldHeight = options.get('worldHeight', CHUNK_HEIGHT)
            self.numSections = self.worldHeight >> 4
            self.maxBitsPerBlock = maxBitsPerBlock17

            self.sectionMask = BitArrayNoSpan({'bitsPerValue': 1, 'capacity': self.numSections})
            self.sections = [None] * self.numSections
            self.biomes = [0] * (4 * 4 * (self.worldHeight >> 2))

            self.skyLightMask = BitArrayNoSpan({'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.emptySkyLightMask = BitArrayNoSpan({'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.skyLightSections = [None] * (self.numSections + 2)

            self.blockLightMask = BitArrayNoSpan({'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.emptyBlockLightMask = BitArrayNoSpan({'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.blockLightSections = [None] * (self.numSections + 2)

        def initialize(self, func):
            for y in range(self.worldHeight):
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        block = func(x, y, z)
                        if block is None:
                            continue
                        self.setBlock({'x': x, 'y': y, 'z': z}, block)

        def getBlock(self, pos):
            section = self.sections[(_py(pos) - self.minY) >> 4]
            biome = self.getBiome(pos)
            if not section:
                return Block.fromStateId(0, biome)
            stateId = section.getBlock(_toSectionPos17(pos, self.minY))
            block = Block.fromStateId(stateId, biome)
            block.light = self.getBlockLight(pos)
            block.skyLight = self.getSkyLight(pos)
            block.entity = self.getBlockEntity(pos)
            return block

        def setBlock(self, pos, block):
            if getattr(block, 'stateId', None) is not None:
                self.setBlockStateId(pos, block.stateId)
            if getattr(block, 'biome', None) is not None:
                self.setBiome(pos, block.biome.id)
            if getattr(block, 'skyLight', None) is not None:
                self.setSkyLight(pos, block.skyLight)
            if getattr(block, 'light', None) is not None:
                self.setBlockLight(pos, block.light)
            if getattr(block, 'entity', None):
                self.setBlockEntity(pos, block.entity)
            else:
                self.removeBlockEntity(pos)

        def getBlockType(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['id']

        def getBlockData(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['metadata']

        def getBlockStateId(self, pos):
            section = self.sections[(_py(pos) - self.minY) >> 4]
            return section.getBlock(_toSectionPos17(pos, self.minY)) if section else 0

        def getBlockLight(self, pos):
            section = self.blockLightSections[_getLightSectionIndex17(pos, self.minY)]
            return section.get(_getSectionBlockIndex17(pos, self.minY)) if section else 0

        def getSkyLight(self, pos):
            section = self.skyLightSections[_getLightSectionIndex17(pos, self.minY)]
            return section.get(_getSectionBlockIndex17(pos, self.minY)) if section else 0

        def getBiome(self, pos):
            if _py(pos) < self.minY or _py(pos) >= (self.minY + self.worldHeight):
                return 0
            return self.biomes[_getBiomeIndex17(pos, self.minY)]

        def setBlockType(self, pos, id):
            self.setBlockStateId(pos, mcData.blocks[id]['minStateId'])

        def setBlockData(self, pos, data):
            self.setBlockStateId(pos, mcData.blocksByStateId[self.getBlockStateId(pos)]['minStateId'] + data)

        def setBlockStateId(self, pos, stateId):
            sectionIndex = (_py(pos) - self.minY) >> 4
            if sectionIndex < 0 or sectionIndex >= self.numSections:
                return
            section = self.sections[sectionIndex]
            if not section:
                if stateId == 0:
                    return
                section = ChunkSection({'maxBitsPerBlock': self.maxBitsPerBlock})
                if sectionIndex > self.sectionMask.capacity:
                    self.sectionMask = self.sectionMask.resize(sectionIndex)
                self.sectionMask.set(sectionIndex, 1)
                self.sections[sectionIndex] = section
            section.setBlock(_toSectionPos17(pos, self.minY), stateId)

        def setBlockLight(self, pos, light):
            sectionIndex = _getLightSectionIndex17(pos, self.minY)
            section = self.blockLightSections[sectionIndex]
            if section is None:
                if light == 0:
                    return
                section = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
                if sectionIndex > self.blockLightMask.capacity:
                    self.blockLightMask = self.blockLightMask.resize(sectionIndex)
                self.blockLightMask.set(sectionIndex, 1)
                self.blockLightSections[sectionIndex] = section
            section.set(_getSectionBlockIndex17(pos, self.minY), light)

        def setSkyLight(self, pos, light):
            sectionIndex = _getLightSectionIndex17(pos, self.minY)
            section = self.skyLightSections[sectionIndex]
            if section is None:
                if light == 0:
                    return
                section = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
                self.skyLightMask.set(sectionIndex, 1)
                self.skyLightSections[sectionIndex] = section
            section.set(_getSectionBlockIndex17(pos, self.minY), light)

        def setBiome(self, pos, biome):
            if _py(pos) < self.minY or _py(pos) >= (self.minY + self.worldHeight):
                return
            self.biomes[_getBiomeIndex17(pos, self.minY)] = biome

        def getMask(self):
            return self.sectionMask.toLongArray()

        def dump(self):
            smartBuffer = _SmartBuffer()
            for section in self.sections:
                if section is not None and not section.isEmpty():
                    section.write(smartBuffer)
            return smartBuffer.toBuffer()

        def loadBiomes(self, biomes):
            self.biomes = biomes

        def dumpBiomes(self, biomes=None):
            return self.biomes

        def load(self, data, bitMap=None):
            bitMap = bitMap if bitMap is not None else [[0, 0xFFFF]]
            reader = _SmartBuffer.fromBuffer(data)
            bitMapArr = BitArrayNoSpan.fromLongArray(bitMap, 1)
            self.sectionMask = _bitarray_or(self.sectionMask, bitMapArr)

            for y in range(self.numSections):
                if not bitMapArr.get(y):
                    continue
                solidBlockCount = reader.readInt16BE()
                bitsPerBlock = reader.readUInt8()
                if bitsPerBlock <= MAX_BITS_PER_BLOCK:
                    numPaletteItems = varInt.read(reader)
                    palette = [varInt.read(reader) for _ in range(numPaletteItems)]
                else:
                    palette = None

                dataArray = BitArrayNoSpan({
                    'bitsPerValue': self.maxBitsPerBlock if bitsPerBlock > MAX_BITS_PER_BLOCK else bitsPerBlock,
                    'capacity': 4096,
                })
                dataArray.readBuffer(reader, varInt.read(reader) * 2)

                self.sections[y] = ChunkSection({
                    'data': dataArray, 'palette': palette, 'solidBlockCount': solidBlockCount,
                    'maxBitsPerBlock': self.maxBitsPerBlock,
                })

        def loadParsedLight(self, skyLight, blockLight, skyLightMask, blockLightMask, emptySkyLightMask, emptyBlockLightMask):
            def readSection(sections, data, lightMask, pLightMask, emptyMask, pEmptyMask):
                currentSectionIndex = 0
                incomingLightMask = BitArrayNoSpan.fromLongArray(pLightMask, 1)
                incomingEmptyMask = BitArrayNoSpan.fromLongArray(pEmptyMask, 1)
                for y in range(len(sections)):
                    isEmpty = incomingEmptyMask.get(y)
                    if not incomingLightMask.get(y) and not isEmpty:
                        continue
                    emptyMask.set(y, isEmpty)
                    lightMask.set(y, 1 - isEmpty)
                    bitArray = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
                    sections[y] = bitArray
                    if not isEmpty:
                        sectionReader = _SmartBuffer.fromBuffer(bytes(data[currentSectionIndex]))
                        currentSectionIndex += 1
                        bitArray.readBuffer(sectionReader)

            readSection(self.skyLightSections, skyLight, self.skyLightMask, skyLightMask,
                       self.emptySkyLightMask, emptySkyLightMask)
            readSection(self.blockLightSections, blockLight, self.blockLightMask, blockLightMask,
                       self.emptyBlockLightMask, emptyBlockLightMask)

        def dumpLight(self):
            skyLight = []
            blockLight = []
            for index, section in enumerate(self.skyLightSections):
                if section is not None and self.skyLightMask.get(index):
                    smartBuffer = _SmartBuffer()
                    section.writeBuffer(smartBuffer)
                    skyLight.append(smartBuffer.toBuffer())
            for index, section in enumerate(self.blockLightSections):
                if section is not None and self.blockLightMask.get(index):
                    smartBuffer = _SmartBuffer()
                    section.writeBuffer(smartBuffer)
                    blockLight.append(smartBuffer.toBuffer())
            return {
                'skyLight': skyLight, 'blockLight': blockLight,
                'skyLightMask': self.skyLightMask.toLongArray(),
                'blockLightMask': self.blockLightMask.toLongArray(),
                'emptySkyLightMask': self.emptySkyLightMask.toLongArray(),
                'emptyBlockLightMask': self.emptyBlockLightMask.toLongArray(),
            }

    return ChunkColumn17


def _getLightSectionIndex17(pos, minY):
    return math.floor((_py(pos) - minY) / 16) + 1


def _getBiomeIndex17(pos, minY):
    return ((((_py(pos) - minY) >> 2) & 63) << 4) | (((_pz(pos) >> 2) & 3) << 2) | ((_px(pos) >> 2) & 3)


def _toSectionPos17(pos, minY):
    return {'x': _px(pos), 'y': (_py(pos) - minY) & 15, 'z': _pz(pos)}


def _getSectionBlockIndex17(pos, minY):
    return (((_py(pos) - minY) & 15) << 8) | (_pz(pos) << 4) | _px(pos)


def _bitarray_or(a, b):
    # BitArrayNoSpan.or: bitwise-OR two sparse bit arrays, matching JS's static `or`.
    long_ = a.data if len(a.data) > len(b.data) else b.data
    short = b.data if len(a.data) > len(b.data) else a.data
    data = list(long_)
    for i in range(len(short)):
        data[i] = _mask32(data[i] | short[i])
    result = BitArrayNoSpan({'bitsPerValue': max(a.bitsPerValue, b.bitsPerValue), 'capacity': max(a.capacity, b.capacity), 'data': data})
    return result


# pc/1.8/section.js + pc/1.8/chunk.js (pre-flattening: byte-array format)
_W8, _L8, _SH8 = 16, 16, 16


def _getArrayPosition8(pos):
    return _px(pos) + _W8 * (_pz(pos) + _L8 * _py(pos))


def _getBlockCursor8(pos):
    return _getArrayPosition8(pos) * 2


def _getBlockLightCursor8(pos):
    return _getArrayPosition8(pos) * 0.5 + _W8 * _L8 * _SH8 * 2


def _getSkyLightCursor8(pos):
    return _getArrayPosition8(pos) * 0.5 + _W8 * _L8 * _SH8 // 2 * 5


class Section8:
    w, l, sh = _W8, _L8, _SH8

    def __init__(self, skyLightSent=True):
        self.data = bytearray(Section8.sectionSize(skyLightSent))

    @staticmethod
    def sectionSize(skyLightSent=True):
        return int((_W8 * _L8 * _SH8) * (3 if skyLightSent else 2.5))

    def initialize(self, iniFunc):
        skylight = _W8 * _L8 * _SH8 // 2 * 5
        light = _W8 * _L8 * _SH8 * 2
        n = 0
        for y in range(_SH8):
            for z in range(_W8):
                for x in range(_L8):
                    block = iniFunc(x, y, z, n)
                    if block is not None:
                        v = ((block.type << 4) | block.metadata) & 0xFFFF
                        self.data[n * 2] = v & 0xFF
                        self.data[n * 2 + 1] = (v >> 8) & 0xFF
                        _writeUInt4LE(self.data, block.light, n * 0.5 + light)
                        _writeUInt4LE(self.data, block.skyLight, n * 0.5 + skylight)
                    n += 1

    def getBiomeColor(self, pos):
        return {'r': 0, 'g': 0, 'b': 0}

    def setBiomeColor(self, pos, r, g, b):
        pass

    def _readU16LE(self, cursor):
        cursor = int(cursor)
        return self.data[cursor] | (self.data[cursor + 1] << 8)

    def _writeU16LE(self, cursor, value):
        cursor = int(cursor)
        value &= 0xFFFF
        self.data[cursor] = value & 0xFF
        self.data[cursor + 1] = (value >> 8) & 0xFF

    def getBlockStateId(self, pos):
        return self._readU16LE(_getBlockCursor8(pos))

    def getBlockType(self, pos):
        return self._readU16LE(_getBlockCursor8(pos)) >> 4

    def getBlockData(self, pos):
        return self._readU16LE(_getBlockCursor8(pos)) & 15

    def getBlockLight(self, pos):
        return _readUInt4LE(self.data, _getBlockLightCursor8(pos))

    def getSkyLight(self, pos):
        return _readUInt4LE(self.data, _getSkyLightCursor8(pos))

    def setBlockStateId(self, pos, stateId):
        self._writeU16LE(_getBlockCursor8(pos), stateId)

    def setBlockType(self, pos, id):
        data = self.getBlockData(pos)
        self._writeU16LE(_getBlockCursor8(pos), (id << 4) | data)

    def setBlockData(self, pos, data):
        id = self.getBlockType(pos)
        self._writeU16LE(_getBlockCursor8(pos), (id << 4) | data)

    def setBlockLight(self, pos, light):
        _writeUInt4LE(self.data, light, _getBlockLightCursor8(pos))

    def setSkyLight(self, pos, light):
        _writeUInt4LE(self.data, light, _getSkyLightCursor8(pos))

    def dump(self):
        return bytes(self.data)

    def load(self, data, skyLightSent=True):
        expected = Section8.sectionSize(skyLightSent)
        if len(data) != expected:
            raise Exception(f'Data buffer not correct size (was {len(data)}, expected {expected})')
        self.data = bytearray(data)


_BIOME_SIZE8 = 256
_H8 = 256
_SECTION_COUNT8 = _H8 >> 4


def _exists(val):
    return val is not None


def _getBiomeCursor8(pos):
    return (_pz(pos) * _W8) + _px(pos)


def _posInSection8(pos):
    return {'x': _px(pos) % _W8, 'y': _py(pos) % _SH8, 'z': _pz(pos) % _L8}


def _parseBitMap8(bitMap):
    chunkIncluded = [False] * _SECTION_COUNT8
    chunkCount = 0
    for y in range(_SECTION_COUNT8):
        chunkIncluded[y] = bool(bitMap & (1 << y))
        if chunkIncluded[y]:
            chunkCount += 1
    return chunkIncluded, chunkCount


def _chunk8_factory(registry):
    Block = _block_mod.loader(registry)

    class Chunk8(CommonChunkColumn):
        section = Section8
        w, l, h = _W8, _L8, _H8
        version = registry.version

        def __init__(self):
            super().__init__(registry)
            self.skyLightSent = True
            self.minY = 0
            self.worldHeight = _H8
            self.sections = [Section8() for _ in range(_SECTION_COUNT8)]
            self.biome = bytearray(_BIOME_SIZE8)

        def initialize(self, iniFunc):
            biome = 0
            for i in range(_SECTION_COUNT8):
                def wrapped(x, y, z, n, i=i):
                    nonlocal biome
                    block = iniFunc(x, y % _SH8, z, n)
                    if block is None:
                        return None
                    if y == 0 and _SECTION_COUNT8 == 0:
                        self.biome[biome] = getattr(block.biome, 'id', 0) or 0
                        biome += 1
                    return block
                self.sections[i].initialize(wrapped)

        def getBlock(self, pos):
            block = Block(self.getBlockType(pos), self.getBiome(pos), self.getBlockData(pos))
            block.light = self.getBlockLight(pos)
            block.skyLight = self.getSkyLight(pos)
            block.entity = self.getBlockEntity(pos)
            return block

        def setBlock(self, pos, block):
            if _exists(getattr(block, 'type', None)):
                self.setBlockType(pos, block.type)
            if _exists(getattr(block, 'metadata', None)):
                self.setBlockData(pos, block.metadata)
            if _exists(getattr(block, 'biome', None)):
                self.setBiome(pos, block.biome.id)
            if _exists(getattr(block, 'skyLight', None)) and self.skyLightSent:
                self.setSkyLight(pos, block.skyLight)
            if _exists(getattr(block, 'light', None)):
                self.setBlockLight(pos, block.light)
            if getattr(block, 'entity', None):
                self.setBlockEntity(pos, block.entity)
            else:
                self.removeBlockEntity(pos)

        def _getSection(self, pos):
            idx = _py(pos) >> 4
            return self.sections[idx] if 0 <= idx < len(self.sections) else None

        def getBlockStateId(self, pos):
            section = self._getSection(pos)
            return section.getBlockStateId(_posInSection8(pos)) if section else 0

        def getBlockType(self, pos):
            section = self._getSection(pos)
            return section.getBlockType(_posInSection8(pos)) if section else 0

        def getBlockData(self, pos):
            section = self._getSection(pos)
            return section.getBlockData(_posInSection8(pos)) if section else 0

        def getBlockLight(self, pos):
            section = self._getSection(pos)
            return section.getBlockLight(_posInSection8(pos)) if section else 0

        def getSkyLight(self, pos):
            if not self.skyLightSent:
                return 0
            section = self._getSection(pos)
            return section.getSkyLight(_posInSection8(pos)) if section else 15

        def getBiome(self, pos):
            return self.biome[_getBiomeCursor8(pos)]

        def setBlockStateId(self, pos, stateId):
            section = self._getSection(pos)
            if section:
                section.setBlockStateId(_posInSection8(pos), stateId)

        def setBlockType(self, pos, id):
            data = self.getBlockData(pos)
            self.setBlockStateId(pos, (id << 4) | data)

        def setBlockData(self, pos, data):
            id = self.getBlockType(pos)
            self.setBlockStateId(pos, (id << 4) | data)

        def setBlockLight(self, pos, light):
            section = self._getSection(pos)
            if section:
                section.setBlockLight(_posInSection8(pos), light)

        def setSkyLight(self, pos, light):
            section = self._getSection(pos)
            if section:
                section.setSkyLight(_posInSection8(pos), light)

        def setBiome(self, pos, biome):
            self.biome[_getBiomeCursor8(pos)] = biome

        def dumpBiomes(self):
            pass

        def dumpLight(self):
            pass

        def loadLight(self):
            pass

        def loadBiomes(self):
            pass

        def dump(self, bitMap=0xFFFF, skyLightSent=True):
            sectionSize = Section8.sectionSize(self.skyLightSent and skyLightSent)
            chunkIncluded, chunkCount = _parseBitMap8(bitMap)
            buffer = bytearray(int(chunkCount * sectionSize + _BIOME_SIZE8))
            offset = 0
            offsetLight = _W8 * _L8 * _SECTION_COUNT8 * chunkCount * 2
            offsetSkyLight = int(_W8 * _L8 * _SECTION_COUNT8 * chunkCount / 2 * 5) if (self.skyLightSent and skyLightSent) else None
            for i in range(_SECTION_COUNT8):
                if chunkIncluded[i]:
                    sdump = self.sections[i].dump()
                    seg = sdump[0:_W8 * _L8 * _SH8 * 2]
                    buffer[offset:offset + len(seg)] = seg
                    offset += len(seg)
                    seg2 = sdump[_W8 * _L8 * _SH8 * 2:_W8 * _L8 * _SH8 * 2 + _W8 * _L8 * _SH8 // 2]
                    buffer[offsetLight:offsetLight + len(seg2)] = seg2
                    offsetLight += len(seg2)
                    if self.skyLightSent and skyLightSent:
                        start = _W8 * _L8 * _SH8 // 2 * 5
                        seg3 = sdump[start:start + _W8 * _L8 * _SH8 // 2]
                        buffer[offsetSkyLight:offsetSkyLight + len(seg3)] = seg3
                        offsetSkyLight += len(seg3)
            biomeOffset = int(_W8 * _L8 * _SECTION_COUNT8 * chunkCount * (3 if (self.skyLightSent and skyLightSent) else 2.5))
            buffer[biomeOffset:biomeOffset + len(self.biome)] = self.biome
            return bytes(buffer)

        def load(self, data, bitMap=0xFFFF, skyLightSent=True, fullChunk=True):
            self.skyLightSent = skyLightSent
            sectionSize = Section8.sectionSize(skyLightSent)
            chunkIncluded, chunkCount = _parseBitMap8(bitMap)
            offset = 0
            offsetLight = _W8 * _L8 * _SECTION_COUNT8 * chunkCount * 2
            offsetSkyLight = int(_W8 * _L8 * _SECTION_COUNT8 * chunkCount / 2 * 5) if self.skyLightSent else None
            for i in range(_SECTION_COUNT8):
                if chunkIncluded[i]:
                    sectionBuffer = bytearray(sectionSize)
                    n1 = _W8 * _L8 * _SH8 * 2
                    sectionBuffer[0:n1] = data[offset:offset + n1]
                    offset += n1
                    n2 = _W8 * _L8 * _SH8 // 2
                    sectionBuffer[n1:n1 + n2] = data[offsetLight:offsetLight + n2]
                    offsetLight += n2
                    if self.skyLightSent:
                        start = _W8 * _L8 * _SH8 * 5 // 2
                        sectionBuffer[start:start + n2] = data[offsetSkyLight:offsetSkyLight + n2]
                        offsetSkyLight += n2
                    self.sections[i].load(bytes(sectionBuffer), skyLightSent)
            if fullChunk:
                biomeOffset = int(_W8 * _L8 * _SECTION_COUNT8 * chunkCount * (3 if skyLightSent else 2.5))
                self.biome = bytearray(data[biomeOffset:biomeOffset + _W8 * _L8])

            expectedSize = int(sectionSize * chunkCount + (_W8 * _L8 if fullChunk else 0))
            if len(data) != expectedSize:
                raise Exception(f'Data buffer not correct size (was {len(data)}, expected {expectedSize})')

        def getMask(self):
            return 0xFFFF

    return Chunk8


# pc/1.18/ChunkColumn.js (modern paletted format; reused for 1.19-1.21)
_CAVES_UPDATE_MIN_Y = -64
_CAVES_UPDATE_WORLD_HEIGHT = 384


def _getLightSectionIndex(pos, minY):
    return math.floor((_py(pos) - minY) / 16) + 1


def _toBiomePos(pos, minY):
    return {'x': _px(pos) >> 2, 'y': ((_py(pos) - minY) & 0xF) >> 2, 'z': _pz(pos) >> 2}


def _toSectionPos18(pos, minY):
    return {'x': _px(pos), 'y': (_py(pos) - minY) & 0xF, 'z': _pz(pos)}


def _getSectionBlockIndex(pos, minY):
    return (((_py(pos) - minY) & 15) << 8) | (_pz(pos) << 4) | _px(pos)


def _chunkColumn18_factory(Block, mcData):
    noSizePrefix = mcData.version['>=']('1.21.5')
    maxBitsPerBlock = neededBits(max((b['maxStateId'] for b in mcData.blocks.values()), default=0))
    maxBitsPerBiome = neededBits(len(mcData.biomes.values()))

    class ChunkColumn18(CommonChunkColumn):
        section = PaletteChunkSection

        def __init__(self, options=None):
            options = options or {}
            super().__init__(mcData)
            self.minY = options.get('minY', _CAVES_UPDATE_MIN_Y)
            self.worldHeight = options.get('worldHeight', _CAVES_UPDATE_WORLD_HEIGHT)
            self.numSections = self.worldHeight >> 4
            self.maxBitsPerBlock = maxBitsPerBlock
            self.maxBitsPerBiome = maxBitsPerBiome

            self.sections = options.get('sections') or [
                PaletteChunkSection({'noSizePrefix': noSizePrefix, 'maxBitsPerBlock': self.maxBitsPerBlock})
                for _ in range(self.numSections)]
            self.biomes = options.get('biomes') or [
                PaletteBiomeSection({'noSizePrefix': noSizePrefix}) for _ in range(self.numSections)]

            self.skyLightMask = options.get('skyLightMask') or BitArrayNoSpan(
                {'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.emptySkyLightMask = options.get('emptySkyLightMask') or BitArrayNoSpan(
                {'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.skyLightSections = options.get('skyLightSections') or [None] * (self.numSections + 2)

            self.blockLightMask = options.get('blockLightMask') or BitArrayNoSpan(
                {'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.emptyBlockLightMask = options.get('emptyBlockLightMask') or BitArrayNoSpan(
                {'bitsPerValue': 1, 'capacity': self.numSections + 2})
            self.blockLightSections = options.get('blockLightSections') or [None] * (self.numSections + 2)
            self.blockEntities = options.get('blockEntities') or {}

        def initialize(self, func):
            maxY = self.worldHeight + self.minY
            for y in range(self.minY, maxY):
                for z in range(SECTION_WIDTH):
                    for x in range(SECTION_WIDTH):
                        block = func(x, y, z)
                        if block is not None:
                            self.setBlock({'x': x, 'y': y, 'z': z}, block)

        def getBlock(self, pos):
            stateId = self.getBlockStateId(pos)
            biome = self.getBiome(pos)
            block = Block.fromStateId(stateId, biome)
            block.light = self.getBlockLight(pos)
            block.skyLight = self.getSkyLight(pos)
            block.entity = self.getBlockEntity(pos)
            return block

        def setBlock(self, pos, block):
            if getattr(block, 'stateId', None) is not None:
                self.setBlockStateId(pos, block.stateId)
            if getattr(block, 'biome', None) is not None:
                self.setBiome(pos, block.biome.id)
            if getattr(block, 'skyLight', None) is not None:
                self.setSkyLight(pos, block.skyLight)
            if getattr(block, 'light', None) is not None:
                self.setBlockLight(pos, block.light)
            if getattr(block, 'entity', None):
                self.setBlockEntity(pos, block.entity)
            else:
                self.removeBlockEntity(pos)

        def getBlockType(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['id']

        def getBlockData(self, pos):
            return mcData.blocksByStateId[self.getBlockStateId(pos)]['metadata']

        def getBlockStateId(self, pos):
            section = self.sections[(_py(pos) - self.minY) >> 4]
            return section.get(_toSectionPos18(pos, self.minY)) if section else 0

        def getBlockLight(self, pos):
            section = self.blockLightSections[_getLightSectionIndex(pos, self.minY)]
            return section.get(_getSectionBlockIndex(pos, self.minY)) if section else 0

        def getSkyLight(self, pos):
            section = self.skyLightSections[_getLightSectionIndex(pos, self.minY)]
            return section.get(_getSectionBlockIndex(pos, self.minY)) if section else 0

        def getBiome(self, pos):
            biome = self.biomes[(_py(pos) - self.minY) >> 4]
            return biome.get(_toBiomePos(pos, self.minY)) if biome else 0

        def setBlockType(self, pos, id):
            self.setBlockStateId(pos, mcData.blocks[id]['minStateId'])

        def setBlockData(self, pos, data):
            self.setBlockStateId(pos, mcData.blocksByStateId[self.getBlockStateId(pos)]['minStateId'] + data)

        def setBlockStateId(self, pos, stateId):
            section = self.sections[(_py(pos) - self.minY) >> 4]
            if section:
                section.set(_toSectionPos18(pos, self.minY), stateId)

        def setBlockLight(self, pos, light):
            sectionIndex = _getLightSectionIndex(pos, self.minY)
            section = self.blockLightSections[sectionIndex]
            if section is None:
                if light == 0:
                    return
                section = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
                if sectionIndex > self.blockLightMask.capacity:
                    self.blockLightMask = self.blockLightMask.resize(sectionIndex)
                self.blockLightMask.set(sectionIndex, 1)
                self.blockLightSections[sectionIndex] = section
            section.set(_getSectionBlockIndex(pos, self.minY), light)

        def setSkyLight(self, pos, light):
            sectionIndex = _getLightSectionIndex(pos, self.minY)
            section = self.skyLightSections[sectionIndex]
            if section is None:
                if light == 0:
                    return
                section = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
                self.skyLightMask.set(sectionIndex, 1)
                self.skyLightSections[sectionIndex] = section
            section.set(_getSectionBlockIndex(pos, self.minY), light)

        def setBiome(self, pos, biomeId):
            biome = self.biomes[(_py(pos) - self.minY) >> 4]
            if biome:
                biome.set(_toBiomePos(pos, self.minY), biomeId)

        def getMask(self):
            return None

        def dump(self):
            smartBuffer = _SmartBuffer()
            for i in range(self.numSections):
                self.sections[i].write(smartBuffer)
                self.biomes[i].write(smartBuffer)
            return smartBuffer.toBuffer()

        def loadBiomes(self, biomes):
            pass

        def dumpBiomes(self, biomes=None):
            return None

        def load(self, data, bitMap=None, skyLightSent=None, fullChunk=None):
            # Post-1.18 chunks always arrive whole, so bitMap/skyLightSent/fullChunk
            # mean nothing here. They stay in the signature because blocks.py calls
            # every chunk version's load() the same way.
            reader = _SmartBuffer.fromBuffer(data)
            for i in range(self.numSections):
                self.sections[i] = PaletteChunkSection.read(reader, self.maxBitsPerBlock, noSizePrefix)
                self.biomes[i] = PaletteBiomeSection.read(reader, self.maxBitsPerBiome, noSizePrefix)

        def loadParsedLight(self, skyLight, blockLight, skyLightMask, blockLightMask, emptySkyLightMask, emptyBlockLightMask):
            def readSection(sections, data, lightMask, pLightMask, emptyMask, pEmptyMask):
                currentSectionIndex = 0
                incomingLightMask = BitArrayNoSpan.fromLongArray(pLightMask, 1)
                incomingEmptyMask = BitArrayNoSpan.fromLongArray(pEmptyMask, 1)
                for y in range(len(sections)):
                    isEmpty = incomingEmptyMask.get(y)
                    if not incomingLightMask.get(y) and not isEmpty:
                        continue
                    emptyMask.set(y, isEmpty)
                    lightMask.set(y, 1 - isEmpty)
                    bitArray = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
                    sections[y] = bitArray
                    if not isEmpty:
                        sectionReader = _SmartBuffer.fromBuffer(bytes(data[currentSectionIndex]))
                        currentSectionIndex += 1
                        bitArray.readBuffer(sectionReader)

            readSection(self.skyLightSections, skyLight, self.skyLightMask, skyLightMask,
                       self.emptySkyLightMask, emptySkyLightMask)
            readSection(self.blockLightSections, blockLight, self.blockLightMask, blockLightMask,
                       self.emptyBlockLightMask, emptyBlockLightMask)

        def _loadBlockLightNibbles(self, y, buffer):
            if len(buffer) != 2048:
                raise Exception('Invalid light nibble buffer length ' + str(len(buffer)))
            minCY = abs(self.minY >> 4) + 1
            self.blockLightMask.set(y + minCY, 1)
            section = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
            section.data = list(int.from_bytes(bytes(buffer[i:i + 4]), 'little') for i in range(0, len(buffer), 4))
            self.blockLightSections[y + minCY] = section

        def _loadSkyLightNibbles(self, y, buffer):
            if len(buffer) != 2048:
                raise Exception('Invalid light nibble buffer length: ' + str(len(buffer)))
            minCY = abs(self.minY >> 4) + 1
            self.skyLightMask.set(y + minCY, 1)
            section = BitArrayNoSpan({'bitsPerValue': 4, 'capacity': 4096})
            section.data = list(int.from_bytes(bytes(buffer[i:i + 4]), 'little') for i in range(0, len(buffer), 4))
            self.skyLightSections[y + minCY] = section

        def loadSection(self, y, blockStates, biomes, blockLight=None, skyLight=None):
            minCY = abs(self.minY >> 4)

            def raiseUnknownBlock(b):
                raise Exception(f'Failed to map {b} to a block state ID')

            def raiseUnknownBiome(b):
                raise Exception(f'Failed to map {b} to a biome ID')

            palette = []
            for e in blockStates['palette']:
                name = e['Name'].replace('minecraft:', '')
                b = Block.fromProperties(name, e.get('Properties', {}))
                palette.append(b.stateId if b else raiseUnknownBlock(e))
            self.sections[y + minCY] = PaletteChunkSection.fromLocalPalette(
                BitArrayNoSpan.fromLongArray(blockStates.get('data') or [], blockStates['bitsPerBlock']),
                palette, noSizePrefix)

            biomePalette = []
            for e in biomes['palette']:
                name = e.replace('minecraft:', '')
                bd = mcData.biomesByName.get(name)
                biomePalette.append(bd['id'] if bd else raiseUnknownBiome(e))
            self.biomes[y + minCY] = PaletteBiomeSection.fromLocalPalette(
                biomePalette, BitArrayNoSpan.fromLongArray(biomes.get('data') or [], biomes['bitsPerBiome']),
                noSizePrefix)

            if blockLight:
                self._loadBlockLightNibbles(y, blockLight)
            if skyLight:
                self._loadSkyLightNibbles(y, skyLight)

        def dumpLight(self):
            skyLight = []
            blockLight = []
            for index, section in enumerate(self.skyLightSections):
                if section is not None and self.skyLightMask.get(index):
                    smartBuffer = _SmartBuffer()
                    section.writeBuffer(smartBuffer)
                    skyLight.append(smartBuffer.toBuffer())
            for index, section in enumerate(self.blockLightSections):
                if section is not None and self.blockLightMask.get(index):
                    smartBuffer = _SmartBuffer()
                    section.writeBuffer(smartBuffer)
                    blockLight.append(smartBuffer.toBuffer())
            return {
                'skyLight': skyLight, 'blockLight': blockLight,
                'skyLightMask': self.skyLightMask.toLongArray(),
                'blockLightMask': self.blockLightMask.toLongArray(),
                'emptySkyLightMask': self.emptySkyLightMask.toLongArray(),
                'emptyBlockLightMask': self.emptyBlockLightMask.toLongArray(),
            }

    return ChunkColumn18


# src/index.js dispatch
_UNPORTED_MAJOR_VERSIONS = set()  # all PC major versions 1.8 - 1.21 now have a chunk implementation


def loader(registryOrVersion):
    """Return the ChunkColumn class for a registry or Minecraft version."""
    if isinstance(registryOrVersion, str):
        registry = _registry_mod.load_registry(registryOrVersion)
    else:
        registry = registryOrVersion
    try:
        cached = _cache.get(registry)
    except TypeError:
        cached = None
    if cached is not None:
        return cached

    version = registry.version
    if version is None:
        raise Exception('Specified version does not exist')
    if version.type != 'pc':
        raise NotImplementedError('Bedrock chunk formats are not supported')

    Block = _block_mod.loader(registry)
    major = version.majorVersion
    if major == '1.8':
        ChunkColumn = _chunk8_factory(registry)
    elif major in ('1.9', '1.10', '1.11', '1.12'):
        ChunkColumn = _chunkColumn9_factory(Block, registry)
    elif major == '1.13':
        ChunkColumn = _chunkColumn113_factory(Block, registry)
    elif major == '1.14':
        ChunkColumn = _chunkColumn14_factory(Block, registry)
    elif major == '1.15':
        ChunkColumn = _chunkColumn15_factory(Block, registry)
    elif major == '1.16':
        ChunkColumn = _chunkColumn16_factory(Block, registry)
    elif major == '1.17':
        ChunkColumn = _chunkColumn17_factory(Block, registry)
    elif major in ('1.18', '1.19', '1.20', '1.21'):
        ChunkColumn = _chunkColumn18_factory(Block, registry)
    elif major in _UNPORTED_MAJOR_VERSIONS:
        raise NotImplementedError(
            f'[pyflayer.prismarine.chunk] No chunk implementation ported for pc {major}.')
    else:
        raise Exception(f'[pyflayer.prismarine.chunk] No chunk implementation for pc {major} found')

    try:
        _cache[registry] = ChunkColumn
    except TypeError:
        pass
    return ChunkColumn
