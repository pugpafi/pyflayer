# Minimal ES384 signing and decoding for Bedrock login-chain tokens.
import base64
import json
import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric import utils as ec_utils


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _b64url_decode(s):
    pad = '=' * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def sign(payload, private_key, x5u, not_before=0, issuer=None, expires_in=None, no_timestamp=False):
    """JWT.sign(payload, privateKey, {algorithm: 'ES384', header: {x5u, typ: undefined}, ...})
    ES384 = ECDSA over P-384 with SHA-384, raw (r||s) 96-byte signature (not DER)."""
    header = {'alg': 'ES384', 'x5u': x5u}
    claims = dict(payload)
    now = int(time.time())
    if not no_timestamp:
        claims.setdefault('iat', now)
    if not_before is not None:
        claims['nbf'] = now + not_before
    if issuer is not None:
        claims['iss'] = issuer
    if expires_in is not None:
        claims['exp'] = now + expires_in

    signing_input = (_b64url(json.dumps(header, separators=(',', ':')).encode())
                      + '.' + _b64url(json.dumps(claims, separators=(',', ':')).encode()))
    der_sig = private_key.sign(signing_input.encode('ascii'), ec.ECDSA(hashes.SHA384()))
    r, s = ec_utils.decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(48, 'big') + s.to_bytes(48, 'big')
    return signing_input + '.' + _b64url(raw_sig)


def decode_unverified(token):
    """Split + base64url-decode a JWT's header/payload without verifying the
    signature -- matches bedrock-protocol's keyExchange.js, which explicitly skips
    verification of the server's server_to_client_handshake token ('No verification
    here, not needed')."""
    parts = token.split('.')
    header = json.loads(_b64url_decode(parts[0]))
    payload = json.loads(_b64url_decode(parts[1])) if len(parts) > 1 and parts[1] else {}
    return header, payload
