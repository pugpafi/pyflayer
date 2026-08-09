# Ported from bedrock-protocol/src/handshake/keyExchange.js -- client (serverbound)
# encryption bring-up only. startClientboundEncryption (the server-role half of the
# original file, which signs and sends server_to_client_handshake) is not ported:
# pyflayer.protocol.bedrock only implements a client.
import base64
import hashlib

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from pyflayer.protocol.bedrock import jwt_util

SALT = '🧂'
_DER_PUBLIC_FORMAT = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def KeyExchange(client, options):
    client.ecdhPrivateKey = ec.generate_private_key(ec.SECP384R1())
    client.publicKeyDER = client.ecdhPrivateKey.public_key().public_bytes(*_DER_PUBLIC_FORMAT)
    client.clientX509 = base64.b64encode(client.publicKeyDER).decode('ascii')

    def startServerboundEncryption(token_packet):
        jwt = (token_packet or {}).get('token')
        if not jwt:
            raise Exception('Server did not return a valid JWT, cannot start encryption')

        # No verification here, not needed (matches upstream).
        header, body = jwt_util.decode_unverified(jwt)

        server_pub_der = base64.b64decode(header['x5u'])
        server_pub_key = serialization.load_der_public_key(server_pub_der)
        shared_secret = client.ecdhPrivateKey.exchange(ec.ECDH(), server_pub_key)

        salt = base64.b64decode(body['salt'])
        secret_hash = hashlib.sha256()
        secret_hash.update(salt)
        secret_hash.update(shared_secret)
        client.secretKeyBytes = secret_hash.digest()

        iv = client.secretKeyBytes[:16]
        client.startEncryption(iv)

        client.write('client_to_server_handshake', {})
        client.emit('join')
        from pyflayer.protocol.bedrock.client import ClientStatus
        client.status = ClientStatus.Initializing

    client.on('client.server_handshake', startServerboundEncryption)
