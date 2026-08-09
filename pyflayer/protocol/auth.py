# Authentication code based on minecraft-protocol@1.66 and prismarine-auth@2.
# Blocking HTTP requests run in worker threads.
#
# SECURITY NOTE: never log or print tokens. Error messages include HTTP status
# and a short body snippet only (Microsoft/Xbox error bodies do not echo tokens).

import asyncio
import base64
import hashlib
import json
import os
import time
import uuid as uuid_module

import requests

# Constants from prismarine-auth's Minecraft Java MSAL flow. Microsoft may rotate them.

# prismarine-auth's Azure AD app used for the Minecraft Java Edition MSAL
# device-code flow.
MSA_CLIENT_ID = '389b1b32-b5d5-43b2-bddc-84ce938d6737'
MSA_SCOPE = 'XboxLive.signin offline_access'
# "consumers" authority: personal Microsoft accounts only (what Minecraft uses).
MSA_AUTHORITY = 'https://login.microsoftonline.com/consumers'
MSA_DEVICE_CODE_ENDPOINT = MSA_AUTHORITY + '/oauth2/v2.0/devicecode'
MSA_TOKEN_ENDPOINT = MSA_AUTHORITY + '/oauth2/v2.0/token'

XBL_USER_AUTH_ENDPOINT = 'https://user.auth.xboxlive.com/user/authenticate'
XSTS_AUTH_ENDPOINT = 'https://xsts.auth.xboxlive.com/xsts/authorize'
XSTS_RELYING_PARTY = 'rp://api.minecraftservices.com/'

MC_SERVICES = 'https://api.minecraftservices.com'
MC_LOGIN_WITH_XBOX = MC_SERVICES + '/authentication/login_with_xbox'
MC_PROFILE = MC_SERVICES + '/minecraft/profile'
MC_PLAYER_CERTIFICATES = MC_SERVICES + '/player/certificates'

SESSION_SERVER_JOIN = 'https://sessionserver.mojang.com/session/minecraft/join'

DEFAULT_CACHE_DIR = os.path.join('.pyflayer', 'auth-cache')

# Consider a cached token expired this many seconds before its real expiry so
# we never hand the server a token that dies mid-handshake.
EXPIRY_MARGIN = 60

HTTP_TIMEOUT = 30  # seconds, per request

# Known XSTS error codes (same table prismarine-auth reports).
XSTS_ERRORS = {
    2148916233: 'This Microsoft account has no Xbox account. Sign up at https://start.ui.xboxlive.com/CreateAccount',
    2148916235: 'Xbox Live is not available in this country/region.',
    2148916236: 'This account requires adult verification on the Xbox page. (South Korea)',
    2148916237: 'This account requires adult verification on the Xbox page. (South Korea)',
    2148916238: 'This account is a child account and must be added to a Family by an adult before it can log in.',
}


class AuthenticationError(Exception):
    """HTTP-level authentication failure. Carries status code and a body snippet."""

    def __init__(self, message, status=None, body=None):
        self.status = status
        self.body = body
        super().__init__(message)


def _body_snippet(response, limit=300):
    try:
        text = response.text or ''
    except Exception:
        text = ''
    text = ' '.join(text.split())  # collapse whitespace/newlines
    if len(text) > limit:
        text = text[:limit] + '...'
    return text


def _raise_for(response, what):
    raise AuthenticationError(
        f'{what} failed with status {response.status_code}: {_body_snippet(response)}',
        status=response.status_code,
        body=_body_snippet(response),
    )


async def _request(method, url, *, headers=None, json_body=None, data=None):
    """Run a blocking `requests` call on a worker thread."""
    def do():
        return requests.request(
            method, url,
            headers=headers, json=json_body, data=data,
            timeout=HTTP_TIMEOUT,
        )
    try:
        return await asyncio.to_thread(do)
    except requests.RequestException as err:
        # Network-level failure (DNS, TLS, timeout). No response body available.
        raise AuthenticationError(f'request to {url} failed: {err.__class__.__name__}: {err}') from err


