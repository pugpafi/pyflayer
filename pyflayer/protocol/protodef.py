# ProtoDef interpreter ported from protodef@1.
import copy
import math
import struct

from pyflayer.prismarine import nbt as _nbt
from pyflayer.util import uuid_util as _uuid_util

# utils.js


class PartialReadError(Exception):
    def __init__(self, message=''):
        super().__init__(message)
        self.partialReadError = True


def getField(countField, context):
    countFieldArr = countField.split('/')
    i = 0
    if countFieldArr[i] == '':
        while context.get('..') is not None:
            context = context['..']
        i += 1
    while i < len(countFieldArr):
        context = context[countFieldArr[i]]
        i += 1
    return context


def getFieldInfo(fieldInfo):
    if isinstance(fieldInfo, str):
        return {'type': fieldInfo}
    elif isinstance(fieldInfo, list):
        return {'type': fieldInfo[0], 'typeArgs': fieldInfo[1] if len(fieldInfo) > 1 else None}
    elif isinstance(fieldInfo, dict) and isinstance(fieldInfo.get('type'), str):
        return fieldInfo
    else:
        raise Exception('Not a fieldinfo')


def addErrorField(e, field):
    existing = getattr(e, 'field', None)
    e.field = field + '.' + existing if existing else field
    raise e


def tryCatch(tryfn, catchfn):
    try:
        return tryfn()
    except Exception as e:
        return catchfn(e)


def tryDoc(tryfn, field):
    return tryCatch(tryfn, lambda e: addErrorField(e, str(field)))


