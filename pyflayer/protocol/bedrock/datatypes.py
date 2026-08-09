# ProtoDef datatypes ported from bedrock-protocol@3.
import uuid as _uuid_mod

from pyflayer.prismarine import nbt
from pyflayer.protocol.protodef import PartialReadError

# uuid
# uuid-1345's UUID.stringify/parse on a raw 16-byte buffer is just standard RFC4122
# formatting; the byte order bedrock-protocol reads/writes is a straight memory copy
# (no field-swapping), so stdlib uuid.UUID(bytes=...) is exact.

def _readUUID(proto, buffer, offset, typeArgs, context):
    if offset + 16 > len(buffer):
        raise PartialReadError('Reached end of buffer')
    return {'value': str(_uuid_mod.UUID(bytes=bytes(buffer[offset:offset + 16]))), 'size': 16}


def _writeUUID(proto, value, buffer, offset, typeArgs, context):
    buffer[offset:offset + 16] = _uuid_mod.UUID(str(value)).bytes
    return offset + 16


# --- nbt (littleVarint, used on the wire) / lnbt (little, used embedded in some
# fields e.g. start_game's blockPalette / structure data) ---------------------

def _readNbt(proto, buffer, offset, typeArgs, context):
    node, size = nbt.readNbt(buffer, offset, 'littleVarint')
    return {'value': node, 'size': size}


def _writeNbt(proto, value, buffer, offset, typeArgs, context):
    data = nbt.writeNbt(value, 'littleVarint')
    buffer[offset:offset + len(data)] = data
    return offset + len(data)


def _sizeOfNbt(proto, value, typeArgs, context):
    return len(nbt.writeNbt(value, 'littleVarint'))


def _readNbtLE(proto, buffer, offset, typeArgs, context):
    # A lone TAG_End (id 0, no name/payload) is 1 byte; readNbt refuses a root
    # TAG_End (it always expects a real root tag), so special-case it here exactly
    # like bedrock-protocol's readNbtLE does for the "end size is 3 for some reason"
    # workaround JS carries -- our reader doesn't have that off-by-two bug to begin
    # with, so the honest 1-byte size is used directly.
    if offset < len(buffer) and buffer[offset] == 0:
        return {'value': {'type': 'end', 'name': '', 'value': None}, 'size': 1}
    node, size = nbt.readNbt(buffer, offset, 'little')
    return {'value': node, 'size': size}


def _writeNbtLE(proto, value, buffer, offset, typeArgs, context):
    if isinstance(value, dict) and value.get('type') == 'end':
        buffer[offset] = 0
        return offset + 1
    data = nbt.writeNbt(value, 'little')
    buffer[offset:offset + len(data)] = data
    return offset + len(data)


def _sizeOfNbtLE(proto, value, typeArgs, context):
    if isinstance(value, dict) and value.get('type') == 'end':
        return 1
    return len(nbt.writeNbt(value, 'little'))


# --- entityMetadataLoop: reads `type`-typed entries until a byte equal to
# `endVal` is encountered ------------------------------------------------------

def _readEntityMetadata(proto, buffer, offset, typeArgs, context):
    type_ = typeArgs['type']
    endVal = typeArgs['endVal']
    cursor = offset
    metadata = []
    while True:
        if cursor + 1 > len(buffer):
            raise PartialReadError('Reached end of buffer')
        item = buffer[cursor]
        if item == endVal:
            return {'value': metadata, 'size': cursor + 1 - offset}
        result = proto.read(buffer, cursor, type_, {})
        metadata.append(result['value'])
        cursor += result['size']


def _writeEntityMetadata(proto, value, buffer, offset, typeArgs, context):
    type_ = typeArgs['type']
    endVal = typeArgs['endVal']
    for item in value:
        offset = proto.write(item, buffer, offset, type_, {})
    buffer[offset] = endVal
    return offset + 1


def _sizeOfEntityMetadata(proto, value, typeArgs, context):
    type_ = typeArgs['type']
    size = 1
    for item in value:
        size += proto.sizeOf(item, type_, context)
    return size


# ipAddress: 4 raw bytes, dotted-decimal string

def _readIpAddress(proto, buffer, offset, typeArgs, context):
    if offset + 4 > len(buffer):
        raise PartialReadError('Reached end of buffer')
    address = '.'.join(str(buffer[offset + i]) for i in range(4))
    return {'value': address, 'size': 4}


def _writeIpAddress(proto, value, buffer, offset, typeArgs, context):
    for i, part in enumerate(value.split('.')):
        buffer[offset + i] = int(part)
    return offset + 4


# endOfArray: reads `type`-typed elements until the buffer is exhausted

def _readEndOfArray(proto, buffer, offset, typeArgs, context):
    type_ = typeArgs['type']
    cursor = offset
    elements = []
    while cursor < len(buffer):
        result = proto.read(buffer, cursor, type_, {})
        elements.append(result['value'])
        cursor += result['size']
    return {'value': elements, 'size': cursor - offset}


def _writeEndOfArray(proto, value, buffer, offset, typeArgs, context):
    type_ = typeArgs['type']
    for item in value:
        offset = proto.write(item, buffer, offset, type_, {})
    return offset


def _sizeOfEndOfArray(proto, value, typeArgs, context):
    type_ = typeArgs['type']
    size = 0
    for item in value:
        size += proto.sizeOf(item, type_, context)
    return size


# restBuffer: consumes the rest of the buffer as raw bytes

def _readRestBuffer(proto, buffer, offset, typeArgs, context):
    return {'value': bytes(buffer[offset:]), 'size': len(buffer) - offset}


