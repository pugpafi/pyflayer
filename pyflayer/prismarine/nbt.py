# Ported from prismarine-nbt@2.
"""Read and write Minecraft NBT in the prismarine tree format.

Tree shape (same as the JS library)::

    {'type': 'compound', 'name': '', 'value': {
        'stringTest': {'type': 'string', 'value': 'hello'},
        'listTest':   {'type': 'list', 'value': {'type': 'int', 'value': [1, 2, 3]}},
        ...
    }}

Tag types: ``end, byte, short, int, long, float, double, byteArray, string,
list, compound, intArray, longArray``.

Formats: ``'big'`` (Java Edition), ``'little'`` (Bedrock disk), ``'littleVarint'``
(Bedrock network: zigzag varint int/long, varint string lengths, zigzag list/array
counts, little-endian short/float/double).

!! DEVIATION FROM THE JS LIBRARY -- long representation !!
    In prismarine-nbt (JS) a TAG_Long value is the pair ``[hi, lo]`` of two signed
    32-bit halves (JS numbers cannot hold 64-bit ints). In this Python port a long
    is a **plain Python int** (arbitrary precision), both in parsed trees and in
    trees you build with :func:`long_`. ``simplify`` therefore also yields plain
    ints for longs (JS yields the ``[hi, lo]`` pair). The writers additionally
    accept a 2-element ``[hi, lo]`` sequence for a long value, for code ported
    verbatim from JS, and convert it to the equivalent 64-bit integer.

Constructors mirror the JS builder namespace. Names that would collide with
Python builtins/keywords carry a trailing underscore (``int_``, ``float_``,
``list_``, ``long_``, ``bool_``) but the exact JS names also work via module
attribute access (``nbt.int``, ``nbt.float``, ``nbt.list``, ``nbt.long``,
``nbt.bool``), implemented with PEP 562 module ``__getattr__``.

``parse`` is a plain synchronous function (the JS promise/callback forms are not
needed under asyncio -- there is no I/O here). It returns the tuple
``(parsed, type, metadata)`` where ``metadata['size']`` is the number of payload
bytes consumed (of the decompressed buffer).
"""

import gzip as _gzip_mod
import struct

# Tag ids

TAG_IDS = {
    'end': 0,
    'byte': 1,
    'short': 2,
    'int': 3,
    'long': 4,
    'float': 5,
    'double': 6,
    'byteArray': 7,
    'string': 8,
    'list': 9,
    'compound': 10,
    'intArray': 11,
    'longArray': 12
}
TAG_NAMES = {v: k for k, v in TAG_IDS.items()}


def _tagName(tagId):
    try:
        return TAG_NAMES[tagId]
    except KeyError:
        raise ValueError(f'unknown nbt tag id {tagId}')


def _tagId(typeName):
    try:
        return TAG_IDS[typeName]
    except KeyError:
        raise ValueError(f"unknown nbt tag type '{typeName}'")


# Varint / zigzag primitives (littleVarint format)

def _readVarint(data, offset):
    result = 0
    shift = 0
    while True:
        b = data[offset]
        offset += 1
        result |= (b & 0x7f) << shift
        if not (b & 0x80):
            return result, offset
        shift += 7
        if shift > 63:
            raise ValueError('varint is too big')


def _writeVarint(out, value):
    if value < 0:
        raise ValueError('cannot write negative unsigned varint')
    while True:
        b = value & 0x7f
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return


def _zigzagDecode(u):
    return (u >> 1) ^ -(u & 1)


# Scalar codecs (one per wire format)

