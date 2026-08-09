# Bedrock authentication based on prismarine-auth@3's MicrosoftAuthFlow.
# Bedrock uses the Nintendo Switch title and a device/title/user Xbox token chain.
#
# PlayFab multiplayer-session discovery is not implemented. Direct host connections
# leave ``multiplayerToken`` empty.
import asyncio
import base64
import json
import struct
import time
import uuid as _uuid_mod

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric import utils as ec_utils

from pyflayer.protocol.auth import (
    DEFAULT_CACHE_DIR,
    AuthenticationError,
    FileCache,
    _parse_iso,
    _raise_for,
    _request,
)

# prismarine-auth's Titles.MinecraftNintendoSwitch -- the default authTitle bedrock-protocol
# uses (src/client/auth.js: `options.authTitle = Titles.MinecraftNintendoSwitch`).
TITLE_NINTENDO_SWITCH = '00000000441cc96b'
DEVICE_TYPE = 'Nintendo'

LIVE_DEVICE_CODE_ENDPOINT = 'https://login.live.com/oauth20_connect.srf'
LIVE_TOKEN_ENDPOINT = 'https://login.live.com/oauth20_token.srf'
LIVE_SCOPE = 'service::user.auth.xboxlive.com::MBI_SSL'

XBOX_USER_AUTH_ENDPOINT = 'https://user.auth.xboxlive.com/user/authenticate'
XBOX_DEVICE_AUTH_ENDPOINT = 'https://device.auth.xboxlive.com/device/authenticate'
XBOX_TITLE_AUTH_ENDPOINT = 'https://title.auth.xboxlive.com/title/authenticate'
XBOX_XSTS_AUTH_ENDPOINT = 'https://xsts.auth.xboxlive.com/xsts/authorize'
XBOX_AUTH_RELYING_PARTY = 'http://auth.xboxlive.com'

BEDROCK_XSTS_RELYING_PARTY = 'https://multiplayer.minecraft.net/'
BEDROCK_AUTH_ENDPOINT = 'https://multiplayer.minecraft.net/authentication'

# Constants.js's xboxLiveErrors table.
XBOX_LIVE_ERRORS = {
    2148916227: 'Your account was banned by Xbox for violating one or more Community '
                 'Standards for Xbox and is unable to be used.',
    2148916229: 'Your account is currently restricted and your guardian has not given you '
                 'permission to play online. Login to https://account.microsoft.com/family/ '
                 'and have your guardian change your permissions.',
    2148916233: 'Your account currently does not have an Xbox profile. Please create one '
                 'at https://signup.live.com/signup',
    2148916234: "Your account has not accepted Xbox's Terms of Service. Please login and accept them.",
    2148916235: 'Your account resides in a region that Xbox has not authorized use from. '
                 'Xbox has blocked your attempt at logging in.',
    2148916236: 'Your account requires proof of age. Please login to '
                 'https://login.live.com/login.srf and provide proof of age.',
    2148916237: 'Your account has reached the its limit for playtime. Your account has '
                 'been blocked from logging in.',
    2148916238: 'The account date of birth is under 18 years and cannot proceed unless the '
                 'account is added to a family by an adult.',
}


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _next_uuid():
    return str(_uuid_mod.uuid3(_uuid_mod.UUID('6ba7b811-9dad-11d1-80b4-00c04fd430c8'),
                                str(int(time.time() * 1000))))


def _windows_timestamp():
    # Xbox Live's signing scheme uses Windows FILETIME-epoch (1601-01-01) 100ns ticks.
    return (int(time.time()) + 11644473600) * 10_000_000


def _url_path(url):
    from urllib.parse import urlsplit
    return urlsplit(url).path


