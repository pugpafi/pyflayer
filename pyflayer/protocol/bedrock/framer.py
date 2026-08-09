# Ported from bedrock-protocol/src/transforms/framer.js.
# Concatenates packets into one batch buffer (each prefixed with a varint length),
# optionally raw-deflate compressed with a 1-byte algorithm header on newer versions.
import zlib


def _read_varint(buffer, offset):
    result = 0
    shift = 0
    cursor = offset
    while True:
        if cursor >= len(buffer):
            raise ValueError('Unexpected buffer end while reading VarInt')
        byte = buffer[cursor]
        result |= (byte & 0x7F) << shift
        cursor += 1
        if not (byte & 0x80):
            return result & 0xFFFFFFFF, cursor - offset
        shift += 7


def _size_of_varint(value):
    value &= 0xFFFFFFFF
    size = 1
    while value & ~0x7F:
        value >>= 7
        size += 1
    return size


def _write_varint(out, value):
    value &= 0xFFFFFFFF
    while value & ~0x7F:
        out.append((value & 0xFF) | 0x80)
        value >>= 7
    out.append(value & 0xFF)


def _deflate_raw(buffer, level):
    co = zlib.compressobj(level, zlib.DEFLATED, -15)
    return co.compress(bytes(buffer)) + co.flush()


def _inflate_raw(buffer):
    do = zlib.decompressobj(-15)
    out = do.decompress(bytes(buffer), 512000)
    out += do.flush()
    return out


class Framer:
    def __init__(self, client):
        self.packets = []
        self.batchHeader = getattr(client, 'batchHeader', None)
        self.compressor = getattr(client, 'compressionAlgorithm', None) or 'none'
        self.compressionLevel = getattr(client, 'compressionLevel', 7)
        self.compressionThreshold = getattr(client, 'compressionThreshold', 512)
        self.compressionHeader = getattr(client, 'compressionHeader', 0) or 0
        self.writeCompressor = (client.features.get('compressorInHeader')
                                 and getattr(client, 'compressionReady', False))

    def compress(self, buffer):
        if self.compressor == 'deflate':
            return _deflate_raw(buffer, self.compressionLevel)
        if self.compressor == 'snappy':
            raise Exception('Snappy compression not implemented')
        if self.compressor == 'none':
            return buffer
        raise Exception(f'Unknown compression type {self.compressor}')

    @staticmethod
    def decompress(algorithm, buffer):
        if algorithm in (0, 'deflate'):
            return _inflate_raw(buffer)
        if algorithm in (1, 'snappy'):
            raise Exception('Snappy compression not implemented')
        if algorithm in ('none', 255):
            return bytes(buffer)
        raise Exception(f'Unknown compression type {algorithm}')

    @classmethod
    def decode(cls, client, buf):
        # Upstream's static decoder drops the batch header without validating it.
        buffer = buf[1:]
        if client.features.get('compressorInHeader') and getattr(client, 'compressionReady', False):
            decompressed = cls.decompress(buffer[0], buffer[1:])
        else:
            # On old versions, compressor is session-wide; failing to decompress a
            # packet just assumes it's not compressed.
            try:
                decompressed = cls.decompress(client.compressionAlgorithm, buffer)
            except Exception:
                decompressed = buffer
        return cls.getPackets(decompressed)

    def encode(self):
        buf = b''.join(self.packets)
        shouldCompress = len(buf) > self.compressionThreshold
        header = bytearray([self.batchHeader]) if self.batchHeader is not None else bytearray()
        if self.writeCompressor:
            header.append(self.compressionHeader if shouldCompress else 255)
        return bytes(header) + (self.compress(buf) if shouldCompress else buf)

    def addEncodedPacket(self, chunk):
        out = bytearray()
        _write_varint(out, len(chunk))
        out.extend(chunk)
        self.packets.append(bytes(out))

    def addEncodedPackets(self, packets):
        out = bytearray()
        for chunk in packets:
            _write_varint(out, len(chunk))
            out.extend(chunk)
        self.packets.append(bytes(out))

    def getBuffer(self):
        return b''.join(self.packets)

    @staticmethod
    def getPackets(buffer):
        packets = []
        offset = 0
        while offset < len(buffer):
            value, size = _read_varint(buffer, offset)
            offset += size
            packets.append(bytes(buffer[offset:offset + value]))
            offset += value
        return packets