class _StructCodec:
    """Fixed-width scalar codec ('big' and 'little' formats)."""

    def __init__(self, endian):
        self._byte = struct.Struct(endian + 'b')
        self._short = struct.Struct(endian + 'h')
        self._int = struct.Struct(endian + 'i')
        self._long = struct.Struct(endian + 'q')
        self._float = struct.Struct(endian + 'f')
        self._double = struct.Struct(endian + 'd')
        self._ushort = struct.Struct(endian + 'H')

    # -- reads: return (value, newOffset)
    def readByte(self, data, offset):
        return self._byte.unpack_from(data, offset)[0], offset + 1

    def readShort(self, data, offset):
        return self._short.unpack_from(data, offset)[0], offset + 2

    def readInt(self, data, offset):
        return self._int.unpack_from(data, offset)[0], offset + 4

    def readLong(self, data, offset):
        return self._long.unpack_from(data, offset)[0], offset + 8

    def readFloat(self, data, offset):
        return self._float.unpack_from(data, offset)[0], offset + 4

    def readDouble(self, data, offset):
        return self._double.unpack_from(data, offset)[0], offset + 8

    # list/array element counts
    readCount = readInt

    def readString(self, data, offset):
        n = self._ushort.unpack_from(data, offset)[0]
        offset += 2
        if offset + n > len(data):
            raise ValueError('nbt string runs past end of buffer')
        # Node's Buffer.toString('utf8') never throws; mirror that leniency.
        return data[offset:offset + n].decode('utf-8', errors='replace'), offset + n

    # -- writes: append to bytearray `out`
    def writeByte(self, out, value):
        out += self._byte.pack(int(value))

    def writeShort(self, out, value):
        out += self._short.pack(int(value))

    def writeInt(self, out, value):
        out += self._int.pack(int(value))

    def writeLong(self, out, value):
        out += self._long.pack(_toLong(value))

    def writeFloat(self, out, value):
        out += self._float.pack(value)

    def writeDouble(self, out, value):
        out += self._double.pack(value)

    writeCount = writeInt

    def writeString(self, out, value):
        raw = str(value).encode('utf-8')
        out += self._ushort.pack(len(raw))
        out += raw


class _VarintCodec(_StructCodec):
    """'littleVarint' (Bedrock network) codec: little-endian scalars except that
    int/long are zigzag varints and string/array/list lengths are varints, matching
    prismarine-nbt's nbt-varint protodef schema."""

    def __init__(self):
        super().__init__('<')

    def readInt(self, data, offset):
        u, offset = _readVarint(data, offset)
        return _zigzagDecode(u), offset

    def readLong(self, data, offset):
        u, offset = _readVarint(data, offset)
        return _zigzagDecode(u), offset

    readCount = readInt

    def readString(self, data, offset):
        n, offset = _readVarint(data, offset)
        if offset + n > len(data):
            raise ValueError('nbt string runs past end of buffer')
        return data[offset:offset + n].decode('utf-8', errors='replace'), offset + n

    def writeInt(self, out, value):
        v = int(value)
        _writeVarint(out, ((v << 1) ^ (v >> 31)) & 0xFFFFFFFF)

    def writeLong(self, out, value):
        v = _toLong(value)
        _writeVarint(out, ((v << 1) ^ (v >> 63)) & 0xFFFFFFFFFFFFFFFF)

    writeCount = writeInt

    def writeString(self, out, value):
        raw = str(value).encode('utf-8')
        _writeVarint(out, len(raw))
        out += raw


_CODECS = {
    'big': _StructCodec('>'),
    'little': _StructCodec('<'),
    'littleVarint': _VarintCodec()
}


def _codec(format):
    try:
        return _CODECS[format]
    except KeyError:
        raise ValueError(f"unknown nbt format '{format}' (expected 'big', 'little' or 'littleVarint')")


def _toLong(value):
    # Accept the JS prismarine-nbt [hi, lo] pair for source compatibility.
    # (`list` here is the builtin -- the JS-name builder aliases live only in
    # module __getattr__, not in the module globals.)
    if isinstance(value, (tuple, list)):
        hi, lo = value
        return (int(hi) << 32) | (int(lo) & 0xFFFFFFFF)
    return int(value)


# Payload read/write