# Offline mode

def java_name_uuid(data):
    """Java's UUID.nameUUIDFromBytes: md5 of the raw bytes with the version
    nibble forced to 3 and the RFC 4122 variant bits set. (Not the same as
    uuid.uuid3, which prepends a namespace UUID.)"""
    md5 = bytearray(hashlib.md5(data).digest())
    md5[6] = (md5[6] & 0x0F) | 0x30  # version 3
    md5[8] = (md5[8] & 0x3F) | 0x80  # IETF variant
    return uuid_module.UUID(bytes=bytes(md5))


def offline_uuid(username):
    """The UUID a vanilla offline-mode server assigns to `username`
    (Java convention: nameUUIDFromBytes('OfflinePlayer:' + name))."""
    return java_name_uuid(('OfflinePlayer:' + username).encode('utf-8'))


def offline_session(username):
    """Session for offline-mode servers. accessToken is '' (node leaves the
    session unauthenticated; there is no token to send)."""
    return {
        'accessToken': '',
        'selectedProfile': {
            'name': username,
            'id': str(offline_uuid(username)),  # dashed
        },
        'profileKeys': None,
    }


# Disk token cache (mirrors prismarine-auth's FileCache: one JSON file per
# token kind, keyed by a hash of username + scopes, under profilesFolder).