class _XboxSigner:
    """ProofKey / request-signing half of prismarine-auth's XboxTokenManager: an ephemeral
    P-256 key used to sign every Xbox Live request body (proof-of-possession), matching
    XboxTokenManager.js's sign()."""

    def __init__(self):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        numbers = self.private_key.public_key().public_numbers()
        self.jwk = {
            'kty': 'EC', 'crv': 'P-256',
            'x': _b64url(numbers.x.to_bytes(32, 'big')),
            'y': _b64url(numbers.y.to_bytes(32, 'big')),
            'alg': 'ES256', 'use': 'sig',
        }

    def sign(self, url, auth_token, payload_bytes):
        ts = _windows_timestamp()
        buf = bytearray()
        buf += struct.pack('>i', 1)  # policy version
        buf += bytes([0])
        buf += struct.pack('>Q', ts)
        buf += bytes([0])
        buf += b'POST\x00'
        buf += _url_path(url).encode('utf-8') + b'\x00'
        buf += auth_token.encode('utf-8') + b'\x00'
        buf += payload_bytes + b'\x00'

        der_sig = self.private_key.sign(bytes(buf), ec.ECDSA(hashes.SHA256()))
        r, s = ec_utils.decode_dss_signature(der_sig)
        raw_sig = r.to_bytes(32, 'big') + s.to_bytes(32, 'big')

        header = struct.pack('>i', 1) + struct.pack('>Q', ts) + raw_sig
        return base64.b64encode(header).decode('ascii')


def _check_xbox_error(status, body):
    xerr = None
    try:
        xerr = body.get('XErr')
    except AttributeError:
        pass
    if xerr in XBOX_LIVE_ERRORS:
        raise AuthenticationError(XBOX_LIVE_ERRORS[xerr], status=status)
    raise AuthenticationError(
        f'Xbox Live authentication failed to obtain a XSTS token. XErr: {xerr}\n{body}',
        status=status)