def _readPayload(data, offset, tagId, c):
    if tagId == 1:
        return c.readByte(data, offset)
    if tagId == 2:
        return c.readShort(data, offset)
    if tagId == 3:
        return c.readInt(data, offset)
    if tagId == 4:
        return c.readLong(data, offset)
    if tagId == 5:
        return c.readFloat(data, offset)
    if tagId == 6:
        return c.readDouble(data, offset)
    if tagId == 7:  # byteArray
        count, offset = c.readCount(data, offset)
        values = []
        for _ in range(count):
            v, offset = c.readByte(data, offset)
            values.append(v)
        return values, offset
    if tagId == 8:
        return c.readString(data, offset)
    if tagId == 9:  # list
        elemId = data[offset]
        offset += 1
        count, offset = c.readCount(data, offset)
        values = []
        for _ in range(count):
            v, offset = _readPayload(data, offset, elemId, c)
            values.append(v)
        return {'type': _tagName(elemId), 'value': values}, offset
    if tagId == 10:  # compound
        value = {}
        while True:
            childId = data[offset]
            offset += 1
            if childId == 0:  # TAG_End
                break
            name, offset = c.readString(data, offset)
            v, offset = _readPayload(data, offset, childId, c)
            value[name] = {'type': _tagName(childId), 'value': v}
        return value, offset
    if tagId == 11:  # intArray
        count, offset = c.readCount(data, offset)
        values = []
        for _ in range(count):
            v, offset = c.readInt(data, offset)
            values.append(v)
        return values, offset
    if tagId == 12:  # longArray
        count, offset = c.readCount(data, offset)
        values = []
        for _ in range(count):
            v, offset = c.readLong(data, offset)
            values.append(v)
        return values, offset
    raise ValueError(f'unknown nbt tag id {tagId}')


def _writePayload(out, tagId, value, c):
    if tagId == 1:
        c.writeByte(out, value)
    elif tagId == 2:
        c.writeShort(out, value)
    elif tagId == 3:
        c.writeInt(out, value)
    elif tagId == 4:
        c.writeLong(out, value)
    elif tagId == 5:
        c.writeFloat(out, value)
    elif tagId == 6:
        c.writeDouble(out, value)
    elif tagId == 7:
        c.writeCount(out, len(value))
        for v in value:
            c.writeByte(out, v)
    elif tagId == 8:
        c.writeString(out, value)
    elif tagId == 9:
        elems = value.get('value') or []
        elemType = value.get('type') or 'end'
        if not elems and elemType != 'end':
            # JS protodef happily writes an empty list of any element type; keep it.
            pass
        elemId = _tagId(elemType)
        out.append(elemId)
        c.writeCount(out, len(elems))
        for v in elems:
            _writePayload(out, elemId, v, c)
    elif tagId == 10:
        for name, node in value.items():
            childId = _tagId(node['type'])
            out.append(childId)
            c.writeString(out, name)
            _writePayload(out, childId, node['value'], c)
        out.append(0)  # TAG_End
    elif tagId == 11:
        c.writeCount(out, len(value))
        for v in value:
            c.writeInt(out, v)
    elif tagId == 12:
        c.writeCount(out, len(value))
        for v in value:
            c.writeLong(out, v)
    else:
        raise ValueError(f'unknown nbt tag id {tagId}')


def _readTag(data, offset, c, anonymous=False):
    """Read one full tag (id [+ name] + payload). Returns (node, newOffset)."""
    tagId = data[offset]
    offset += 1
    if tagId == 0:
        raise ValueError('unexpected TAG_End at root of nbt')
    if anonymous:
        name = ''
    else:
        name, offset = c.readString(data, offset)
    value, offset = _readPayload(data, offset, tagId, c)
    return {'type': _tagName(tagId), 'name': name, 'value': value}, offset


def _writeTag(out, node, c, anonymous=False):
    tagId = _tagId(node['type'])
    out.append(tagId)
    if not anonymous:
        c.writeString(out, node.get('name') or '')
    _writePayload(out, tagId, node['value'], c)


# Public API: parse / write

def _hasGzipHeader(data):
    return len(data) >= 2 and data[0] == 0x1f and data[1] == 0x8b


def _hasBedrockLevelHeader(data):
    # Bedrock level.dat: [version: le u32][payload length: le u32] with a small
    # version number, so bytes 1..3 are zero. Same heuristic as the JS library.
    return len(data) > 8 and data[1] == 0 and data[2] == 0 and data[3] == 0


def parseUncompressed(data, format='big'):
    """Parse a single named tag from `data` (no compression). Returns the node."""
    c = _codec(format)
    node, _size = _readTag(bytes(data), 0, c)
    return node


