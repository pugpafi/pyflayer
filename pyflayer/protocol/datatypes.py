# Ported from minecraft-protocol/src/datatypes/minecraft.js (interpreter datatypes),
# plus the uuid / checksum helpers from datatypes/uuid.js and datatypes/checksums.js.
import gzip
import math
import struct

from pyflayer.prismarine import nbt
from pyflayer.protocol.protodef import (
    PartialReadError,
)
from pyflayer.protocol.protodef import (
    _readVarLong as _readVarLong64,
)
from pyflayer.protocol.protodef import (
    _sizeOfVarLong as _sizeOfVarLong64,
)
from pyflayer.protocol.protodef import (
    _writeVarLong as _writeVarLong64,
)
from pyflayer.util import uuid_util


# Plain 32-bit varint truncates/sign-flips anything over 32 bits - wrong for
# varlong, which needs the full 64-bit range. Reuse the already-correct
# arbitrary-width varint reader/writer from protodef.py instead of aliasing.
def _readVarLong(proto, buffer, offset, typeArgs, context):
    return _readVarLong64(proto, buffer, offset, typeArgs, context)


def _writeVarLong(proto, value, buffer, offset, typeArgs, context):
    return _writeVarLong64(proto, value, buffer, offset, typeArgs, context)


def _sizeOfVarLong(proto, value, typeArgs, context):
    return _sizeOfVarLong64(proto, value, typeArgs, context)


def _readUUID(proto, buffer, offset, typeArgs, context):
    if offset + 16 > len(buffer):
        raise PartialReadError()
    return {'value': uuid_util.stringify(buffer[offset:offset + 16]), 'size': 16}


def _writeUUID(proto, value, buffer, offset, typeArgs, context):
    if isinstance(value, str) and len(value) == 32:
        buf = bytes.fromhex(value)
    else:
        buf = uuid_util.parse(value)
    buffer[offset:offset + 16] = buf
    return offset + 16


def _sizeOfNbt(value, tagType='nbt'):
    return nbt.proto.sizeOf(value, tagType)


def _readCompressedNbt(proto, buffer, offset, typeArgs, context):
    if offset + 2 > len(buffer):
        raise PartialReadError()
    length = struct.unpack_from('>h', buffer, offset)[0]
    if length == -1:
        return {'size': 2, 'value': None}
    if offset + 2 + length > len(buffer):
        raise PartialReadError()
    compressedNbt = bytes(buffer[offset + 2:offset + 2 + length])
    try:
        nbtBuffer = gzip.decompress(compressedNbt)
    except OSError as err:
        raise PartialReadError('zlib decompress failed: ' + str(err))
    results = nbt.proto.read(nbtBuffer, 0, 'nbt')
    return {'size': length + 2, 'value': results['value']}


def _writeCompressedNbt(proto, value, buffer, offset, typeArgs, context):
    if value is None:
        struct.pack_into('>h', buffer, offset, -1)
        return offset + 2
    nbtBuffer = bytearray(_sizeOfNbt(value))
    nbt.proto.write(value, nbtBuffer, 0, 'nbt')
    compressedNbt = bytearray(gzip.compress(bytes(nbtBuffer)))
    compressedNbt[9] = 0  # clear the OS field to match MC
    struct.pack_into('>h', buffer, offset, len(compressedNbt))
    buffer[offset + 2:offset + 2 + len(compressedNbt)] = compressedNbt
    return offset + 2 + len(compressedNbt)


def _sizeOfCompressedNbt(proto, value, typeArgs, context):
    if value is None:
        return 2
    nbtBuffer = bytearray(_sizeOfNbt(value, 'nbt'))
    nbt.proto.write(value, nbtBuffer, 0, 'nbt')
    compressedNbt = gzip.compress(bytes(nbtBuffer))
    return 2 + len(compressedNbt)


def _readRestBuffer(proto, buffer, offset, typeArgs, context):
    return {'value': bytes(buffer[offset:]), 'size': len(buffer) - offset}


def _writeRestBuffer(proto, value, buffer, offset, typeArgs, context):
    buffer[offset:offset + len(value)] = value
    return offset + len(value)


def _sizeOfRestBuffer(proto, value, typeArgs, context):
    return len(value)


def _readEntityMetadata(proto, buffer, offset, typeArgs, context):
    type = typeArgs['type']
    endVal = typeArgs['endVal']
    cursor = offset
    metadata = []
    while True:
        if offset + 1 > len(buffer):
            raise PartialReadError()
        item = buffer[cursor]
        if item == endVal:
            return {'value': metadata, 'size': cursor + 1 - offset}
        results = proto.read(buffer, cursor, type, {})
        metadata.append(results['value'])
        cursor += results['size']


def _writeEntityMetadata(proto, value, buffer, offset, typeArgs, context):
    type = typeArgs['type']
    endVal = typeArgs['endVal']
    for item in value:
        offset = proto.write(item, buffer, offset, type, {})
    buffer[offset] = endVal
    return offset + 1


def _sizeOfEntityMetadata(proto, value, typeArgs, context):
    type = typeArgs['type']
    size = 1
    for item in value:
        size += proto.sizeOf(item, type, {})
    return size


