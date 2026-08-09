# Ported from bedrock-protocol/src/handshake/login.js. Both branches are implemented:
# offline (self-signed identity, works against any online-mode=false server) and online
# (Xbox Live -- see pyflayer/protocol/bedrock/auth.py for the sign-in flow that produces
# `client.accessToken`).
import time

from pyflayer.protocol.bedrock import jwt_util
from pyflayer.protocol.bedrock.constants import PUBLIC_KEY
from pyflayer.util import uuid_util

_PLAYFAB_NAMESPACE = '6ba7b811-9dad-11d1-80b4-00c04fd430c8'


def _nextUUID():
    return uuid_util.v3(_PLAYFAB_NAMESPACE, str(int(time.time() * 1000)))


def Login(client, options):
    # bedrock-protocol gates on `protocolVersion >= 944` (offline logins on 944+ use a
    # short-lived "multiplayer token" JWT instead of embedding identity directly in the
    # chain); every version pyflayer's registry can vendor is well past that.
    useOidcOfflineLogin = (options.get('protocolVersion') or 0) >= 944

    def createClientChain(mojangKey, offline):
        privateKey = client.ecdhPrivateKey
        if offline:
            if useOidcOfflineLogin:
                token = ''
                client.multiplayerToken = jwt_util.sign({
                    'cpk': client.clientX509,
                    'xid': str(client.profile.get('xuid') or '0'),
                    'xname': client.username,
                    'identity': client.profile['uuid'],
                }, privateKey, client.clientX509, not_before=0, issuer='self', expires_in=3600)
            else:
                payload = {
                    'extraData': {
                        'displayName': client.username,
                        'identity': client.profile['uuid'],
                        'titleId': '89692877',
                        'XUID': '0',
                    },
                    'certificateAuthority': True,
                    'identityPublicKey': client.clientX509,
                }
                token = jwt_util.sign(payload, privateKey, client.clientX509,
                                       not_before=0, issuer='self', expires_in=3600)
        else:
            # JS: JWT.sign({...}, privateKey, { algorithm, header }) -- no notBefore/
            # issuer/expiresIn options passed, so only the default `iat` claim is added.
            payload = {
                'identityPublicKey': mojangKey or PUBLIC_KEY,
                'certificateAuthority': True,
            }
            token = jwt_util.sign(payload, privateKey, client.clientX509, not_before=None)

        client.clientIdentityChain = token
        createClientUserChain(privateKey)

    def createClientUserChain(privateKey):
        skinData = client.registry.defaultSkin or {}
        payload = dict(skinData)
        payload.update({
            'ClientRandomId': int(time.time() * 1000),
            'CurrentInputMode': 1,
            'DefaultInputMode': 1,
            'DeviceId': _nextUUID(),
            'DeviceModel': 'PrismarineJS',
            'DeviceOS': (client.session or {}).get('deviceOS', 7),
            'GameVersion': options.get('version') or '1.16.201',
            'GuiScale': -1,
            'LanguageCode': 'en_GB',
            'GraphicsMode': 1,

            'PlatformOfflineId': '',
            'PlatformOnlineId': '',
            'PlayFabId': _nextUUID().replace('-', '')[:16].lower(),

            'SelfSignedId': _nextUUID(),
            'ServerAddress': f"{options['host']}:{options['port']}",

            'ThirdPartyName': client.profile.get('name'),
            'ThirdPartyNameOnly': None if client.versionGreaterThanOrEqualTo('1.21.90') else False,
            'UIProfile': 0,

            'IsEditorMode': False,
            'TrustedSkin': False if client.versionGreaterThanOrEqualTo('1.19.20') else None,
            'OverrideSkin': False if client.versionGreaterThanOrEqualTo('1.19.62') else None,
            'CompatibleWithClientSideChunkGen':
                False if client.versionGreaterThanOrEqualTo('1.19.80') else None,

            'MaxViewDistance': 0 if client.versionGreaterThanOrEqualTo('1.21.42') else None,
            'MemoryTier': 0 if client.versionGreaterThanOrEqualTo('1.21.42') else None,
            'PlatformType': 0 if client.versionGreaterThanOrEqualTo('1.21.42') else None,
        })
        payload = {k: v for k, v in payload.items() if v is not None}
        customPayload = options.get('skinData') or {}
        payload.update(customPayload)
        payload['ServerAddress'] = f"{options['host']}:{options['port']}"

        client.clientUserChain = jwt_util.sign(
            payload, privateKey, client.clientX509, not_before=0, no_timestamp=True)

    client.createClientChain = createClientChain
    client.createClientUserChain = createClientUserChain
