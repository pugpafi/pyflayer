# Ported from bedrock-protocol/src/transforms/encryption.js.
#
# One cipher object stays open for the life of the connection. Each batch is
# deflated, gets an 8-byte truncated SHA-256 of (send_counter || plaintext ||
# secret_key) appended, and goes through the cipher. From 1.16.220 that cipher is
# AES-256-GCM used only as a keystream: the checksum above is what actually
# authenticates the packet, so the GCM tag is never read. Hence update() forever
# and no finalize(), which is what Node's cipher.write() does on a long-lived
# stream.
import struct
import zlib

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


def _compute_checksum(packet_plaintext, send_counter, secret_key_bytes):
    digest = hashes.Hash(hashes.SHA256())
    digest.update(struct.pack('<q', send_counter))
    digest.update(packet_plaintext)
    digest.update(secret_key_bytes)
    return digest.finalize()[:8]


def _make_cipher(secret, iv, use_gcm):
    if use_gcm:
        return Cipher(algorithms.AES(secret), modes.GCM(iv[:12]))
    return Cipher(algorithms.AES(secret), modes.CFB8(iv))


def createEncryptor(client, iv):
    useGcm = not client.versionLessThan('1.16.220')
    cipher = _make_cipher(client.secretKeyBytes, iv, useGcm)
    client._encryptor = cipher.encryptor()
    client.sendCounter = getattr(client, 'sendCounter', 0)

    def process(chunk):
        compressed = zlib.compressobj(client.compressionLevel, zlib.DEFLATED, -15)
        compressed = compressed.compress(bytes(chunk)) + compressed.flush()
        buffer = (bytes([0]) + compressed) if client.features.get('compressorInHeader') else compressed
        packet = buffer + _compute_checksum(buffer, client.sendCounter, client.secretKeyBytes)
        client.sendCounter += 1
        encrypted = client._encryptor.update(packet)
        client.onEncryptedPacket(encrypted)

    return process


def createDecryptor(client, iv):
    useGcm = not client.versionLessThan('1.16.220')
    cipher = _make_cipher(client.secretKeyBytes, iv, useGcm)
    client._decryptor = cipher.decryptor()
    client.receiveCounter = getattr(client, 'receiveCounter', 0)

    def verify(chunk):
        plain = client._decryptor.update(bytes(chunk))
        packet = plain[:-8]
        checksum = plain[-8:]
        computed = _compute_checksum(packet, client.receiveCounter, client.secretKeyBytes)
        client.receiveCounter += 1

        if checksum != computed:
            client.emit('error', Exception(
                f'Checksum mismatch {checksum.hex()} != {computed.hex()}'))
            client.disconnect('disconnectionScreen.badPacket')
            return

        if client.features.get('compressorInHeader'):
            if packet[0] == 0:
                do = zlib.decompressobj(-15)
                buffer = do.decompress(packet[1:], 512000) + do.flush()
            elif packet[0] == 255:
                buffer = packet[1:]
            else:
                client.emit('error', Exception(f'Unsupported compressor: {packet[0]}'))
                return
        else:
            do = zlib.decompressobj(-15)
            buffer = do.decompress(packet, 512000) + do.flush()

        client.onDecryptedPacket(buffer)

    def feed(blob):
        verify(blob)

    return feed