# Variable-length low-precision vectors used for entity motion. Near-zero vectors
# use one byte; other values use a 48-bit axis pack and an optional VarInt scale.
_LPVEC3_DATA_BITS_MASK = 32767
_LPVEC3_MAX_QUANTIZED_VALUE = 32766.0
_LPVEC3_ABS_MIN_VALUE = 3.051944088384301e-5
_LPVEC3_ABS_MAX_VALUE = 1.7179869183e10


def _lpVec3Sanitize(value):
    if value != value:  # NaN
        return 0.0
    return max(-_LPVEC3_ABS_MAX_VALUE, min(value, _LPVEC3_ABS_MAX_VALUE))


def _lpVec3Pack(value):
    # JS Math.round rounds half-up; this domain is always >= 0 so
    # floor(x + 0.5) matches it exactly (Python round() is banker's rounding).
    return math.floor((value * 0.5 + 0.5) * _LPVEC3_MAX_QUANTIZED_VALUE + 0.5)


def _lpVec3Unpack(packed, shift):
    val = math.floor(packed / (2 ** shift)) & _LPVEC3_DATA_BITS_MASK
    clamped = 32766 if val > 32766 else val
    return (clamped * 2.0) / 32766.0 - 1.0


def _readLpVec3(proto, buffer, offset, typeArgs, context):
    a = buffer[offset]
    if a == 0:
        return {'value': {'x': 0, 'y': 0, 'z': 0}, 'size': 1}

    b = buffer[offset + 1]
    c = struct.unpack_from('<I', buffer, offset + 2)[0]
    packed = (c * 65536) + (b << 8) + a

    scale = a & 3
    size = 6

    if (a & 4) == 4:
        cnt = proto.read(buffer, offset + 6, 'varint', context)
        scale = (cnt['value'] * 4) + scale
        size += cnt['size']

    return {
        'value': {
            'x': _lpVec3Unpack(packed, 3) * scale,
            'y': _lpVec3Unpack(packed, 18) * scale,
            'z': _lpVec3Unpack(packed, 33) * scale,
        },
        'size': size,
    }


def _writeLpVec3(proto, value, buffer, offset, typeArgs, context):
    x = _lpVec3Sanitize(value['x'])
    y = _lpVec3Sanitize(value['y'])
    z = _lpVec3Sanitize(value['z'])

    maxAbs = max(abs(x), abs(y), abs(z))
    if maxAbs < _LPVEC3_ABS_MIN_VALUE:
        buffer[offset] = 0
        return offset + 1

    scale = math.ceil(maxAbs)
    needsContinuation = (scale & 3) != scale
    scaleByte = ((scale & 3) | 4) if needsContinuation else (scale & 3)

    pX = _lpVec3Pack(x / scale)
    pY = _lpVec3Pack(y / scale)
    pZ = _lpVec3Pack(z / scale)

    # JS truncates this shift chain to 32 bits via `>>> 0`; Python ints don't
    # overflow on their own, so mask explicitly or Y's high bits pile up
    # in low32 instead of spilling into high16 as intended.
    low32 = (scaleByte | (pX << 3) | (pY << 18)) & 0xFFFFFFFF
    high16 = (((pY >> 14) & 0x01) | (pZ << 1)) & 0xFFFF

    struct.pack_into('<I', buffer, offset, low32)
    struct.pack_into('<H', buffer, offset + 4, high16)

    if needsContinuation:
        return proto.write(math.floor(scale / 4), buffer, offset + 6, 'varint', context)
    return offset + 6


def _sizeOfLpVec3(proto, value, typeArgs, context):
    maxAbs = max(abs(value['x']), abs(value['y']), abs(value['z']))
    if maxAbs < _LPVEC3_ABS_MIN_VALUE:
        return 1
    scale = math.ceil(maxAbs)
    if (scale & 3) != scale:
        return 6 + proto.sizeOf(math.floor(scale / 4), 'varint', context)
    return 6


# The interpreter-registered custom datatypes (module.exports of minecraft.js).
minecraft = {
    'varlong': [_readVarLong, _writeVarLong, _sizeOfVarLong, None],
    'UUID': [_readUUID, _writeUUID, 16, None],
    'compressedNbt': [_readCompressedNbt, _writeCompressedNbt, _sizeOfCompressedNbt, None],
    'restBuffer': [_readRestBuffer, _writeRestBuffer, _sizeOfRestBuffer, None],
    'entityMetadataLoop': [_readEntityMetadata, _writeEntityMetadata, _sizeOfEntityMetadata, None],
    'lpVec3': [_readLpVec3, _writeLpVec3, _sizeOfLpVec3, None],
}


# datatypes/checksums.js
def computeChatChecksum(lastSeenMessages):
    if not lastSeenMessages or len(lastSeenMessages) == 0:
        return 1
    checksum = 1
    for message in lastSeenMessages:
        sig = message.get('signature') if isinstance(message, dict) else getattr(message, 'signature', None)
        if sig:
            sigHash = 1
            for b in sig:
                sigHash = (31 * sigHash + b) & 0xffffffff
            checksum = (31 * checksum + sigHash) & 0xffffffff
    result = checksum & 0xff
    return 1 if result == 0 else result