def _js_number(value):
    """Coerce a value the way JS's Number()/bitwise-operator ToNumber would, including
    hex-string literals like '0x00' (protodef mapper keys from minecraft-data protocol.json
    are stringified numbers, sometimes hex-prefixed)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        s = value.strip()
        neg = s.startswith('-')
        body = s[1:] if neg else s
        try:
            if body[:2].lower() == '0x':
                n = int(body, 16)
            else:
                n = int(s)
            return -n if neg and body[:2].lower() == '0x' else n
        except ValueError:
            return float(s)
    return value


def getCount(proto, buffer, offset, typeArgs, rootNode):
    count = typeArgs.get('count')
    countType = typeArgs.get('countType')
    c = 0
    size = 0
    if isinstance(count, (int, float)) and not isinstance(count, bool):
        c = count
    elif count is not None:
        c = getField(count, rootNode)
    elif countType is not None:
        res = tryDoc(lambda: proto.read(buffer, offset, getFieldInfo(countType), rootNode), '$count')
        size, c = res['size'], res['value']
    else:
        c = 0
    return {'count': c, 'size': size}


def sendCount(proto, len_, buffer, offset, typeArgs, rootNode):
    count = typeArgs.get('count')
    countType = typeArgs.get('countType')
    if count is not None and len_ != count:
        pass  # TODO (matches JS)
    elif countType is not None:
        offset = proto.write(len_, buffer, offset, getFieldInfo(countType), rootNode)
    return offset


def calcCount(proto, len_, typeArgs, rootNode):
    if typeArgs.get('count') is None and typeArgs.get('countType') is not None:
        return tryDoc(lambda: proto.sizeOf(len_, getFieldInfo(typeArgs['countType']), rootNode), '$count')
    return 0


# numeric datatypes (datatypes/numeric.js)
_NUMS = {
    'i8': ('>b', 1, True), 'u8': ('>B', 1, False),
    'i16': ('>h', 2, True), 'u16': ('>H', 2, False),
    'i32': ('>i', 4, True), 'u32': ('>I', 4, False),
    'f32': ('>f', 4, None), 'f64': ('>d', 8, None),
    'li8': ('<b', 1, True), 'lu8': ('<B', 1, False),
    'li16': ('<h', 2, True), 'lu16': ('<H', 2, False),
    'li32': ('<i', 4, True), 'lu32': ('<I', 4, False),
    'lf32': ('<f', 4, None), 'lf64': ('<d', 8, None),
    'i64': ('>q', 8, True), 'u64': ('>Q', 8, False),
    'li64': ('<q', 8, True), 'lu64': ('<Q', 8, False),
}


def _make_numeric(fmt, size, signed):
    def reader(proto, buffer, offset, typeArgs, context):
        if offset + size > len(buffer):
            raise PartialReadError()
        return {'value': struct.unpack_from(fmt, buffer, offset)[0], 'size': size}

    def writer(proto, value, buffer, offset, typeArgs, context):
        if signed is None:  # float
            struct.pack_into(fmt, buffer, offset, float(_js_number(value)))
        else:
            if isinstance(value, (list, tuple)):  # [hi, lo] pair (64-bit)
                value = ((int(value[0]) & 0xFFFFFFFF) << 32) | (int(value[1]) & 0xFFFFFFFF)
            else:
                value = _js_number(value)
            v = int(value) & ((1 << (size * 8)) - 1)
            if signed and v >= (1 << (size * 8 - 1)):
                v -= (1 << (size * 8))
            struct.pack_into(fmt, buffer, offset, v)
        return offset + size

    return [reader, writer, size, None]


_numeric_types = {name: _make_numeric(fmt, size, signed) for name, (fmt, size, signed) in _NUMS.items()}


# varint datatypes (datatypes/varint.js)
def _readVarInt(proto, buffer, offset, typeArgs, context):
    result = 0
    shift = 0
    cursor = offset
    while True:
        if cursor >= len(buffer):
            raise PartialReadError('Unexpected buffer end while reading VarInt')
        byte = buffer[cursor]
        result |= (byte & 0x7F) << shift
        cursor += 1
        if not (byte & 0x80):
            result &= 0xFFFFFFFF  # JS 32-bit semantics
            if result & 0x80000000:
                result -= 0x100000000
            return {'value': result, 'size': cursor - offset}
        shift += 7
        if shift > 64:
            raise PartialReadError(f'varint is too big: {shift}')


def _sizeOfVarInt(proto, value, typeArgs, context):
    value = int(_js_number(value)) & 0xFFFFFFFF
    cursor = 0
    while value & ~0x7F:
        value >>= 7
        cursor += 1
    return cursor + 1


def _writeVarInt(proto, value, buffer, offset, typeArgs, context):
    value = int(_js_number(value)) & 0xFFFFFFFF
    cursor = 0
    while value & ~0x7F:
        buffer[offset + cursor] = (value & 0xFF) | 0x80
        cursor += 1
        value >>= 7
    buffer[offset + cursor] = value & 0xFF
    return offset + cursor + 1


def _readVarLong(proto, buffer, offset, typeArgs, context, maxShift=63):
    result = 0
    shift = 0
    cursor = offset
    while True:
        if cursor >= len(buffer):
            raise PartialReadError('Unexpected buffer end while reading VarLong')
        byte = buffer[cursor]
        result |= (byte & 0x7F) << shift
        cursor += 1
        if not (byte & 0x80):
            result &= 0xFFFFFFFFFFFFFFFF  # 64-bit unsigned
            if result & 0x8000000000000000:
                result -= 0x10000000000000000
            return {'value': result, 'size': cursor - offset}
        shift += 7
        if shift > maxShift:
            raise Exception(f'varint is too big: {shift}')


def _readVarLong128(proto, buffer, offset, typeArgs, context):
    return _readVarLong(proto, buffer, offset, typeArgs, context, maxShift=127)


def _sizeOfVarLong(proto, value, typeArgs, context):
    value = int(_js_number(value)) & 0xFFFFFFFFFFFFFFFF
    size = 0
    while True:
        value >>= 7
        size += 1
        if value == 0:
            break
    return size


def _writeVarLong(proto, value, buffer, offset, typeArgs, context):
    value = int(_js_number(value)) & 0xFFFFFFFFFFFFFFFF
    cursor = offset
    while True:
        byte = value & 0x7F
        value >>= 7
        buffer[cursor] = byte | (0x80 if value else 0)
        cursor += 1
        if not value:
            break
    return cursor


def _readSignedVarInt(proto, buffer, offset, typeArgs, context):
    res = _readVarInt(proto, buffer, offset, typeArgs, context)
    value = res['value']
    uval = value & 0xFFFFFFFF
    decoded = (uval >> 1) ^ (-(value & 1))
    decoded &= 0xFFFFFFFF
    if decoded & 0x80000000:
        decoded -= 0x100000000
    return {'value': decoded, 'size': res['size']}


def _sizeOfSignedVarInt(proto, value, typeArgs, context):
    value = int(_js_number(value))
    encoded = ((value << 1) ^ (value >> 31)) & 0xFFFFFFFF
    return _sizeOfVarInt(proto, encoded, typeArgs, context)


def _writeSignedVarInt(proto, value, buffer, offset, typeArgs, context):
    value = int(_js_number(value))
    encoded = ((value << 1) ^ (value >> 31)) & 0xFFFFFFFF
    return _writeVarInt(proto, encoded, buffer, offset, typeArgs, context)


def _readSignedVarLong(proto, buffer, offset, typeArgs, context):
    res = _readVarLong(proto, buffer, offset, typeArgs, context)
    value = res['value'] & 0xFFFFFFFFFFFFFFFF
    decoded = (value >> 1) ^ (-(value & 1))
    decoded &= 0xFFFFFFFFFFFFFFFF
    if decoded & 0x8000000000000000:
        decoded -= 0x10000000000000000
    return {'value': decoded, 'size': res['size']}


def _sizeOfSignedVarLong(proto, value, typeArgs, context):
    value = int(_js_number(value))
    encoded = ((value << 1) ^ (value >> 63)) & 0xFFFFFFFFFFFFFFFF
    return _sizeOfVarLong(proto, encoded, typeArgs, context)


def _writeSignedVarLong(proto, value, buffer, offset, typeArgs, context):
    value = int(_js_number(value))
    encoded = ((value << 1) ^ (value >> 63)) & 0xFFFFFFFFFFFFFFFF
    return _writeVarLong(proto, encoded, buffer, offset, typeArgs, context)


_varint_types = {
    'varint': [_readVarInt, _writeVarInt, _sizeOfVarInt, None],
    'varint64': [_readVarLong, _writeVarLong, _sizeOfVarLong, None],
    # 'varlong' is the name Minecraft's own protocol.json actually uses for
    # this same 64-bit varint encoding (declared "native" there) - same
    # functions as 'varint64', just under the name the real data expects.
    'varlong': [_readVarLong, _writeVarLong, _sizeOfVarLong, None],
    'varint128': [_readVarLong128, _writeVarLong, _sizeOfVarLong, None],
    'zigzag32': [_readSignedVarInt, _writeSignedVarInt, _sizeOfSignedVarInt, None],
    'zigzag64': [_readSignedVarLong, _writeSignedVarLong, _sizeOfSignedVarLong, None],
}


# utils datatypes (datatypes/utils.js)
def _mapperEquality(a, b):
    if a == b:
        return True
    try:
        return int(_js_number(a)) == int(_js_number(b))
    except (TypeError, ValueError):
        return False


def _readMapper(proto, buffer, offset, typeArgs, rootNode):
    res = proto.read(buffer, offset, typeArgs['type'], rootNode)
    value = res['value']
    mappings = typeArgs['mappings']
    mappedValue = None
    for k in mappings:
        if _mapperEquality(k, value):
            mappedValue = mappings[k]
            break
    if mappedValue is None:
        raise Exception(str(value) + ' is not in the mappings value')
    return {'size': res['size'], 'value': mappedValue}


def _writeMapper(proto, value, buffer, offset, typeArgs, rootNode):
    mappings = typeArgs['mappings']
    mappedValue = None
    for k in mappings:
        if _mapperEquality(mappings[k], value):
            mappedValue = k
            break
    if mappedValue is None:
        raise Exception(str(value) + ' is not in the mappings value')
    return proto.write(mappedValue, buffer, offset, typeArgs['type'], rootNode)


def _sizeOfMapper(proto, value, typeArgs, rootNode):
    mappings = typeArgs['mappings']
    mappedValue = None
    for k in mappings:
        if _mapperEquality(mappings[k], value):
            mappedValue = k
            break
    if mappedValue is None:
        raise Exception(str(value) + ' is not in the mappings value')
    return proto.sizeOf(mappedValue, typeArgs['type'], rootNode)


def _readPString(proto, buffer, offset, typeArgs, rootNode):
    cnt = getCount(proto, buffer, offset, typeArgs, rootNode)
    size, count = cnt['size'], cnt['count']
    cursor = offset + size
    strEnd = cursor + count
    if strEnd > len(buffer):
        raise PartialReadError('Missing characters in string, found size is ' + str(len(buffer)) +
                               ' expected size was ' + str(strEnd))
    encoding = typeArgs.get('encoding', 'utf8') if typeArgs else 'utf8'
    return {'value': bytes(buffer[cursor:strEnd]).decode(_enc(encoding)), 'size': strEnd - offset}


def _writePString(proto, value, buffer, offset, typeArgs, rootNode):
    encoding = typeArgs.get('encoding', 'utf8') if typeArgs else 'utf8'
    data = value.encode(_enc(encoding))
    length = len(data)
    offset = sendCount(proto, length, buffer, offset, typeArgs, rootNode)
    buffer[offset:offset + length] = data
    return offset + length


def _sizeOfPString(proto, value, typeArgs, rootNode):
    encoding = typeArgs.get('encoding', 'utf8') if typeArgs else 'utf8'
    length = len(value.encode(_enc(encoding)))
    size = calcCount(proto, length, typeArgs, rootNode)
    return size + length


def _enc(encoding):
    if encoding in ('utf8', 'utf-8', None):
        return 'utf-8'
    if encoding in ('ascii',):
        return 'ascii'
    if encoding in ('latin1', 'binary'):
        return 'latin-1'
    if encoding in ('hex',):
        return 'hex'
    return encoding


def _readBool(proto, buffer, offset, typeArgs, context):
    if offset + 1 > len(buffer):
        raise PartialReadError()
    value = struct.unpack_from('>b', buffer, offset)[0]
    return {'value': bool(value), 'size': 1}


def _writeBool(proto, value, buffer, offset, typeArgs, context):
    struct.pack_into('>b', buffer, offset, int(value) & 0xFF if int(value) >= 0 else int(value))
    return offset + 1


def _readBuffer(proto, buffer, offset, typeArgs, rootNode):
    cnt = getCount(proto, buffer, offset, typeArgs, rootNode)
    size, count = cnt['size'], cnt['count']
    offset += size
    if offset + count > len(buffer):
        raise PartialReadError()
    return {'value': bytes(buffer[offset:offset + count]), 'size': size + count}


def _writeBuffer(proto, value, buffer, offset, typeArgs, rootNode):
    if not isinstance(value, (bytes, bytearray)):
        value = bytes(value)
    offset = sendCount(proto, len(value), buffer, offset, typeArgs, rootNode)
    buffer[offset:offset + len(value)] = value
    return offset + len(value)


def _sizeOfBuffer(proto, value, typeArgs, rootNode):
    if not isinstance(value, (bytes, bytearray)):
        value = bytes(value)
    size = calcCount(proto, len(value), typeArgs, rootNode)
    return size + len(value)


def _readVoid(proto, buffer, offset, typeArgs, context):
    return {'value': None, 'size': 0}


def _writeVoid(proto, value, buffer, offset, typeArgs, context):
    return offset


def _generateBitMask(n):
    return (1 << n) - 1


def _readBitField(proto, buffer, offset, typeArgs, context):
    beginOffset = offset
    curVal = None
    bits = 0
    value = {}
    for field in typeArgs:
        size = field['size']
        signed = field.get('signed')
        name = field['name']
        currentSize = size
        val = 0
        while currentSize > 0:
            if bits == 0:
                if len(buffer) < offset + 1:
                    raise PartialReadError()
                curVal = buffer[offset]
                offset += 1
                bits = 8
            bitsToRead = min(currentSize, bits)
            val = (val << bitsToRead) | ((curVal & _generateBitMask(bits)) >> (bits - bitsToRead))
            bits -= bitsToRead
            currentSize -= bitsToRead
        if signed and val >= (1 << (size - 1)):
            val -= (1 << size)
        value[name] = val
    return {'value': value, 'size': offset - beginOffset}


def _writeBitField(proto, value, buffer, offset, typeArgs, context):
    toWrite = 0
    bits = 0
    for field in typeArgs:
        size = field['size']
        name = field['name']
        val = value[name]
        while size > 0:
            writeBits = min(8 - bits, size)
            toWrite = (toWrite << writeBits) | ((val >> (size - writeBits)) & _generateBitMask(writeBits))
            size -= writeBits
            bits += writeBits
            if bits == 8:
                buffer[offset] = toWrite & 0xFF
                offset += 1
                bits = 0
                toWrite = 0
    if bits != 0:
        buffer[offset] = (toWrite << (8 - bits)) & 0xFF
        offset += 1
    return offset


def _sizeOfBitField(proto, value, typeArgs, context):
    total = sum(field['size'] for field in typeArgs)
    return -(-total // 8)  # Math.ceil(total / 8)


def _readCString(proto, buffer, offset, typeArgs, context):
    size = 0
    while offset + size < len(buffer) and buffer[offset + size] != 0x00:
        size += 1
    if len(buffer) < offset + size + 1:
        raise PartialReadError()
    encoding = typeArgs.get('encoding', 'utf8') if typeArgs else 'utf8'
    return {'value': bytes(buffer[offset:offset + size]).decode(_enc(encoding)), 'size': size + 1}


def _writeCString(proto, value, buffer, offset, typeArgs, context):
    encoding = typeArgs.get('encoding', 'utf8') if typeArgs else 'utf8'
    data = value.encode(_enc(encoding))
    length = len(data)
    buffer[offset:offset + length] = data
    offset += length
    buffer[offset] = 0x00
    return offset + 1


def _sizeOfCString(proto, value, typeArgs, context):
    return len(value.encode('utf-8')) + 1


def _bitflagsMap(flags, shift, big):
    f = {}
    if isinstance(flags, list):
        for k, v in enumerate(flags):
            f[v] = (1 << k)
    elif shift:
        for k in flags:
            f[k] = (1 << flags[k])
    else:
        f = flags
    return f


def _readBitflags(proto, buffer, offset, typeArgs, rootNode):
    res = proto.read(buffer, offset, typeArgs['type'], rootNode)
    value = res['value']
    f = _bitflagsMap(typeArgs['flags'], typeArgs.get('shift'), typeArgs.get('big'))
    result = {'_value': value}
    for key in f:
        result[key] = (value & f[key]) == f[key]
    return {'value': result, 'size': res['size']}


def _writeBitflags(proto, value, buffer, offset, typeArgs, rootNode):
    f = _bitflagsMap(typeArgs['flags'], typeArgs.get('shift'), typeArgs.get('big'))
    val = value.get('_value') or 0
    for key in f:
        if value.get(key):
            val |= f[key]
    return proto.write(val, buffer, offset, typeArgs['type'], rootNode)


def _sizeOfBitflags(proto, value, typeArgs, rootNode):
    if not value:
        raise Exception('Missing field')
    f = _bitflagsMap(typeArgs['flags'], typeArgs.get('shift'), typeArgs.get('big'))
    mappedValue = value.get('_value') or 0
    for key in f:
        if value.get(key):
            mappedValue |= f[key]
    return proto.sizeOf(mappedValue, typeArgs['type'], rootNode)


# Variable-length low-precision vectors used for entity motion. The format packs
# three 15-bit axes and a scale into six bytes, with a VarInt scale extension.
_LPVEC3_DATA_BITS_MASK = 32767
_LPVEC3_MAX_QUANTIZED_VALUE = 32766.0
_LPVEC3_ABS_MIN_VALUE = 3.051944088384301e-5
_LPVEC3_ABS_MAX_VALUE = 1.7179869183e10


def _lpVec3Sanitize(value):
    if value != value:  # NaN
        return 0.0
    return max(-_LPVEC3_ABS_MAX_VALUE, min(value, _LPVEC3_ABS_MAX_VALUE))


def _lpVec3Pack(value):
    # JS Math.round rounds half-up (not Python's banker's rounding); the
    # domain here is always >= 0 so floor(x + 0.5) matches it exactly.
    return math.floor((value * 0.5 + 0.5) * _LPVEC3_MAX_QUANTIZED_VALUE + 0.5)


def _lpVec3Unpack(packed, shift):
    val = math.floor(packed / (2 ** shift)) & _LPVEC3_DATA_BITS_MASK
    clamped = 32766 if val > 32766 else val
    return (clamped * 2.0) / 32766.0 - 1.0


def _readLpVec3(proto, buffer, offset, typeArgs, rootNode):
    a = buffer[offset]
    if a == 0:
        return {'value': {'x': 0, 'y': 0, 'z': 0}, 'size': 1}

    b = buffer[offset + 1]
    c = struct.unpack_from('<I', buffer, offset + 2)[0]

    # Combine the six input bytes into one 48-bit value.
    packed = (c * 65536) + (b << 8) + a

    scale = a & 3
    size = 6

    if (a & 4) == 4:
        cnt = proto.read(buffer, offset + 6, 'varint', rootNode)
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


def _writeLpVec3(proto, value, buffer, offset, typeArgs, rootNode):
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

    # Layout: [Z (15)] [Y (15)] [X (15)] [Flags (3)]. JS truncates the
    # left-shift chain to 32 bits via `>>> 0` - Python's ints don't overflow
    # on their own, so that truncation has to be done explicitly here or the
    # high bits of Y that are meant to spill into high16 would just pile up
    # in low32 instead.
    low32 = (scaleByte | (pX << 3) | (pY << 18)) & 0xFFFFFFFF
    high16 = (((pY >> 14) & 0x01) | (pZ << 1)) & 0xFFFF

    struct.pack_into('<I', buffer, offset, low32)
    struct.pack_into('<H', buffer, offset + 4, high16)

    if needsContinuation:
        return proto.write(math.floor(scale / 4), buffer, offset + 6, 'varint', rootNode)

    return offset + 6


def _sizeOfLpVec3(proto, value, typeArgs, rootNode):
    maxAbs = max(abs(value['x']), abs(value['y']), abs(value['z']))
    if maxAbs < _LPVEC3_ABS_MIN_VALUE:
        return 1
    scale = math.ceil(maxAbs)
    if (scale & 3) != scale:
        return 6 + proto.sizeOf(math.floor(scale / 4), 'varint', rootNode)
    return 6


# UUID: 16 raw bytes on the wire, exposed as the usual dashed hex string
# (matches uuid_util.stringify/parse, the same convention mineflayer/
# pyflayer use everywhere else - player uuids, entity uuids, etc).
def _readUUID(proto, buffer, offset, typeArgs, context):
    if offset + 16 > len(buffer):
        raise PartialReadError()
    return {'value': _uuid_util.stringify(buffer[offset:offset + 16]), 'size': 16}


def _writeUUID(proto, value, buffer, offset, typeArgs, context):
    data = _uuid_util.parse(value)
    buffer[offset:offset + 16] = data
    return offset + 16


# restBuffer: consumes every remaining byte in the current buffer - used for
# whatever trailing field in a packet doesn't carry its own length prefix
# (the packet framing already delimits the overall payload).
def _readRestBuffer(proto, buffer, offset, typeArgs, context):
    return {'value': bytes(buffer[offset:]), 'size': len(buffer) - offset}


def _writeRestBuffer(proto, value, buffer, offset, typeArgs, context):
    if not isinstance(value, (bytes, bytearray)):
        value = bytes(value)
    buffer[offset:offset + len(value)] = value
    return offset + len(value)


def _sizeOfRestBuffer(proto, value, typeArgs, context):
    if not isinstance(value, (bytes, bytearray)):
        value = bytes(value)
    return len(value)


# anonymousNbt / anonOptionalNbt: the 1.20.2+ network NBT forms (root tag has
# no name on the wire; "optional" adds a leading presence byte). Full NBT
# reading/writing already lives in pyflayer.prismarine.nbt - these are thin
# adapters to the read/write/sizeOf triplet shape protodef expects.
def _readAnonymousNbt(proto, buffer, offset, typeArgs, context):
    node, size = _nbt.readAnonymousNbt(buffer, offset)
    return {'value': node, 'size': size}


def _writeAnonymousNbt(proto, value, buffer, offset, typeArgs, context):
    data = _nbt.writeAnonymousNbt(value)
    buffer[offset:offset + len(data)] = data
    return offset + len(data)


def _sizeOfAnonymousNbt(proto, value, typeArgs, context):
    return len(_nbt.writeAnonymousNbt(value))


def _readAnonOptionalNbt(proto, buffer, offset, typeArgs, context):
    node, size = _nbt.readAnonOptionalNbt(buffer, offset)
    return {'value': node, 'size': size}


def _writeAnonOptionalNbt(proto, value, buffer, offset, typeArgs, context):
    data = _nbt.writeAnonOptionalNbt(value)
    buffer[offset:offset + len(data)] = data
    return offset + len(data)


def _sizeOfAnonOptionalNbt(proto, value, typeArgs, context):
    return len(_nbt.writeAnonOptionalNbt(value))


# minecraft-data marks the two registryEntryHolder types "native", so the logic
# below follows node-minecraft-protocol's datatypes/compiler-minecraft.js instead
# of protodef.
#
# A holder is a single reference: either a direct registry id (VarInt n != 0,
# id = n - 1, no further bytes) or, when n == 0, an inline value of another type
# such as a tag name. Armor trim material/pattern, chat type, instrument and
# entity variants all use it.
#   typeArgs: {'baseName': <field name for the direct-id case>,
#              'otherwise': {'name': <field name>, 'type': <type for n==0>}}
def _readRegistryEntryHolder(proto, buffer, offset, typeArgs, rootNode):
    cnt = proto.read(buffer, offset, 'varint', rootNode)
    n, nSize = cnt['value'], cnt['size']
    if n != 0:
        return {'value': {typeArgs['baseName']: n - 1}, 'size': nSize}
    holder = proto.read(buffer, offset + nSize, typeArgs['otherwise']['type'], rootNode)
    return {'value': {typeArgs['otherwise']['name']: holder['value']}, 'size': nSize + holder['size']}


def _writeRegistryEntryHolder(proto, value, buffer, offset, typeArgs, rootNode):
    baseName = typeArgs['baseName']
    if baseName in value:
        return proto.write(value[baseName] + 1, buffer, offset, 'varint', rootNode)
    offset = proto.write(0, buffer, offset, 'varint', rootNode)
    return proto.write(value[typeArgs['otherwise']['name']], buffer, offset,
                        typeArgs['otherwise']['type'], rootNode)


def _sizeOfRegistryEntryHolder(proto, value, typeArgs, rootNode):
    baseName = typeArgs['baseName']
    if baseName in value:
        return proto.sizeOf(value[baseName] + 1, 'varint', rootNode)
    return (proto.sizeOf(0, 'varint', rootNode) +
            proto.sizeOf(value[typeArgs['otherwise']['name']], typeArgs['otherwise']['type'], rootNode))


# The set form, "IDSet" in protocol.json, is a tag-or-list reference: n == 0 means
# reference by tag (one value of typeArgs['base']['type']), otherwise n - 1 is the
# number of directly listed entries. Block and item id sets use it.
#   typeArgs: {'base': {'name': ..., 'type': ...},
#              'otherwise': {'name': ..., 'type': ...}}
def _readRegistryEntryHolderSet(proto, buffer, offset, typeArgs, rootNode):
    cnt = proto.read(buffer, offset, 'varint', rootNode)
    n, nSize = cnt['value'], cnt['size']
    if n == 0:
        base = proto.read(buffer, offset + nSize, typeArgs['base']['type'], rootNode)
        return {'value': {typeArgs['base']['name']: base['value']}, 'size': nSize + base['size']}
    entries = []
    accSize = nSize
    for _ in range(n - 1):
        entry = proto.read(buffer, offset + accSize, typeArgs['otherwise']['type'], rootNode)
        entries.append(entry['value'])
        accSize += entry['size']
    return {'value': {typeArgs['otherwise']['name']: entries}, 'size': accSize}


def _writeRegistryEntryHolderSet(proto, value, buffer, offset, typeArgs, rootNode):
    baseName = typeArgs['base']['name']
    if baseName in value:
        offset = proto.write(0, buffer, offset, 'varint', rootNode)
        return proto.write(value[baseName], buffer, offset, typeArgs['base']['type'], rootNode)
    entries = value[typeArgs['otherwise']['name']]
    offset = proto.write(len(entries) + 1, buffer, offset, 'varint', rootNode)
    for entry in entries:
        offset = proto.write(entry, buffer, offset, typeArgs['otherwise']['type'], rootNode)
    return offset


def _sizeOfRegistryEntryHolderSet(proto, value, typeArgs, rootNode):
    baseName = typeArgs['base']['name']
    if baseName in value:
        return (proto.sizeOf(0, 'varint', rootNode) +
                proto.sizeOf(value[baseName], typeArgs['base']['type'], rootNode))
    entries = value[typeArgs['otherwise']['name']]
    size = proto.sizeOf(len(entries) + 1, 'varint', rootNode)
    for entry in entries:
        size += proto.sizeOf(entry, typeArgs['otherwise']['type'], rootNode)
    return size


_utils_types = {
    'bool': [_readBool, _writeBool, 1, None],
    'pstring': [_readPString, _writePString, _sizeOfPString, None],
    'buffer': [_readBuffer, _writeBuffer, _sizeOfBuffer, None],
    'void': [_readVoid, _writeVoid, 0, None],
    'bitfield': [_readBitField, _writeBitField, _sizeOfBitField, None],
    'bitflags': [_readBitflags, _writeBitflags, _sizeOfBitflags, None],
    'cstring': [_readCString, _writeCString, _sizeOfCString, None],
    'mapper': [_readMapper, _writeMapper, _sizeOfMapper, None],
    'registryEntryHolder': [_readRegistryEntryHolder, _writeRegistryEntryHolder,
                            _sizeOfRegistryEntryHolder, None],
    'registryEntryHolderSet': [_readRegistryEntryHolderSet, _writeRegistryEntryHolderSet,
                               _sizeOfRegistryEntryHolderSet, None],
    'UUID': [_readUUID, _writeUUID, 16, None],
    'restBuffer': [_readRestBuffer, _writeRestBuffer, _sizeOfRestBuffer, None],
    'anonymousNbt': [_readAnonymousNbt, _writeAnonymousNbt, _sizeOfAnonymousNbt, None],
    'anonOptionalNbt': [_readAnonOptionalNbt, _writeAnonOptionalNbt, _sizeOfAnonOptionalNbt, None],
    'lpVec3': [_readLpVec3, _writeLpVec3, _sizeOfLpVec3, None],
    **_varint_types,
}


# structures datatypes (datatypes/structures.js)
def _readArray(proto, buffer, offset, typeArgs, rootNode):
    results = {'value': [], 'size': 0}
    cnt = getCount(proto, buffer, offset, typeArgs, rootNode)
    count, size = cnt['count'], cnt['size']
    offset += size
    results['size'] += size
    for i in range(int(count)):
        res = tryDoc(
            lambda offset=offset: proto.read(buffer, offset, typeArgs['type'], rootNode),
            i,
        )
        results['size'] += res['size']
        offset += res['size']
        results['value'].append(res['value'])
    return results


def _writeArray(proto, value, buffer, offset, typeArgs, rootNode):
    offset = sendCount(proto, len(value), buffer, offset, typeArgs, rootNode)
    for index, v in enumerate(value):
        offset = tryDoc(
            lambda v=v, offset=offset: proto.write(
                v, buffer, offset, typeArgs['type'], rootNode,
            ),
            index,
        )
    return offset


def _sizeOfArray(proto, value, typeArgs, rootNode):
    size = calcCount(proto, len(value), typeArgs, rootNode)
    for index, v in enumerate(value):
        size = tryDoc(
            lambda size=size, v=v: size + proto.sizeOf(v, typeArgs['type'], rootNode),
            index,
        )
    return size


# topBitSetTerminatedArray: a list with no separate count prefix - instead,
# the top bit of each element's first encoded byte says whether another
# element follows. That bit overlaps the element's own encoding, so reading
# an element means peeking its first byte, clearing the top bit in a local
# copy, decoding from that, then checking the original (unmasked) byte's top
# bit to know whether to continue.
def _readTopBitSetTerminatedArray(proto, buffer, offset, typeArgs, rootNode):
    elemType = typeArgs['type']
    cursor = offset
    data = []
    while True:
        marker = buffer[cursor]
        # Don't mutate the caller's buffer (it may be an immutable `bytes`
        # for reads) - decode from a masked local copy instead.
        local = bytearray(buffer[cursor:])
        local[0] &= 0x7F
        elem = proto.read(bytes(local), 0, elemType, rootNode)
        data.append(elem['value'])
        cursor += elem['size']
        if (marker & 0x80) == 0:
            return {'value': data, 'size': cursor - offset}


def _writeTopBitSetTerminatedArray(proto, value, buffer, offset, typeArgs, rootNode):
    elemType = typeArgs['type']
    cursor = offset
    n = len(value)
    for index, item in enumerate(value):
        firstByteOffset = cursor
        cursor = proto.write(item, buffer, cursor, elemType, rootNode)
        if index < n - 1:
            buffer[firstByteOffset] |= 0x80
    return cursor


def _sizeOfTopBitSetTerminatedArray(proto, value, typeArgs, rootNode):
    elemType = typeArgs['type']
    return sum(proto.sizeOf(v, elemType, rootNode) for v in value)


# entityMetadataLoop: entity metadata entries (index/type/value triples),
# terminated by a sentinel byte (endVal, 0xff in the real protocol) instead
# of a count prefix. Each entry's own first field is that same lookahead
# byte, so on a non-terminator peek the entry type reads it again as part of
# its own decode - only the initial peek is "extra". A fresh {} context is
# passed for each entry (matching upstream), not the surrounding rootNode.
def _readEntityMetadataLoop(proto, buffer, offset, typeArgs, rootNode):
    elemType = typeArgs['type']
    endVal = typeArgs['endVal']
    cursor = offset
    metadata = []
    while True:
        if cursor + 1 > len(buffer):
            raise PartialReadError()
        marker = buffer[cursor]
        if marker == endVal:
            return {'value': metadata, 'size': cursor + 1 - offset}
        result = proto.read(buffer, cursor, elemType, {})
        metadata.append(result['value'])
        cursor += result['size']


def _writeEntityMetadataLoop(proto, value, buffer, offset, typeArgs, rootNode):
    elemType = typeArgs['type']
    endVal = typeArgs['endVal']
    for item in value:
        offset = proto.write(item, buffer, offset, elemType, {})
    buffer[offset] = endVal
    return offset + 1


def _sizeOfEntityMetadataLoop(proto, value, typeArgs, rootNode):
    elemType = typeArgs['type']
    size = 1
    for item in value:
        size += proto.sizeOf(item, elemType, {})
    return size


def _readContainer(proto, buffer, offset, typeArgs, context):
    results = {'value': {'..': context}, 'size': 0}

    def do_field(field, off):
        readResults = proto.read(buffer, off[0], field['type'], results['value'])
        results['size'] += readResults['size']
        off[0] += readResults['size']
        if field.get('anon'):
            if readResults['value'] is not None:
                for key in readResults['value']:
                    results['value'][key] = readResults['value'][key]
        else:
            results['value'][field['name']] = readResults['value']

    off = [offset]
    for field in typeArgs:
        tryDoc(
            lambda field=field: do_field(field, off),
            field.get('name') or 'unknown',
        )
    # JS `delete obj['..']` is a silent no-op if the key is already gone (e.g. an
    # anon field's own nested container shares this same dict and already popped
    # it); Python's `del` would raise KeyError there, so use pop(..., None) to match.
    results['value'].pop('..', None)
    return results


def _writeContainer(proto, value, buffer, offset, typeArgs, context):
    value['..'] = context
    for field in typeArgs:
        payload = value if field.get('anon') else value[field['name']]
        offset = tryDoc(
            lambda payload=payload, offset=offset, field=field: proto.write(
                payload, buffer, offset, field['type'], value,
            ),
            field.get('name') or 'unknown')
    value.pop('..', None)
    return offset


def _sizeOfContainer(proto, value, typeArgs, context):
    value['..'] = context
    size = 0
    for field in typeArgs:
        payload = value if field.get('anon') else value[field['name']]
        size += tryDoc(
            lambda payload=payload, field=field: proto.sizeOf(
                payload, field['type'], value,
            ),
            field.get('name') or 'unknown',
        )
    value.pop('..', None)
    return size


def _readCount(proto, buffer, offset, typeArgs, rootNode):
    return proto.read(buffer, offset, typeArgs['type'], rootNode)


def _writeCount(proto, value, buffer, offset, typeArgs, rootNode):
    return proto.write(len(getField(typeArgs['countFor'], rootNode)), buffer, offset, typeArgs['type'], rootNode)


def _sizeOfCount(proto, value, typeArgs, rootNode):
    return proto.sizeOf(len(getField(typeArgs['countFor'], rootNode)), typeArgs['type'], rootNode)


_structures_types = {
    'array': [_readArray, _writeArray, _sizeOfArray, None],
    'topBitSetTerminatedArray': [_readTopBitSetTerminatedArray, _writeTopBitSetTerminatedArray,
                                 _sizeOfTopBitSetTerminatedArray, None],
    'entityMetadataLoop': [_readEntityMetadataLoop, _writeEntityMetadataLoop,
                           _sizeOfEntityMetadataLoop, None],
    'count': [_readCount, _writeCount, _sizeOfCount, None],
    'container': [_readContainer, _writeContainer, _sizeOfContainer, None],
}


# conditional datatypes (datatypes/conditional.js)
def _resolve_switch_fields(proto, fields):
    # Resolve keys starting with '/' to the value of the referenced type variable.
    for field in list(fields.keys()):
        if isinstance(field, str) and field.startswith('/'):
            fields[proto.types[field[1:]]] = fields[field]
            del fields[field]


def _js_key(v):
    # JS object property access coerces keys to strings (fields[compareTo]).
    if v is True:
        return 'true'
    if v is False:
        return 'false'
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _field_key(fields, compareTo):
    # Return the actual key in `fields` matching compareTo under JS coercion, or None.
    if compareTo in fields:
        return compareTo
    js = _js_key(compareTo)
    if js in fields:
        return js
    return None


def _switch_target(proto, typeArgs, rootNode):
    compareToValue = typeArgs.get('compareToValue')
    compareTo = compareToValue if compareToValue is not None else getField(typeArgs['compareTo'], rootNode)
    fields = typeArgs['fields']
    defVal = typeArgs.get('default')
    key = _field_key(fields, compareTo)
    if key is None and defVal is None:
        raise Exception(str(compareTo) + ' has no associated fieldInfo in switch')
    _resolve_switch_fields(proto, fields)
    key = _field_key(fields, compareTo)
    caseDefault = key is None
    resultingType = defVal if caseDefault else fields[key]
    return caseDefault, compareTo, getFieldInfo(resultingType)


def _readSwitch(proto, buffer, offset, typeArgs, rootNode):
    caseDefault, compareTo, fieldInfo = _switch_target(proto, typeArgs, rootNode)
    return tryDoc(lambda: proto.read(buffer, offset, fieldInfo, rootNode),
                  'default' if caseDefault else compareTo)


def _writeSwitch(proto, value, buffer, offset, typeArgs, rootNode):
    caseDefault, compareTo, fieldInfo = _switch_target(proto, typeArgs, rootNode)
    return tryDoc(lambda: proto.write(value, buffer, offset, fieldInfo, rootNode),
                  'default' if caseDefault else compareTo)


def _sizeOfSwitch(proto, value, typeArgs, rootNode):
    caseDefault, compareTo, fieldInfo = _switch_target(proto, typeArgs, rootNode)
    return tryDoc(lambda: proto.sizeOf(value, fieldInfo, rootNode),
                  'default' if caseDefault else compareTo)


def _readOption(proto, buffer, offset, typeArgs, context):
    if len(buffer) < offset + 1:
        raise PartialReadError()
    val = buffer[offset]
    offset += 1
    if val != 0:
        retval = proto.read(buffer, offset, typeArgs, context)
        retval['size'] += 1
        return retval
    else:
        return {'size': 1, 'value': None}


def _writeOption(proto, value, buffer, offset, typeArgs, context):
    if value is not None:
        buffer[offset] = 1
        offset += 1
        offset = proto.write(value, buffer, offset, typeArgs, context)
    else:
        buffer[offset] = 0
        offset += 1
    return offset


def _sizeOfOption(proto, value, typeArgs, context):
    return 1 if value is None else proto.sizeOf(value, typeArgs, context) + 1


_conditional_types = {
    'switch': [_readSwitch, _writeSwitch, _sizeOfSwitch, None],
    'option': [_readOption, _writeOption, _sizeOfOption, None],
}


# extendType / findArgs / setField (protodef.js)
def _findArgs(defaultTypeArgs):
    acc = []

    def walk(v, path):
        if isinstance(v, str) and v[:1] == '$':
            acc.append({'path': path, 'val': v[1:]})
        elif isinstance(v, list):
            for i, item in enumerate(v):
                walk(item, path + '.' + str(i) if path else str(i))
        elif isinstance(v, dict):
            for k, item in v.items():
                walk(item, path + '.' + str(k) if path else str(k))

    if isinstance(defaultTypeArgs, (list, dict)):
        walk(defaultTypeArgs, '')
    return acc


def _setField(path, val, into):
    c = path.split('.')
    i = 0
    while i < len(c) - 1:
        key = c[i]
        into = into[int(key)] if isinstance(into, list) else into[key]
        i += 1
    last = c[-1]
    if isinstance(into, list):
        into[int(last)] = val
    else:
        into[last] = val


def _extendType(functions, defaultTypeArgs):
    argPos = _findArgs(defaultTypeArgs)

    def produceArgs(typeArgs):
        args = copy.deepcopy(defaultTypeArgs)
        for v in argPos:
            _setField(v['path'], (typeArgs or {}).get(v['val']), args)
        return args

    def read(proto, buffer, offset, typeArgs, context):
        return functions[0](proto, buffer, offset, produceArgs(typeArgs), context)

    def write(proto, value, buffer, offset, typeArgs, context):
        return functions[1](proto, value, buffer, offset, produceArgs(typeArgs), context)

    def sizeOf(proto, value, typeArgs, context):
        if callable(functions[2]):
            return functions[2](proto, value, produceArgs(typeArgs), context)
        return functions[2]

    return [read, write, sizeOf]


def _isFieldInfo(type):
    return (isinstance(type, str)
            or (isinstance(type, list) and isinstance(type[0], str))
            or (isinstance(type, dict) and type.get('type') is not None))


class _LazyTypeRef:
    """Stand-in for a [read, write, sizeOf] functions list that resolves the
    named base type from proto.types lazily, on first actual index access,
    instead of at registration time.

    A single addTypes() call processes a protocol.json 'types' dict in
    whatever order Python (like JS) iterates its keys - insertion order. If an
    earlier entry uses the type-alias/extend shorthand (e.g. `"foo": ["bar",
    {...}]`) to reference a type defined *later* in that same dict (a forward
    reference), resolving `proto.types[type]` eagerly at registration time
    fails even though the reference is perfectly valid once every entry has
    been added - which is exactly how upstream node-protodef resolves it: at
    actual read/write/sizeOf use time, never at registration time. Newer
    Minecraft protocol.json files (e.g. IDSet -> registryEntryHolderSet)
    exercise this ordering; without this, addType raises a raw KeyError for
    the referenced type name.
    """
    __slots__ = ('_proto', '_name')

    def __init__(self, proto, name):
        self._proto = proto
        self._name = name

    def __getitem__(self, index):
        target = self._proto.types.get(self._name)
        if target is None:
            raise KeyError(self._name)
        return target[index]


# ProtoDef (protodef.js)
class ProtoDef:
    def __init__(self, validation=True):
        self.types = {}
        # protodef-validator is not ported; validation is a no-op.
        self.validator = None
        self.addDefaultTypes()

    def addDefaultTypes(self):
        self.addTypes(_numeric_types)
        self.addTypes(_utils_types)
        self.addTypes(_structures_types)
        self.addTypes(_conditional_types)

    def addProtocol(self, protocolData, path):
        def recursiveAddTypes(data, path):
            if data is None:
                return
            if data.get('types'):
                self.addTypes(data['types'])
            recursiveAddTypes(data.get(path[0]) if path else None, path[1:])
        recursiveAddTypes(protocolData, path)

    def addType(self, name, functions, validate=True):
        if functions == 'native':
            return
        if _isFieldInfo(functions):
            info = getFieldInfo(functions)
            type = info['type']
            typeArgs = info.get('typeArgs')
            # Empty type arguments are valid for types such as empty containers.
            if typeArgs is not None:
                self.types[name] = _extendType(_LazyTypeRef(self, type), typeArgs)
            else:
                self.types[name] = _LazyTypeRef(self, type)
        else:
            self.types[name] = functions

    def addTypes(self, types):
        for name in types:
            self.addType(name, types[name], False)

    def setVariable(self, key, val):
        self.types[key] = val

    def read(self, buffer, cursor, _fieldInfo, rootNodes):
        info = getFieldInfo(_fieldInfo)
        type = info['type']
        typeArgs = info.get('typeArgs')
        typeFunctions = self.types.get(type)
        if not typeFunctions:
            raise Exception('missing data type: ' + str(type))
        return typeFunctions[0](self, buffer, cursor, typeArgs, rootNodes)

    def write(self, value, buffer, offset, _fieldInfo, rootNode):
        info = getFieldInfo(_fieldInfo)
        type = info['type']
        typeArgs = info.get('typeArgs')
        typeFunctions = self.types.get(type)
        if not typeFunctions:
            raise Exception('missing data type: ' + str(type))
        return typeFunctions[1](self, value, buffer, offset, typeArgs, rootNode)

    def sizeOf(self, value, _fieldInfo, rootNode):
        info = getFieldInfo(_fieldInfo)
        type = info['type']
        typeArgs = info.get('typeArgs')
        typeFunctions = self.types.get(type)
        if not typeFunctions:
            raise Exception('missing data type: ' + str(type))
        if callable(typeFunctions[2]):
            return typeFunctions[2](self, value, typeArgs, rootNode)
        else:
            return typeFunctions[2]

    def createPacketBuffer(self, type, packet):
        def _size():
            return self.sizeOf(packet, type, {})

        def _size_err(e):
            e.args = (f'SizeOf error for {getattr(e, "field", None)} : {e}',)
            raise e
        length = tryCatch(_size, _size_err)
        buffer = bytearray(length)

        def _write():
            return self.write(packet, buffer, 0, type, {})

        def _write_err(e):
            e.args = (f'Write error for {getattr(e, "field", None)} : {e}',)
            raise e
        tryCatch(_write, _write_err)
        return bytes(buffer)

    def parsePacketBuffer(self, type, buffer, offset=0):
        def _read():
            return self.read(buffer, offset, type, {})

        def _read_err(e):
            e.args = (f'Read error for {getattr(e, "field", None)} : {e}',)
            raise e
        res = tryCatch(_read, _read_err)
        value, size = res['value'], res['size']
        return {
            'data': value,
            'metadata': {'size': size},
            'buffer': bytes(buffer[:size]),
            'fullBuffer': buffer,
        }


# serializer.js (non-stream: only the packet-buffer helpers used by the client)
class Serializer:
    def __init__(self, proto, mainType):
        self.proto = proto
        self.mainType = mainType

    def createPacketBuffer(self, packet):
        return self.proto.createPacketBuffer(self.mainType, packet)


class Parser:
    def __init__(self, proto, mainType):
        self.proto = proto
        self.mainType = mainType

    def parsePacketBuffer(self, buffer):
        return self.proto.parsePacketBuffer(self.mainType, buffer)


class FullPacketParser:
    def __init__(self, proto, mainType, noErrorLogging=False):
        self.proto = proto
        self.mainType = mainType
        self.noErrorLogging = noErrorLogging

    def parsePacketBuffer(self, buffer):
        return self.proto.parsePacketBuffer(self.mainType, buffer)


# module-level default instance's type table (index.js exposes `types`)
_default = ProtoDef()
types = _default.types