def _writeRestBuffer(proto, value, buffer, offset, typeArgs, context):
    buffer[offset:offset + len(value)] = value
    return offset + len(value)


def _sizeOfRestBuffer(proto, value, typeArgs, context):
    return len(value)


# Encapsulated values use ``lengthType`` as a prefix; zero represents None.
# This type comes from bedrock-protocol's compiled datatype implementation.

def _readEncapsulated(proto, buffer, offset, typeArgs, context):
    lengthType = typeArgs['lengthType']
    type_ = typeArgs['type']
    lenResult = proto.read(buffer, offset, lengthType, context)
    if lenResult['value'] == 0:
        return {'value': None, 'size': lenResult['size']}
    inner = proto.read(buffer, offset + lenResult['size'], type_, context)
    return {'value': inner['value'], 'size': inner['size'] + lenResult['size']}


def _writeEncapsulated(proto, value, buffer, offset, typeArgs, context):
    lengthType = typeArgs['lengthType']
    type_ = typeArgs['type']
    if value is None:
        return proto.write(0, buffer, offset, lengthType, context)
    payloadSize = proto.sizeOf(value, type_, context)
    offset = proto.write(payloadSize, buffer, offset, lengthType, context)
    return proto.write(value, buffer, offset, type_, context)


def _sizeOfEncapsulated(proto, value, typeArgs, context):
    lengthType = typeArgs['lengthType']
    type_ = typeArgs['type']
    if value is None:
        return proto.sizeOf(0, lengthType, context)
    payloadSize = proto.sizeOf(value, type_, context)
    return proto.sizeOf(payloadSize, lengthType, context) + payloadSize


# nbtLoop: repeated 'nbt' values until a TAG_End (0) marker byte

def _readNbtLoop(proto, buffer, offset, typeArgs, context):
    values = []
    cursor = offset
    while cursor < len(buffer) and buffer[cursor] != 0:
        result = proto.read(buffer, cursor, 'nbt', context)
        values.append(result['value'])
        cursor += result['size']
    # Upstream consumes the rest of the buffer. nbtLoop is always the final field.
    return {'value': values, 'size': len(buffer) - offset}


def _writeNbtLoop(proto, value, buffer, offset, typeArgs, context):
    for item in value:
        offset = proto.write(item, buffer, offset, 'nbt', context)
    buffer[offset] = 0
    return offset + 1


def _sizeOfNbtLoop(proto, value, typeArgs, context):
    size = 1
    for item in value:
        size += proto.sizeOf(item, 'nbt', context)
    return size


# byterot: an angle packed into a single byte (360/256 degrees per unit)

def _readByterot(proto, buffer, offset, typeArgs, context):
    return {'value': buffer[offset] * (360 / 256), 'size': 1}


def _writeByterot(proto, value, buffer, offset, typeArgs, context):
    buffer[offset] = int(value / (360 / 256)) & 0xFF
    return offset + 1


def _sizeOfByterot(proto, value, typeArgs, context):
    return 1


# --- enum_size_based_on_values_len: zero-size type that resolves to a byte/
# short/int type name based on a sibling 'values_len' field already parsed
# earlier in the same container (used by declare_commands' enum decoding) -----

def _enumSizeType(values_len):
    if values_len <= 0xFF:
        return 'byte'
    if values_len <= 0xFFFF:
        return 'short'
    return 'int'


def _readEnumSizeBasedOnValuesLen(proto, buffer, offset, typeArgs, context):
    return {'value': _enumSizeType(context['values_len']), 'size': 0}


def _writeEnumSizeBasedOnValuesLen(proto, value, buffer, offset, typeArgs, context):
    return offset


def _sizeOfEnumSizeBasedOnValuesLen(proto, value, typeArgs, context):
    return 0


# MapInfo has no implementation in the supported bedrock-protocol release.

def _mapInfoUnsupported(*_a, **_kw):
    raise NotImplementedError(
        "the 'MapInfo' bedrock protocol type has no known reference implementation "
        "to port (not present in bedrock-protocol@3.57.0); map-item packets that use "
        "it are unsupported")


# The interpreter-registered custom datatypes (module.exports of minecraft.js, plus
# the compiler-minecraft.js natives -- bedrock-protocol only ever runs its compiled
# path, so those are translated here to interpreter form too since pyflayer only
# ports the interpreter path, matching pyflayer/protocol/serializer.py's own scope).
minecraft = {
    'uuid': [_readUUID, _writeUUID, 16, None],
    'nbt': [_readNbt, _writeNbt, _sizeOfNbt, None],
    'lnbt': [_readNbtLE, _writeNbtLE, _sizeOfNbtLE, None],
    'entityMetadataLoop': [_readEntityMetadata, _writeEntityMetadata, _sizeOfEntityMetadata, None],
    'ipAddress': [_readIpAddress, _writeIpAddress, 4, None],
    'endOfArray': [_readEndOfArray, _writeEndOfArray, _sizeOfEndOfArray, None],
    'restBuffer': [_readRestBuffer, _writeRestBuffer, _sizeOfRestBuffer, None],
    'encapsulated': [_readEncapsulated, _writeEncapsulated, _sizeOfEncapsulated, None],
    'nbtLoop': [_readNbtLoop, _writeNbtLoop, _sizeOfNbtLoop, None],
    'byterot': [_readByterot, _writeByterot, _sizeOfByterot, None],
    'enum_size_based_on_values_len': [_readEnumSizeBasedOnValuesLen, _writeEnumSizeBasedOnValuesLen,
                                       _sizeOfEnumSizeBasedOnValuesLen, None],
    'MapInfo': [_mapInfoUnsupported, _mapInfoUnsupported, _mapInfoUnsupported, None],
}
