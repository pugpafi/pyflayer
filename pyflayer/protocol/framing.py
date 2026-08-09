# Packet framing and compression based on minecraft-protocol.
# Legacy server ping detection and ``hideErrors`` are not part of the client path.

import zlib

__all__ = [
    'write_varint', 'read_varint',
    'Framer', 'Splitter', 'Compressor', 'Decompressor',
    'encode_packet', 'PacketStream', 'PartialFrameError', 'DecompressionError',
]


class PartialFrameError(Exception):
    """Raised when a buffer that must contain a complete varint/frame does not."""


class DecompressionError(Exception):
    """Raised when a compressed frame fails to inflate or has a bad size header."""


def write_varint(value):
    """Serialize a non-negative int as a Minecraft varint (protodef varint)."""
    if value < 0:
        # Minecraft length prefixes are never negative; protodef would encode the
        # 32-bit two's complement, but a negative length is always a bug here.
        raise ValueError(f'cannot write negative varint length: {value}')
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def read_varint(buffer, offset=0):
    """Try to read a varint from buffer at offset.

    Returns (value, size_in_bytes) or None if the buffer ends mid-varint
    (mirrors protodef's PartialReadError -> node splitter just waits for more data).
    Raises ValueError on a varint longer than 5 bytes (corrupt stream).
    """
    result = 0
    shift = 0
    pos = offset
    while True:
        if pos >= len(buffer):
            return None  # partial varint: need more data
        byte = buffer[pos]
        result |= (byte & 0x7F) << shift
        pos += 1
        if not (byte & 0x80):
            return result, pos - offset
        shift += 7
        if shift >= 35:
            raise ValueError('varint is too big (corrupt frame length)')


class Framer:
    """framing.js createFramer(): prefix each packet with its varint length."""

    def frame(self, packet):
        packet = bytes(packet)
        return write_varint(len(packet)) + packet


class Splitter:
    """framing.js createSplitter(): stateful splitter of a varint-length-framed stream.

    feed(data) accumulates raw TCP data and returns a list of the complete frames
    (payloads without the length prefix) now available. Partial varints and partial
    frame bodies are kept buffered across calls, like the node Transform's this.buffer.
    """

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer.extend(data)
        frames = []
        offset = 0
        while True:
            header = read_varint(self.buffer, offset)
            if header is None:
                break  # partial varint header
            value, size = header
            if len(self.buffer) - offset - size < value:
                break  # partial frame body
            start = offset + size
            frames.append(bytes(self.buffer[start:start + value]))
            offset = start + value
        if offset:
            del self.buffer[:offset]
        return frames


class Compressor:
    """compression.js createCompressor(): varint uncompressedLength + payload.

    If the packet is at least `compressionThreshold` bytes it is deflated and
    prefixed with its uncompressed length; otherwise it is sent raw with a 0 prefix.
    compressionThreshold < 0 (mineflayer uses -1) means compression is enabled at the
    protocol level but nothing meets the threshold -- node still emits the 0 prefix,
    so we mirror that: use this class only once set_compression happened.
    """

    def __init__(self, compressionThreshold=-1):
        self.compressionThreshold = compressionThreshold

    def compress(self, packet):
        packet = bytes(packet)
        if self.compressionThreshold >= 0 and len(packet) >= self.compressionThreshold:
            return write_varint(len(packet)) + zlib.compress(packet)
        return write_varint(0) + packet


class Decompressor:
    """compression.js createDecompressor(): inverse of Compressor."""

    def decompress(self, frame):
        frame = bytes(frame)
        header = read_varint(frame, 0)
        if header is None:
            raise PartialFrameError('compressed frame is missing its length header')
        value, size = header
        body = frame[size:]
        if value == 0:
            return body
        try:
            decompressed = zlib.decompress(body)
        except zlib.error as err:
            raise DecompressionError(f'bad compressed packet: {err}') from err
        # node (with validation) checks the advertised size; a mismatch means a
        # corrupt or malicious stream.
        if len(decompressed) != value:
            raise DecompressionError(
                f'uncompressed length of {len(decompressed)} does not match the '
                f'expected {value}')
        return decompressed


def encode_packet(raw, compression_threshold=None):
    """Encode one raw (already serialized) packet to wire bytes, without encryption.

    compression_threshold None or < 0 -> plain framing:  varint(len) + raw
    otherwise (compression enabled)   -> varint(len) + [varint uncompLen + payload]
    """
    raw = bytes(raw)
    if compression_threshold is None or compression_threshold < 0:
        return Framer().frame(raw)
    inner = Compressor(compression_threshold).compress(raw)
    return write_varint(len(inner)) + inner


class PacketStream:
    """Composition of the node client's transform pipeline for one connection.

    Send path (client.write): raw packet -> [compressor] -> framer -> [cipher] -> socket
    Receive path:             socket -> [decipher] -> splitter -> [decompressor] -> raw

    Attributes (mirroring node Client):
      compressionThreshold: -1 = compression off (pre set_compression); >= 0 = on.
      encryption / decryption: objects with .update(bytes) -> bytes (see
        pyflayer.protocol.crypto.createCipher/createDecipher), or None.
    """

    def __init__(self, compressionThreshold=-1):
        self.compressionThreshold = compressionThreshold
        self.encryption = None
        self.decryption = None
        self._splitter = Splitter()
        self._framer = Framer()
        self._decompressor = Decompressor()

    def pack(self, raw):
        """Raw serialized packet -> encrypted, framed wire bytes ready for the socket."""
        raw = bytes(raw)
        if self.compressionThreshold is not None and self.compressionThreshold >= 0:
            payload = Compressor(self.compressionThreshold).compress(raw)
        else:
            payload = raw
        wire = self._framer.frame(payload)
        if self.encryption is not None:
            wire = self.encryption.update(wire)
        return wire

    def feed(self, data):
        """Feed raw socket bytes; yields each complete decompressed packet payload.

        Compression state changes mid-stream (set_compression) apply to frames fed
        *after* the threshold attribute is changed, matching how node inserts the
        decompressor into the pipeline between packets.
        """
        if self.decryption is not None:
            data = self.decryption.update(data)
        for frame in self._splitter.feed(data):
            if self.compressionThreshold is not None and self.compressionThreshold >= 0:
                yield self._decompressor.decompress(frame)
            else:
                yield frame