class FileCache:
    def __init__(self, cache_dir, username, scope):
        self.cache_dir = cache_dir
        digest = hashlib.sha1(f'{username}:{scope}'.encode('utf-8')).hexdigest()
        self.prefix = digest[:16]

    def _path(self, kind):
        return os.path.join(self.cache_dir, f'{self.prefix}_{kind}-cache.json')

    def get(self, kind):
        try:
            with open(self._path(kind), 'r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def set(self, kind, value):
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            tmp = self._path(kind) + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(value, f)
            os.replace(tmp, self._path(kind))
        except OSError:
            pass  # caching is best-effort; auth still works without it


def _fresh(expires_at):
    return expires_at is not None and (expires_at - EXPIRY_MARGIN) > time.time()


# Microsoft device-code flow (prismarine-auth MicrosoftAuthFlow, MSAL path)

class MicrosoftAuthFlow:
    """MSA device code -> Xbox Live user token -> XSTS -> Minecraft services.

    Each stage is cached on disk and only re-run when its token has expired;
    the MSA refresh token lets us skip the interactive device-code prompt on
    subsequent runs.
    """

    def __init__(self, username='', cache_dir=None, on_msa_code=None):
        self.username = username or ''
        self.on_msa_code = on_msa_code
        self.cache = FileCache(cache_dir or DEFAULT_CACHE_DIR, self.username, MSA_SCOPE)

    # stage 1: Microsoft account token

    async def getMsaToken(self):
        cached = self.cache.get('msa')
        if cached and _fresh(cached.get('expires_at')):
            return cached['access_token']
        if cached and cached.get('refresh_token'):
            token = await self._refreshMsaToken(cached['refresh_token'])
            if token is not None:
                return token
        return await self._deviceCodeFlow()

    async def _refreshMsaToken(self, refresh_token):
        response = await _request('POST', MSA_TOKEN_ENDPOINT, data={
            'client_id': MSA_CLIENT_ID,
            'grant_type': 'refresh_token',
            'refresh_token': refresh_token,
            'scope': MSA_SCOPE,
        })
        if response.status_code != 200:
            # Refresh token revoked/expired -> fall back to device code flow.
            return None
        data = response.json()
        self._storeMsa(data)
        return data['access_token']

    async def _deviceCodeFlow(self):
        response = await _request('POST', MSA_DEVICE_CODE_ENDPOINT, data={
            'client_id': MSA_CLIENT_ID,
            'scope': MSA_SCOPE,
        })
        if response.status_code != 200:
            _raise_for(response, 'MSA device code request')
        dc = response.json()

        # Same shape prismarine-auth passes to onMsaCode: user_code,
        # verification_uri, expires_in, interval, message ...
        if self.on_msa_code is not None:
            result = self.on_msa_code(dc)
            if asyncio.iscoroutine(result):
                await result
        else:
            print(f"To sign in, use a web browser to open the page {dc['verification_uri']} "
                  f"and enter the code {dc['user_code']} to authenticate.")

        interval = dc.get('interval', 5)
        deadline = time.time() + dc.get('expires_in', 900)
        while time.time() < deadline:
            await asyncio.sleep(interval)
            response = await _request('POST', MSA_TOKEN_ENDPOINT, data={
                'client_id': MSA_CLIENT_ID,
                'grant_type': 'urn:ietf:params:oauth:grant-type:device_code',
                'device_code': dc['device_code'],
            })
            if response.status_code == 200:
                data = response.json()
                self._storeMsa(data)
                return data['access_token']
            try:
                error = response.json().get('error')
            except ValueError:
                error = None
            if error == 'authorization_pending':
                continue
            if error == 'slow_down':
                interval += 5
                continue
            if error in ('expired_token', 'access_denied', 'bad_verification_code'):
                raise AuthenticationError(f'Microsoft device-code sign-in failed: {error}')
            _raise_for(response, 'MSA token poll')
        raise AuthenticationError('Microsoft device-code sign-in timed out (code expired before it was entered)')

    def _storeMsa(self, data):
        self.cache.set('msa', {
            'access_token': data['access_token'],
            'refresh_token': data.get('refresh_token'),
            'expires_at': time.time() + data.get('expires_in', 3600),
            'scope': data.get('scope', MSA_SCOPE),
        })

    # stage 2: Xbox Live user token + XSTS

    async def getXboxToken(self, relying_party=XSTS_RELYING_PARTY):
        """Returns {'userHash', 'XSTSToken'}."""
        cached = self.cache.get('xbl')
        if cached and cached.get('relyingParty') == relying_party and _fresh(cached.get('expires_at')):
            return {'userHash': cached['userHash'], 'XSTSToken': cached['XSTSToken']}

        msa_token = await self.getMsaToken()

        response = await _request('POST', XBL_USER_AUTH_ENDPOINT, headers={
            'Accept': 'application/json',
        }, json_body={
            'Properties': {
                'AuthMethod': 'RPS',
                'SiteName': 'user.auth.xboxlive.com',
                # MSAL access tokens use the 'd=' prefix (live-flow tokens use 't=').
                'RpsTicket': 'd=' + msa_token,
            },
            'RelyingParty': 'http://auth.xboxlive.com',
            'TokenType': 'JWT',
        })
        if response.status_code != 200:
            _raise_for(response, 'Xbox Live user authentication')
        user = response.json()
        user_token = user['Token']

        response = await _request('POST', XSTS_AUTH_ENDPOINT, headers={
            'Accept': 'application/json',
        }, json_body={
            'Properties': {
                'SandboxId': 'RETAIL',
                'UserTokens': [user_token],
            },
            'RelyingParty': relying_party,
            'TokenType': 'JWT',
        })
        if response.status_code != 200:
            xerr = None
            try:
                xerr = response.json().get('XErr')
            except ValueError:
                pass
            if xerr in XSTS_ERRORS:
                raise AuthenticationError(XSTS_ERRORS[xerr], status=response.status_code)
            _raise_for(response, 'XSTS authorization')
        xsts = response.json()
        user_hash = xsts['DisplayClaims']['xui'][0]['uhs']
        xsts_token = xsts['Token']

        # NotAfter is ISO8601; keep a conservative parse (fall back to 8h).
        expires_at = _parse_iso(xsts.get('NotAfter')) or (time.time() + 8 * 3600)
        self.cache.set('xbl', {
            'relyingParty': relying_party,
            'userHash': user_hash,
            'XSTSToken': xsts_token,
            'expires_at': expires_at,
        })
        return {'userHash': user_hash, 'XSTSToken': xsts_token}

    # stage 3: Minecraft services

    async def getMinecraftJavaToken(self):
        cached = self.cache.get('mca')
        if cached and _fresh(cached.get('expires_at')):
            return cached['access_token']

        xbox = await self.getXboxToken(XSTS_RELYING_PARTY)
        response = await _request('POST', MC_LOGIN_WITH_XBOX, headers={
            'Accept': 'application/json',
        }, json_body={
            'identityToken': f"XBL3.0 x={xbox['userHash']};{xbox['XSTSToken']}",
        })
        if response.status_code != 200:
            _raise_for(response, 'Minecraft services login_with_xbox')
        data = response.json()
        token = data['access_token']
        self.cache.set('mca', {
            'access_token': token,
            'expires_at': time.time() + data.get('expires_in', 86400),
        })
        return token

    async def fetchProfile(self, mc_token):
        response = await _request('GET', MC_PROFILE, headers={
            'Authorization': 'Bearer ' + mc_token,
        })
        if response.status_code != 200:
            if response.status_code == 404:
                raise AuthenticationError(
                    'This Microsoft account owns Xbox/Minecraft services access but has no '
                    'Minecraft Java profile (does it own the game?): ' + _body_snippet(response),
                    status=404, body=_body_snippet(response))
            _raise_for(response, 'Fetching Minecraft profile')
        return response.json()  # {'id': undashed uuid, 'name': ..., 'skins': ..., 'capes': ...}

    async def fetchCertificates(self, mc_token):
        """Player chat-signing keypair (1.19+). Cached until expiresAt.
        Signing itself is not implemented here -- the raw key material is
        stored for the chat plugin / crypto layer to consume."""
        cached = self.cache.get('keys')
        if cached and _fresh(_parse_iso(cached.get('expiresAt'))):
            return _shape_profile_keys(cached)

        response = await _request('POST', MC_PLAYER_CERTIFICATES, headers={
            'Authorization': 'Bearer ' + mc_token,
        })
        if response.status_code != 200:
            _raise_for(response, 'Fetching player certificates')
        data = response.json()
        record = {
            'privateKeyPEM': data.get('keyPair', {}).get('privateKey'),
            'publicKeyPEM': data.get('keyPair', {}).get('publicKey'),
            'publicKeySignature': data.get('publicKeySignature'),
            'publicKeySignatureV2': data.get('publicKeySignatureV2'),
            'expiresAt': data.get('expiresAt'),
            'refreshedAfter': data.get('refreshedAfter'),
        }
        self.cache.set('keys', record)
        return _shape_profile_keys(record)


def _parse_iso(value):
    """ISO8601 -> epoch seconds, or None. Handles trailing 'Z' and
    sub-microsecond fractional digits that datetime.fromisoformat rejects."""
    if not value:
        return None
    import datetime
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    # Trim fractional seconds to 6 digits ('.1234567890+00:00' -> '.123456+00:00')
    if '.' in text:
        head, _, tail = text.partition('.')
        frac = ''
        i = 0
        while i < len(tail) and tail[i].isdigit():
            frac += tail[i]
            i += 1
        text = head + '.' + (frac[:6] or '0') + tail[i:]
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def _shape_profile_keys(record):
    """Shape the cached certificate record like node minecraft-protocol's
    client.profileKeys: parsed key objects plus decoded signatures. Key
    parsing uses `cryptography`; on failure the PEM strings are still
    returned so callers can parse them themselves."""
    public_key = private_key = None
    try:
        from cryptography.hazmat.primitives.serialization import (
            load_pem_private_key,
            load_pem_public_key,
        )
        if record.get('privateKeyPEM'):
            private_key = load_pem_private_key(record['privateKeyPEM'].encode('utf-8'), password=None)
        if record.get('publicKeyPEM'):
            public_key = load_pem_public_key(record['publicKeyPEM'].encode('utf-8'))
    except Exception:
        pass  # leave key objects as None; PEMs below are authoritative

    def b64(value):
        if not value:
            return None
        try:
            return base64.b64decode(value)
        except (ValueError, TypeError):
            return None

    expires_seconds = _parse_iso(record.get('expiresAt'))

    return {
        'public': public_key,
        'private': private_key,
        'publicPEM': record.get('publicKeyPEM'),
        'privatePEM': record.get('privateKeyPEM'),
        # JS: client.profileKeys.signature / .signatureV2 (setProtocol.js, encrypt.js)
        'signature': b64(record.get('publicKeySignature')),
        'signatureV2': b64(record.get('publicKeySignatureV2')),
        # JS: client.profileKeys.expiresOn is a Date; .getTime() gives epoch millis.
        # Store the millis directly so callers don't need a datetime object.
        'expiresOn': None if expires_seconds is None else expires_seconds * 1000,
        'refreshedAfter': record.get('refreshedAfter'),
    }


# Public API

async def authenticate(options):
    """Authenticate per options['auth'] and return a session dict:

        {'accessToken': str,
         'selectedProfile': {'id': dashed-uuid, 'name': username},
         'profileKeys': dict or None}

    Recognized options (same keys node minecraft-protocol / mineflayer use):
      auth: 'microsoft' | 'offline' (default; 'mojang' raises -- Yggdrasil is dead)
      username: account hint for the token cache / offline name
      profilesFolder: token cache directory (default ~/.pyflayer/auth-cache)
      onMsaCode: callback(dict) invoked with the device-code response
                 (sync or async); default prints code + URL to stdout
      fetchProfile / fetchCertificates: bools, default True (microsoft only)
    """
    auth = options.get('auth')
    if auth in (None, 'offline'):
        # Node connects in offline mode when no auth/password is given.
        return offline_session(options.get('username', 'Player'))
    if auth == 'mojang':
        raise AuthenticationError(
            "auth='mojang' (Yggdrasil password login) was shut down by Mojang and is not "
            "supported. Use auth='microsoft' or auth='offline'.")
    if auth != 'microsoft':
        raise AuthenticationError(f'unknown auth mode: {auth!r}')

    flow = MicrosoftAuthFlow(
        username=options.get('username', ''),
        cache_dir=options.get('profilesFolder'),
        on_msa_code=options.get('onMsaCode'),
    )
    token = await flow.getMinecraftJavaToken()

    profile_keys = None
    session = {'accessToken': token, 'selectedProfile': None, 'profileKeys': None}

    if options.get('fetchProfile', True):
        profile = await flow.fetchProfile(token)
        session['selectedProfile'] = {
            'id': str(uuid_module.UUID(hex=profile['id'])),  # dashed
            'name': profile['name'],
        }
    if options.get('fetchCertificates', True):
        try:
            profile_keys = await flow.fetchCertificates(token)
        except AuthenticationError:
            # Certificates are only needed for 1.19+ chat signing; node
            # tolerates failure here rather than aborting login.
            profile_keys = None
    session['profileKeys'] = profile_keys
    return session


async def join_server(session, server_hash):
    """Session-server join for online-mode encryption handshake.
    server_hash is the hex digest computed by the crypto layer."""
    response = await _request('POST', SESSION_SERVER_JOIN, headers={
        'Content-Type': 'application/json',
    }, json_body={
        'accessToken': session['accessToken'],
        'selectedProfile': session['selectedProfile']['id'].replace('-', ''),
        'serverId': server_hash,
    })
    if response.status_code != 204:
        _raise_for(response, 'sessionserver join')