def parse(data, format=None):
    """Parse possibly-gzipped NBT, auto-detecting the format when not given.

    Returns ``(parsed, type, metadata)`` where `type` is the format actually
    used ('big' | 'little' | 'littleVarint') and ``metadata['size']`` is the
    number of bytes of the (decompressed) payload that were consumed.

    Plain synchronous function -- the JS promise/callback forms are unnecessary.
    """
    data = bytes(data)
    metadata = {}
    fmt = format
    if _hasGzipHeader(data):
        data = _gzip_mod.decompress(data)
        metadata['compressed'] = True
    elif fmt is None and _hasBedrockLevelHeader(data):
        # Bedrock level.dat: strip the 8-byte header, force little-endian.
        fmt = 'little'
        metadata['levelDbVersion'] = int.from_bytes(data[0:4], 'little')
        data = data[8:]

    formats = [fmt] if fmt else ['big', 'little', 'littleVarint']
    lastError = None
    for f in formats:
        try:
            node, size = _readTag(data, 0, _codec(f))
        except (struct.error, IndexError, ValueError, OverflowError) as e:
            lastError = e
            continue
        metadata['size'] = size
        return node, f, metadata
    raise ValueError(f'could not parse nbt in any format ({formats}): {lastError}')


def writeUncompressed(value, format='big'):
    """Serialize a full named tag node to bytes (no compression)."""
    out = bytearray()
    _writeTag(out, value, _codec(format))
    return bytes(out)


# Proto-style helpers (the datatypes minecraft-protocol registers with protodef)
# 'nbt'            : one named tag (id + name + payload)
# 'optionalNbt'    : 0x00 byte means absent, otherwise a named tag
# 'anonymousNbt'   : 1.20.2+ network form -- root tag has NO name on the wire
# 'anonOptionalNbt': 0x00 byte means absent, otherwise anonymousNbt
# Readers take (data, offset=0, format='big') and return (node_or_None, size);
# writers take (node_or_None, format='big') and return bytes.

def readNbt(data, offset=0, format='big'):
    data = bytes(data)
    node, end = _readTag(data, offset, _codec(format))
    return node, end - offset


def writeNbt(node, format='big'):
    out = bytearray()
    _writeTag(out, node, _codec(format))
    return bytes(out)


def readOptionalNbt(data, offset=0, format='big'):
    data = bytes(data)
    if data[offset] == 0:
        return None, 1
    node, end = _readTag(data, offset, _codec(format))
    return node, end - offset


def writeOptionalNbt(node, format='big'):
    if node is None:
        return b'\x00'
    return writeNbt(node, format)


def readAnonymousNbt(data, offset=0, format='big'):
    data = bytes(data)
    node, end = _readTag(data, offset, _codec(format), anonymous=True)
    return node, end - offset


def writeAnonymousNbt(node, format='big'):
    out = bytearray()
    _writeTag(out, node, _codec(format), anonymous=True)
    return bytes(out)


def readAnonOptionalNbt(data, offset=0, format='big'):
    data = bytes(data)
    if data[offset] == 0:
        return None, 1
    node, end = _readTag(data, offset, _codec(format), anonymous=True)
    return node, end - offset


def writeAnonOptionalNbt(node, format='big'):
    if node is None:
        return b'\x00'
    return writeAnonymousNbt(node, format)


# simplify (exact port of prismarine-nbt simplify)

def simplify(data):
    def transform(value, type):
        if type == 'compound':
            return {key: simplify(value[key]) for key in value}
        if type == 'list':
            return [transform(v, value['type']) for v in value['value']]
        return value
    return transform(data['value'], data['type'])


# equal

def equal(nbt1, nbt2):
    """Deep structural comparison of two nbt nodes.

    Compares `type` and `value` recursively; `name` keys are ignored (nested
    builder nodes carry a name while parsed nested nodes do not, so comparing
    names would make writer-input vs parsed-output trees unequal).
    """
    def eq(a, b):
        if isinstance(a, dict) and isinstance(b, dict):
            keysA = set(a.keys()) - {'name'}
            keysB = set(b.keys()) - {'name'}
            if keysA != keysB:
                return False
            return all(eq(a[k], b[k]) for k in keysA)
        if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
            if len(a) != len(b):
                return False
            return all(eq(x, y) for x, y in zip(a, b))
        return a == b
    return eq(nbt1, nbt2)


# Builder namespace (JS: nbt.comp, nbt.list, nbt.int, ...)

