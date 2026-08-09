# Encryption support based on minecraft-protocol and node-yggdrasil.
#
# Protocol flow (client side), as in node:
#   1. server sends encryption_begin { serverId, publicKey (DER), verifyToken }
#   2. sharedSecret = generateSharedSecret()               (16 random bytes)
#   3. hash = minecraftHexDigest(serverId, sharedSecret, publicKey)  -> session join
#   4. send encryption_response with RSA-PKCS1v15(publicKey, sharedSecret) and
#      RSA-PKCS1v15(publicKey, verifyToken)
#   5. both directions switch to AES-128-CFB8 with key = iv = sharedSecret

import base64
import hashlib
import os

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

__all__ = [
    'createCipher', 'createDecipher', 'generateSharedSecret',
    'mcPubKeyToPem', 'loadServerPublicKey', 'encryptRsaPkcs1v15',
    'createEncryptionResponse', 'minecraftHexDigest', 'mcHexDigest',
]


def createCipher(sharedSecret):
    """node: crypto.createCipheriv('aes-128-cfb8', sharedSecret, sharedSecret).

    Returns an object with .update(bytes) -> bytes for the send direction.
    """
    return Cipher(algorithms.AES(sharedSecret), modes.CFB8(sharedSecret)).encryptor()


def createDecipher(sharedSecret):
    """node: crypto.createDecipheriv('aes-128-cfb8', sharedSecret, sharedSecret).

    Returns an object with .update(bytes) -> bytes for the receive direction.
    """
    return Cipher(algorithms.AES(sharedSecret), modes.CFB8(sharedSecret)).decryptor()


def generateSharedSecret():
    """node: crypto.randomBytes(16)."""
    return os.urandom(16)


def mcPubKeyToPem(der_bytes):
    """node-yggdrasil utils.mcPubKeyToPem: wrap the raw DER (X.509 SubjectPublicKeyInfo)
    from the encryption_begin packet in a PEM envelope."""
    pem = '-----BEGIN PUBLIC KEY-----\n'
    b64 = base64.b64encode(bytes(der_bytes)).decode('ascii')
    for i in range(0, len(b64), 64):
        pem += b64[i:i + 64] + '\n'
    pem += '-----END PUBLIC KEY-----\n'
    return pem


def loadServerPublicKey(der_bytes):
    """Load the server's RSA public key (DER from encryption_begin) as a key object."""
    return serialization.load_der_public_key(bytes(der_bytes))


def encryptRsaPkcs1v15(pub_key_der, data):
    """node: crypto.publicEncrypt({ key: mcPubKeyToPem(publicKey),
    padding: RSA_PKCS1_PADDING }, data)."""
    key = loadServerPublicKey(pub_key_der)
    return key.encrypt(bytes(data), padding.PKCS1v15())


def createEncryptionResponse(pub_key_der, sharedSecret, verifyToken):
    """Convenience for the encryption_response packet: returns
    (encryptedSharedSecret, encryptedVerifyToken)."""
    return (
        encryptRsaPkcs1v15(pub_key_der, sharedSecret),
        encryptRsaPkcs1v15(pub_key_der, verifyToken),
    )


def minecraftHexDigest(*parts):
    """node-yggdrasil utils.mcHexDigest: Minecraft's non-standard SHA-1 server hash.

    sha1(serverId + sharedSecret + publicKey), with the 160-bit digest interpreted as
    a signed (two's complement) big-endian integer and formatted as lowercase hex,
    negative values rendered with a leading minus sign and no leading zeros.
    str parts are UTF-8 encoded; bytes parts are hashed as-is.
    """
    sha1 = hashlib.sha1()
    for part in parts:
        sha1.update(part.encode('utf-8') if isinstance(part, str) else bytes(part))
    num = int.from_bytes(sha1.digest(), 'big', signed=True)
    if num < 0:
        return '-' + format(-num, 'x')
    return format(num, 'x')


# JS name alias (node-yggdrasil calls it mcHexDigest)
mcHexDigest = minecraftHexDigest
