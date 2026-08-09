# Ported from uuid-1345 and minecraft-protocol's UUID helpers.
import hashlib
import uuid as _uuid


def stringify(buffer):
    """uuid-1345 UUID.stringify(buffer): 16 raw bytes -> canonical dashed string."""
    b = bytes(buffer[:16])
    return str(_uuid.UUID(bytes=b))


def parse(string):
    """uuid-1345 UUID.parse(str): canonical string -> 16 raw bytes."""
    return _uuid.UUID(str(string)).bytes


def v4():
    return str(_uuid.uuid4())


# uuid-1345 exposes v4fast(); functionally a random v4 string here.
v4fast = v4


def v3(namespace, name):
    """uuid-1345 UUID.v3({namespace, name}) -- standard RFC4122 v3 (MD5)."""
    ns = namespace if isinstance(namespace, _uuid.UUID) else _uuid.UUID(str(namespace))
    return str(_uuid.uuid3(ns, name))


def _javaUUID(s):
    # Java UUID.nameUUIDFromBytes: md5 with version 3 + RFC4122 variant bits.
    buffer = bytearray(hashlib.md5(s.encode('utf-8')).digest())
    buffer[6] = (buffer[6] & 0x0f) | 0x30
    buffer[8] = (buffer[8] & 0x3f) | 0x80
    return bytes(buffer)


def nameToMcOfflineUUID(name):
    """Offline-mode UUID derived from a username (matches vanilla)."""
    return stringify(_javaUUID('OfflinePlayer:' + name))


def fromIntArray(arr):
    """4x int32 (as sent in some packets) -> hex uuid string."""
    buf = bytearray(16)
    for index, num in enumerate(arr):
        v = int(num) & 0xFFFFFFFF
        buf[index * 4:index * 4 + 4] = v.to_bytes(4, 'big')
    return buf.hex()


class UUID:
    """Lightweight stand-in for the uuid-1345 UUID class (`new UUID(bytes).toString()`)."""

    def __init__(self, value):
        if isinstance(value, (bytes, bytearray)):
            self._bytes = bytes(value[:16])
        else:
            self._bytes = _uuid.UUID(str(value)).bytes

    def toString(self):
        return stringify(self._bytes)

    def __str__(self):
        return self.toString()