def short(value):
    return {'type': 'short', 'value': value}


def byte(value):
    return {'type': 'byte', 'value': value}


def string(value):
    return {'type': 'string', 'value': value}


def comp(value, name=''):
    return {'type': 'compound', 'name': name, 'value': value}


def int_(value):
    return {'type': 'int', 'value': value}


def long_(value):
    """Long tag node. Value is a plain Python int (see module docstring)."""
    return {'type': 'long', 'value': _toLong(value)}


def float_(value):
    return {'type': 'float', 'value': value}


def double(value):
    return {'type': 'double', 'value': value}


def bool_(value):
    return {'type': 'byte', 'value': 1 if value else 0}


def byteArray(value):
    return {'type': 'byteArray', 'value': value}


def shortArray(value):
    # Present in the JS builder for Bedrock legacy data; there is no Java NBT
    # shortArray tag id, so the writers reject it.
    return {'type': 'shortArray', 'value': value}


def intArray(value):
    return {'type': 'intArray', 'value': value}


def longArray(value):
    return {'type': 'longArray', 'value': [_toLong(v) for v in value]}


def list_(value=None, name=''):
    """List tag node. `value` is a tag node whose value is the element array,
    e.g. ``list_(comp([{...}, {...}]))`` -- exactly like JS ``nbt.list(nbt.comp([...]))``."""
    if value is None:
        inner = {'type': 'end', 'value': []}
    else:
        inner = {'type': value.get('type', 'end'), 'value': value.get('value', [])}
    return {'type': 'list', 'name': name, 'value': inner}


# protodef integration (prismarine-nbt addTypesToInterpreter + nbt.proto)
# minecraft-protocol registers these network-NBT types onto its ProtoDef instance
# (serializer.js: nbt.addTypesToInterperter('big', proto)). Network NBT is big-endian.

def _fmt_of(type):
    if type == 'little':
        return 'little'
    if type == 'littleVarint':
        # bedrock little-endian varint form; not used by pc mineflayer.
        return 'little'
    return 'big'


def _mk_nbt_type(reader, writer, fmt):
    def r(proto, buffer, offset, typeArgs, context):
        node, size = reader(buffer, offset, fmt)
        return {'value': node, 'size': size}

    def w(proto, value, buffer, offset, typeArgs, context):
        data = writer(value, fmt)
        buffer[offset:offset + len(data)] = data
        return offset + len(data)

    def s(proto, value, typeArgs, context):
        return len(writer(value, fmt))

    return [r, w, s, None]


def addTypesToInterpreter(type, proto):
    """Register nbt / optionalNbt / anonymousNbt / anonOptionalNbt on a ProtoDef."""
    fmt = _fmt_of(type)
    proto.types['nbt'] = _mk_nbt_type(readNbt, writeNbt, fmt)
    proto.types['optionalNbt'] = _mk_nbt_type(readOptionalNbt, writeOptionalNbt, fmt)
    proto.types['anonymousNbt'] = _mk_nbt_type(readAnonymousNbt, writeAnonymousNbt, fmt)
    proto.types['anonOptionalNbt'] = _mk_nbt_type(readAnonOptionalNbt, writeAnonOptionalNbt, fmt)
    return proto


# minecraft-protocol serializer.js calls the misspelled name; keep both.
addTypesToInterperter = addTypesToInterpreter


def _make_proto():
    from pyflayer.protocol.protodef import ProtoDef
    p = ProtoDef(False)
    addTypesToInterpreter('big', p)
    return p


_proto_cache = {}


# JS-exact builder names (nbt.int, nbt.float, nbt.list, nbt.long, nbt.bool)
# via PEP 562 so builtins are not shadowed inside this module. Also lazily exposes
# `nbt.proto` (a ProtoDef with network-NBT types) used by datatypes/minecraft.
_JS_NAME_ALIASES = {
    'int': int_,
    'float': float_,
    'list': list_,
    'long': long_,
    'bool': bool_
}


def __getattr__(name):
    if name == 'proto':
        if 'big' not in _proto_cache:
            _proto_cache['big'] = _make_proto()
        return _proto_cache['big']
    try:
        return _JS_NAME_ALIASES[name]
    except KeyError:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