class BedrockAuthFlow:
    """Microsoft (login.live.com device code) -> Xbox Live (device/title/user/XSTS) ->
    multiplayer.minecraft.net login chain, for Bedrock Edition."""

    def __init__(self, username='', cache_dir=None, on_msa_code=None,
                 auth_title=TITLE_NINTENDO_SWITCH, device_type=DEVICE_TYPE):
        self.username = username or ''
        self.on_msa_code = on_msa_code
        self.auth_title = auth_title
        self.device_type = device_type
        self.cache = FileCache(cache_dir or DEFAULT_CACHE_DIR, self.username, f'bedrock-live:{auth_title}')
        self.signer = _XboxSigner()

    # stage 1: login.live.com device code

    async def _get_msa_token(self):
        cached = self.cache.get('live')
        if cached:
            # Match LiveTokenManager's mixed millisecond/second expiry calculation.
            # It normally refreshes the access token on the next call.
            until = cached['obtainedOn'] + cached['expires_in']
            if until - time.time() * 1000 > 1000:
                return cached['access_token']
            if cached.get('refresh_token'):
                token = await self._refresh_msa(cached['refresh_token'])
                if token is not None:
                    return token
        return await self._device_code_flow()

    async def _refresh_msa(self, refresh_token):
        response = await _request('POST', LIVE_TOKEN_ENDPOINT, headers={
            'Content-Type': 'application/x-www-form-urlencoded',
        }, data={
            'scope': LIVE_SCOPE, 'client_id': self.auth_title,
            'grant_type': 'refresh_token', 'refresh_token': refresh_token,
        })
        if response.status_code != 200:
            return None
        data = response.json()
        self._store_msa(data)
        return data['access_token']

    async def _device_code_flow(self):
        response = await _request('POST', LIVE_DEVICE_CODE_ENDPOINT, headers={
            'Content-Type': 'application/x-www-form-urlencoded',
        }, data={
            'scope': LIVE_SCOPE, 'client_id': self.auth_title, 'response_type': 'device_code',
        })
        if response.status_code != 200:
            _raise_for(response, 'live.com device code request')
        dc = response.json()
        dc['message'] = (
            f"To sign in, use a web browser to open the page {dc['verification_uri']} "
            f"and use the code {dc['user_code']} or visit "
            f"http://microsoft.com/link?otc={dc['user_code']}")

        if self.on_msa_code is not None:
            result = self.on_msa_code(dc)
            if asyncio.iscoroutine(result):
                await result
        else:
            print(dc['message'])

        interval = dc.get('interval', 5)
        deadline = time.time() + dc.get('expires_in', 900) - 0.1
        while time.time() < deadline:
            await asyncio.sleep(interval)
            response = await _request('POST', LIVE_TOKEN_ENDPOINT, headers={
                'Content-Type': 'application/x-www-form-urlencoded',
            }, data={
                'client_id': self.auth_title, 'device_code': dc['device_code'],
                'grant_type': 'urn:ietf:params:oauth:grant-type:device_code',
            })
            try:
                data = response.json()
            except ValueError:
                data = {}
            if not data.get('error'):
                self._store_msa(data)
                return data['access_token']
            if data['error'] == 'authorization_pending':
                continue
            if data['error'] == 'slow_down':
                interval += 5
                continue
            raise AuthenticationError(
                f"Failed to acquire authorization code from device token ({data['error']}) "
                f"- {data.get('error_description')}")
        raise AuthenticationError('Authentication failed, timed out')

    def _store_msa(self, data):
        self.cache.set('live', {**data, 'obtainedOn': time.time() * 1000})

    # stage 2: Xbox Live device/title/user/XSTS tokens

    async def _get_device_token(self):
        payload = {
            'Properties': {
                'AuthMethod': 'ProofOfPossession',
                'Id': '{' + _next_uuid() + '}',
                'DeviceType': self.device_type,
                'SerialNumber': '{' + _next_uuid() + '}',
                'Version': '0.0.0',
                'ProofKey': self.signer.jwk,
            },
            'RelyingParty': XBOX_AUTH_RELYING_PARTY,
            'TokenType': 'JWT',
        }
        body = json.dumps(payload).encode('utf-8')
        signature = self.signer.sign(XBOX_DEVICE_AUTH_ENDPOINT, '', body)
        response = await _request('POST', XBOX_DEVICE_AUTH_ENDPOINT, headers={
            'Content-Type': 'application/json', 'Signature': signature,
            'x-xbl-contract-version': '1',
        }, json_body=payload)
        if response.status_code not in (200, 201):
            _raise_for(response, 'Xbox device token request')
        return response.json()['Token']

    async def _get_title_token(self, msa_token, device_token):
        payload = {
            'Properties': {
                'AuthMethod': 'RPS', 'DeviceToken': device_token,
                'RpsTicket': 't=' + msa_token, 'SiteName': 'user.auth.xboxlive.com',
                'ProofKey': self.signer.jwk,
            },
            'RelyingParty': XBOX_AUTH_RELYING_PARTY,
            'TokenType': 'JWT',
        }
        body = json.dumps(payload).encode('utf-8')
        signature = self.signer.sign(XBOX_TITLE_AUTH_ENDPOINT, '', body)
        response = await _request('POST', XBOX_TITLE_AUTH_ENDPOINT, headers={
            'Content-Type': 'application/json', 'Signature': signature,
            'x-xbl-contract-version': '1',
        }, json_body=payload)
        if response.status_code not in (200, 201):
            _raise_for(response, 'Xbox title token request')
        return response.json()['Token']

    async def _get_user_token(self, msa_token):
        payload = {
            'RelyingParty': XBOX_AUTH_RELYING_PARTY, 'TokenType': 'JWT',
            'Properties': {
                'AuthMethod': 'RPS', 'SiteName': 'user.auth.xboxlive.com',
                'RpsTicket': 't=' + msa_token,
            },
        }
        body = json.dumps(payload).encode('utf-8')
        signature = self.signer.sign(XBOX_USER_AUTH_ENDPOINT, '', body)
        response = await _request('POST', XBOX_USER_AUTH_ENDPOINT, headers={
            'Content-Type': 'application/json', 'Signature': signature,
            'x-xbl-contract-version': '2',
        }, json_body=payload)
        if response.status_code not in (200, 201):
            _raise_for(response, 'Xbox user token request')
        return response.json()['Token']

    async def _get_xsts_token(self, user_token, device_token, title_token, relying_party):
        payload = {
            'RelyingParty': relying_party, 'TokenType': 'JWT',
            'Properties': {
                'UserTokens': [user_token], 'DeviceToken': device_token,
                'TitleToken': title_token, 'ProofKey': self.signer.jwk, 'SandboxId': 'RETAIL',
            },
        }
        body = json.dumps(payload).encode('utf-8')
        signature = self.signer.sign(XBOX_XSTS_AUTH_ENDPOINT, '', body)
        response = await _request('POST', XBOX_XSTS_AUTH_ENDPOINT, headers={
            'Content-Type': 'application/json', 'Signature': signature,
        }, json_body=payload)
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code not in (200, 201):
            _check_xbox_error(response.status_code, data)
        return {
            'userXUID': (data.get('DisplayClaims', {}).get('xui') or [{}])[0].get('xid'),
            'userHash': data['DisplayClaims']['xui'][0]['uhs'],
            'XSTSToken': data['Token'],
            'expiresOn': data.get('NotAfter'),
        }

    async def _get_xbox_token(self, relying_party):
        cache_key = f'xsts:{relying_party}'
        cached = self.cache.get(cache_key)
        if cached and _parse_iso(cached.get('expiresOn')) and \
                _parse_iso(cached['expiresOn']) - time.time() > 1:
            return cached

        msa_token = await self._get_msa_token()
        device_token = await self._get_device_token()
        title_token = await self._get_title_token(msa_token, device_token)
        user_token = await self._get_user_token(msa_token)
        xsts = await self._get_xsts_token(user_token, device_token, title_token, relying_party)
        self.cache.set(cache_key, xsts)
        return xsts

    # stage 3: multiplayer.minecraft.net login chain

    async def get_bedrock_chain(self, client_public_key_b64):
        """Returns the list of JWT strings for the bedrock 'login' packet's identity
        chain (bedrock-protocol client.js: `[this.clientIdentityChain, ...this.accessToken]`
        -- this is `accessToken`)."""
        xsts = await self._get_xbox_token(BEDROCK_XSTS_RELYING_PARTY)
        response = await _request('POST', BEDROCK_AUTH_ENDPOINT, headers={
            'Content-Type': 'application/json', 'User-Agent': 'MCPE/UWP',
            'Authorization': f"XBL3.0 x={xsts['userHash']};{xsts['XSTSToken']}",
        }, json_body={'identityPublicKey': client_public_key_b64})
        if response.status_code not in (200, 201):
            hint = ' (ensure this account can sign in to Minecraft)' if response.status_code == 401 else ''
            _raise_for(response, 'Bedrock multiplayer authentication' + hint)
        return response.json()['chain']


async def authenticate(client_public_key_b64, options):
    """Public entry point. Returns
        {'chain': [JWT, ...], 'multiplayerToken': '', 'profile': {'name', 'uuid', 'xuid'}}
    `profile` is parsed out of chain[1] (the Xbox-issued identity JWT), matching
    bedrock-protocol's own client/auth.js `authenticate()`."""
    flow = BedrockAuthFlow(
        username=options.get('username', ''),
        cache_dir=options.get('profilesFolder'),
        on_msa_code=options.get('onMsaCode'),
    )
    chain = await flow.get_bedrock_chain(client_public_key_b64)

    jwt = chain[1]
    payload_b64 = jwt.split('.')[1]
    payload_b64 += '=' * (-len(payload_b64) % 4)
    xbox_profile = json.loads(base64.urlsafe_b64decode(payload_b64))
    extra = xbox_profile.get('extraData', {})
    profile = {
        'name': extra.get('displayName') or options.get('username') or 'Player',
        'uuid': extra.get('identity') or 'adfcf5ca-206c-404a-aec4-f59fff264c9b',
        'xuid': extra.get('XUID') or 0,
    }
    return {'chain': chain, 'multiplayerToken': '', 'profile': profile}
