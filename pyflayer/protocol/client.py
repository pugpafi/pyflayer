# Client-side port of node-minecraft-protocol.
# Packet decoding uses the ProtoDef interpreter and an asyncio read loop.
import asyncio
import json
import socket as _socket

from pyflayer import registry as _registry
from pyflayer.events import EventEmitter, clearTimeout, setTimeout
from pyflayer.prismarine import nbt as _nbt
from pyflayer.protocol import crypto as _crypto
from pyflayer.protocol import states
from pyflayer.protocol.datatypes import minecraft as _minecraft_types
from pyflayer.protocol.framing import PacketStream
from pyflayer.protocol.protodef import ProtoDef
from pyflayer.protocol.serializer import createDeserializer, createSerializer
from pyflayer.util import uuid_util

defaultVersion = '1.19.2'  # newest version with data in the installed minecraft-data
supportedVersions = ['1.7', '1.8.8', '1.9.4', '1.10.2', '1.11.2', '1.12.2', '1.13.2',
                     '1.14.4', '1.15.2', '1.16.5', '1.17.1', '1.18.2', '1.19', '1.19.2']

_CLOSE_TIMEOUT = 30 * 1000


class Client(EventEmitter):
    def __init__(self, isServer, version, customPackets=None, hideErrors=False):
        super().__init__()
        self.customPackets = customPackets
        self.version = version
        self.isServer = bool(isServer)
        self.packetsToParse = {}
        self.ended = True
        self.latency = 0
        self.hideErrors = hideErrors
        self.closeTimer = None
        self.serializer = None
        self.deserializer = None
        self.socket = None
        self._writer = None
        self._reader = None
        self._read_task = None
        self._endReason = None
        self._pipe = PacketStream(compressionThreshold=-1)
        self._compressionThreshold = -2  # -2 == compression off (compressor is None)
        mcData = _registry.load_registry(version)
        self._supportFeature = mcData.supportFeature
        self._hasBundlePacket = mcData.supportFeature('hasBundlePacket')
        self._mcBundle = []
        self.protocolState = None
        self.state = states.HANDSHAKING

    # state property
    @property
    def state(self):
        return self.protocolState

    @state.setter
    def state(self, newProperty):
        oldProperty = self.protocolState
        self.protocolState = newProperty
        self.setSerializer(self.protocolState)
        self.emit('state', newProperty, oldProperty)

    def setSerializer(self, state):
        self.serializer = createSerializer(
            state=state, isServer=self.isServer, version=self.version, customPackets=self.customPackets)
        self.deserializer = createDeserializer(
            state=state, isServer=self.isServer, version=self.version,
            customPackets=self.customPackets, noErrorLogging=self.hideErrors)

    # compression
    @property
    def compressionThreshold(self):
        return -2 if self._compressionThreshold == -2 else self._pipe.compressionThreshold

    @compressionThreshold.setter
    def compressionThreshold(self, threshold):
        self.setCompressionThreshold(threshold)

    def setCompressionThreshold(self, threshold):
        self._compressionThreshold = threshold
        self._pipe.compressionThreshold = threshold

    # encryption
    @property
    def cipher(self):
        # JS: client.cipher is the node crypto Cipheriv set by setEncryption(); truthy
        # once encryption is established. Exposed for client/chat.js's login handler.
        return self._pipe.encryption

    def setEncryption(self, sharedSecret):
        if self._pipe.encryption is not None:
            self.emit('error', Exception('Set encryption twice!'))
        self._pipe.encryption = _crypto.createCipher(sharedSecret)
        self._pipe.decryption = _crypto.createDecipher(sharedSecret)

    # socket / transport
    def setSocket(self, sock):
        """Attach an already-connected socket-like object (must be a real socket or
        expose .recv/.sendall/.close). For asyncio use connect()/connect_async()."""
        self.ended = False
        self.socket = sock
        asyncio.ensure_future(self._attach_socket(sock))

    async def _attach_socket(self, sock):
        try:
            self._reader, self._writer = await asyncio.open_connection(sock=sock)
        except Exception as err:
            self.emit('error', err)
            self._end_socket()
            return
        self.emit('connect')
        self._read_task = asyncio.ensure_future(self._read_loop())

    async def _read_loop(self):
        try:
            while True:
                data = await self._reader.read(65536)
                if not data:
                    break
                for raw in self._pipe.feed(data):
                    self._on_raw_packet(raw)
        except Exception as err:
            if not self.ended:
                self.emit('error', err)
        finally:
            self._end_socket()

    def _end_socket(self):
        if self.ended:
            return
        self.ended = True
        if self.closeTimer:
            clearTimeout(self.closeTimer)
        self.emit('end', self._endReason or 'socketClosed')

    # packet dispatch
    def _on_raw_packet(self, raw):
        try:
            parsed = self.deserializer.parsePacketBuffer(raw)
        except Exception as e:
            if not self.hideErrors:
                self.emit('error', e)
            return
        parsed['metadata']['name'] = parsed['data']['name']
        parsed['data'] = parsed['data']['params']
        parsed['metadata']['state'] = self.protocolState

        if self._hasBundlePacket and parsed['metadata']['name'] == 'bundle_delimiter':
            if self._mcBundle:
                for p in self._mcBundle:
                    self._emit_packet(p)
                self._emit_packet(parsed)
                self._mcBundle = []
            else:
                self._mcBundle.append(parsed)
        elif self._mcBundle:
            self._mcBundle.append(parsed)
            if len(self._mcBundle) > 32:
                for p in self._mcBundle:
                    self._emit_packet(p)
                self._mcBundle = []
                self._hasBundlePacket = False
        else:
            self._emit_packet(parsed)

    def _emit_packet(self, parsed):
        name = parsed['metadata']['name']
        self.emit('packet', parsed['data'], parsed['metadata'], parsed['buffer'], parsed['fullBuffer'])
        self.emit(name, parsed['data'], parsed['metadata'])
        self.emit('raw.' + name, parsed['buffer'], parsed['metadata'])
        self.emit('raw', parsed['buffer'], parsed['metadata'])

    # writing
    def write(self, name, params):
        if not self.serializer:
            return
        try:
            buf = self.serializer.createPacketBuffer({'name': name, 'params': params})
        except Exception as e:
            e.args = (f'Serialization error for {self.protocolState}.{name} : {e}',)
            self.emit('error', e)
            return
        self.writeRaw(buf)

    def writeBundle(self, packets):
        if self._hasBundlePacket:
            self.write('bundle_delimiter', {})
        for name, params in packets:
            self.write(name, params)
        if self._hasBundlePacket:
            self.write('bundle_delimiter', {})

    def writeRaw(self, buffer):
        wire = self._pipe.pack(buffer)
        if self._writer is not None:
            self._writer.write(wire)

    # lifecycle
    def end(self, reason=None):
        self._endReason = reason
        if self._writer is not None:
            try:
                self._writer.close()
            except Exception:
                pass
        self._end_socket()

    # connect (tcp_dns)
    def connect(self, port, host):
        options = {'port': port, 'host': host}
        if not getattr(self, 'options', None):
            self.options = options
        _tcp_dns(self, options)
        options['connect'](self)

    async def connect_async(self, host, port):
        """asyncio-native connect: open the connection and start the read loop."""
        self.ended = False
        self._reader, self._writer = await asyncio.open_connection(host, port)
        self.socket = self._writer.get_extra_info('socket')
        self.emit('connect')
        self._read_task = asyncio.ensure_future(self._read_loop())


# client/tcp_dns.js
def _tcp_dns(client, options):
    options['port'] = options.get('port') or 25565
    options['host'] = options.get('host') or 'localhost'

    if not options.get('connect'):
        def connect(client):
            if options.get('stream'):
                # setSocket() emits 'connect' itself once the reader/writer are
                # attached. JS emits it here because node's setSocket doesn't,
                # but doing both would run onConnect twice and drop the first
                # login_start (writeRaw no-ops while _writer is still None).
                client.setSocket(options['stream'])
                return
            host = options['host']
            port = options['port']
            # SRV resolution for a bare domain on the default port
            if port == 25565 and _is_ip(host) == 0 and host != 'localhost':
                try:
                    import dns.resolver  # optional dependency
                    answers = dns.resolver.resolve('_minecraft._tcp.' + host, 'SRV')
                    if answers:
                        rec = sorted(answers, key=lambda a: (a.priority, -a.weight))[0]
                        host = str(rec.target).rstrip('.')
                        port = rec.port
                except Exception:
                    pass  # fall back to direct connect
            asyncio.ensure_future(client.connect_async(host, port))
        options['connect'] = connect


def _is_ip(host):
    for fam in (_socket.AF_INET, _socket.AF_INET6):
        try:
            _socket.inet_pton(fam, host)
            return 4 if fam == _socket.AF_INET else 6
        except OSError:
            continue
    return 0


# client/setProtocol.js
def _setProtocol(client, options):
    def onConnect():
        def next_():
            mcData = _registry.load_registry(client.version)
            taggedHost = options['host']
            if getattr(client, 'tagHost', None):
                taggedHost += client.tagHost
            if options.get('fakeHost'):
                taggedHost = options['fakeHost']
            client.write('set_protocol', {
                'protocolVersion': options['protocolVersion'],
                'serverHost': taggedHost,
                'serverPort': options['port'],
                'nextState': 2,
            })
            client.state = states.LOGIN
            signature = None
            profileKeys = getattr(client, 'profileKeys', None)
            if profileKeys and not mcData.supportFeature('useChatSessions'):
                from cryptography.hazmat.primitives import serialization as _ser
                signature = {
                    'timestamp': int(profileKeys['expiresOn']),  # already epoch millis
                    'publicKey': profileKeys['public'].public_bytes(
                        encoding=_ser.Encoding.DER, format=_ser.PublicFormat.SubjectPublicKeyInfo),
                    'signature': profileKeys['signatureV2'] if mcData.supportFeature('profileKeySignatureV2')
                    else profileKeys['signature'],
                }
            session = getattr(client, 'session', None)
            playerUUID = None
            if session and session.get('selectedProfile'):
                playerUUID = session['selectedProfile'].get('id')
            if playerUUID is None:
                playerUUID = getattr(client, 'uuid', None)
            client.write('login_start', {
                'username': client.username,
                'signature': signature,
                'playerUUID': playerUUID,
            })
        if getattr(client, 'wait_connect', False):
            client.on('connect_allowed', next_)
        else:
            next_()
    client.on('connect', onConnect)


# client/keepalive.js
def _keepalive(client, options):
    keepAlive = True if options.get('keepAlive') is None else options.get('keepAlive')
    if not keepAlive:
        return
    checkTimeoutInterval = options.get('checkTimeoutInterval') or 30 * 1000
    state = {'timeout': None}

    def onEnd(*_):
        if state['timeout']:
            clearTimeout(state['timeout'])
    client.on('end', onEnd)

    def onKeepAlive(packet, *_):
        if state['timeout']:
            clearTimeout(state['timeout'])

        def timedOut():
            client.emit('error', Exception(f'client timed out after {checkTimeoutInterval} milliseconds'))
            client.end('keepAliveError')
        state['timeout'] = setTimeout(timedOut, checkTimeoutInterval)
        client.write('keep_alive', {'keepAliveId': packet['keepAliveId']})
    client.on('keep_alive', onKeepAlive)


# client/compress.js
def _compress(client, options):
    def onCompressionRequest(packet, *_):
        client.compressionThreshold = packet['threshold']
    client.once('compress', onCompressionRequest)
    client.on('set_compression', onCompressionRequest)


# client/versionChecking.js
def _versionChecking(client, options):
    def onDisconnect(message, *_):
        if not message.get('reason'):
            return
        if client.state in (states.PLAY, states.CONFIGURATION):
            return
        try:
            parsed = json.loads(message['reason'])
        except Exception:
            return
        text = parsed.get('text') if isinstance(parsed, dict) else parsed
        versionRequired = None
        if isinstance(text, dict) and text.get('translate') and (
                text['translate'].startswith('multiplayer.disconnect.outdated_')
                or text['translate'].startswith('multiplayer.disconnect.incompatible')):
            versionRequired = text['with'][0]
        else:
            if isinstance(text, dict) and text.get('extra'):
                text = text['extra'][0].get('text')
            import re
            m = re.search(r"(?:Outdated client! Please use|Outdated server! I'm still on) (.+)", text or '')
            versionRequired = m.group(1) if m else None
        if not versionRequired:
            return
        client.emit('error', Exception(
            f'This server is version {versionRequired}, you are using version {client.version}, '
            f'please specify the correct version in the options.'))
        client.end('differentVersionError')
    client.on('disconnect', onDisconnect)


# client/encrypt.js
def _encrypt(client, options):
    def onEncryptionKeyRequest(packet, *_):
        sharedSecret = _crypto.generateSharedSecret()

        def sendEncryptionKeyResponse():
            mcData = _registry.load_registry(client.version)
            encryptedSharedSecret, encryptedVerifyToken = _crypto.createEncryptionResponse(
                packet['publicKey'], sharedSecret, packet['verifyToken'])
            if mcData.supportFeature('signatureEncryption'):
                profileKeys = getattr(client, 'profileKeys', None)
                if profileKeys:
                    import struct as _struct
                    import time as _time

                    from cryptography.hazmat.primitives import hashes as _hashes
                    from cryptography.hazmat.primitives.asymmetric import (
                        padding as _padding,
                    )
                    salt = int(_time.time() * 1000)
                    messageSignature = profileKeys['private'].sign(
                        bytes(packet['verifyToken']) + _struct.pack('>q', salt),
                        _padding.PKCS1v15(), _hashes.SHA256())
                    cryptoField = {'salt': salt, 'messageSignature': messageSignature}
                else:
                    cryptoField = {'verifyToken': encryptedVerifyToken}
                client.write('encryption_begin', {
                    'sharedSecret': encryptedSharedSecret,
                    'hasVerifyToken': profileKeys is None,
                    'crypto': cryptoField,
                })
            else:
                client.write('encryption_begin', {
                    'sharedSecret': encryptedSharedSecret,
                    'verifyToken': encryptedVerifyToken,
                })
            client.setEncryption(sharedSecret)

        if options.get('haveCredentials'):
            async def joinAndRespond():
                try:
                    from pyflayer.protocol import crypto as crypto2
                    serverHash = crypto2.minecraftHexDigest(
                        packet['serverId'].encode('ascii') if isinstance(packet['serverId'], str) else packet['serverId'],
                        sharedSecret, packet['publicKey'])
                    from pyflayer.protocol import auth as auth2
                    await auth2.join_server(client.session, serverHash)
                    sendEncryptionKeyResponse()
                except Exception as err:
                    client.emit('error', err)
                    client.end('encryptionLoginError')
            asyncio.ensure_future(joinAndRespond())
        else:
            sendEncryptionKeyResponse()
    client.once('encryption_begin', onEncryptionKeyRequest)


# client/pluginChannels.js
def _readDumbArr(proto, buf, offset, typeArgs, context):
    ret = {'value': [], 'size': 0}
    while offset < len(buf):
        if buf.find(0x00, offset) == -1:
            results = proto.read(buf, offset, 'restBuffer', {})
        else:
            results = proto.read(buf, offset, 'cstring', {})
        ret['size'] += results['size']
        val = results['value']
        if isinstance(val, (bytes, bytearray)):
            val = bytes(val).decode('utf-8', 'replace')
        ret['value'].append(str(val))
        offset += results['size']
    return ret


def _pluginChannels(client, options):
    mcdata = _registry.load_registry(options.get('version') or defaultVersion)
    channels = []
    proto = ProtoDef(False)
    _nbt.addTypesToInterpreter('big', proto)
    # Native types (entityMetadataLoop, restBuffer, ...) must be registered before the
    # protocol.json types that extend them via typeArgs -- addType() resolves an extension
    # against whatever's already in proto.types at the time it runs, so registering
    # mcdata's types first raises KeyError the moment one of them extends a type that
    # doesn't exist yet (matches the order serializer.py's createProtocol already uses).
    proto.addTypes(_minecraft_types)
    if mcdata.protocol and mcdata.protocol.get('types'):
        proto.addTypes(mcdata.protocol['types'])

    def writeDumbArr(proto_, value, buf, offset, typeArgs, context):
        for v in value:
            offset = proto.write(v, buf, offset, 'cstring', {})
        return offset

    def sizeOfDumbArr(proto_, value, typeArgs, context):
        return sum(proto.sizeOf(v, 'cstring', {}) for v in value)

    proto.addType('registerarr', [_readDumbArr, writeDumbArr, sizeOfDumbArr])

    above385 = mcdata.version.version >= 385
    channelNames = (['minecraft:register', 'minecraft:unregister'] if above385
                    else ['REGISTER', 'UNREGISTER'])

    def registerChannel(name, parser=None, custom=False):
        if custom:
            client.writeChannel(channelNames[0], [name])
        if parser:
            proto.addType(name, parser)
        channels.append(name)
        if len(channels) == 1:
            client.on('custom_payload', onCustomPayload)

    def unregisterChannel(channel, custom=False):
        if custom:
            client.writeChannel(channelNames[1], [channel])
        if channel in channels:
            proto.types[channel] = None
            channels.remove(channel)
            if len(channels) == 0:
                client.removeListener('custom_payload', onCustomPayload)

    def writeChannel(channel, params):
        client.write('custom_payload', {
            'channel': channel,
            'data': proto.createPacketBuffer(channel, params),
        })

    def onCustomPayload(packet, *_):
        channel = next((c for c in channels if c == packet['channel']), None)
        if channel:
            if proto.types.get(channel):
                try:
                    packet['data'] = proto.parsePacketBuffer(channel, packet['data'])['data']
                except Exception as error:
                    client.emit('error', error)
                    return
            client.emit(channel, packet['data'])

    def onLoginPluginRequest(packet, *_):
        client.write('login_plugin_response', {'messageId': packet['messageId']})

    client.registerChannel = registerChannel
    client.unregisterChannel = unregisterChannel
    client.writeChannel = writeChannel

    if above385:
        client.on('login_plugin_request', onLoginPluginRequest)

    registerChannel(channelNames[0], ['registerarr', []])
    registerChannel(channelNames[1], ['registerarr', []])


# client/play.js  (login/config/play state flow + chat wiring)
def _play(client, options):
    client.serverFeatures = {}

    def onServerData(packet, *_):
        client.serverFeatures = {
            'chatPreview': packet.get('previewsChat'),
            'enforcesSecureChat': packet.get('enforcesSecureChat'),
        }
    client.on('server_data', onServerData)

    def onLoginPacket(packet, *_):
        if packet.get('enforcesSecureChat'):
            client.serverFeatures['enforcesSecureChat'] = packet['enforcesSecureChat']

        mcData = _registry.load_registry(client.version)
        session = getattr(client, 'session', None)
        selectedProfile = (session or {}).get('selectedProfile') if session else None
        if (mcData.supportFeature('useChatSessions') and getattr(client, 'profileKeys', None)
                and client.cipher and selectedProfile
                and selectedProfile.get('id', '').replace('-', '') == str(client.uuid).replace('-', '')):
            client._session = {'index': 0, 'uuid': uuid_util.v4fast()}

            from cryptography.hazmat.primitives import serialization as _ser
            profileKeys = client.profileKeys
            client.write('chat_session_update', {
                'sessionUUID': client._session['uuid'],
                'expireTime': int(profileKeys['expiresOn']) if profileKeys.get('expiresOn') is not None else None,
                'publicKey': (profileKeys['public'].public_bytes(
                    encoding=_ser.Encoding.DER, format=_ser.PublicFormat.SubjectPublicKeyInfo)
                             if profileKeys.get('public') else None),
                'signature': profileKeys.get('signatureV2'),
            })
    client.once('login', onLoginPacket)

    def onSuccess(packet, *_):
        mcData = _registry.load_registry(client.version)
        client.uuid = packet['uuid']
        client.username = packet['username']

        def onReady():
            if mcData.supportFeature('signedChat'):
                from pyflayer.protocol.chat import inject as _inject_signed_chat
                if options.get('disableChatSigning') and client.serverFeatures.get('enforcesSecureChat'):
                    raise Exception('"disableChatSigning" was enabled in client options, '
                                   'but server is enforcing secure chat')
                _inject_signed_chat(client, options)
            else:
                def onChat(pkt, *_):
                    client.emit('playerChat' if pkt.get('position') == 0 else 'systemChat', {
                        'formattedMessage': pkt.get('message'),
                        'sender': pkt.get('sender'),
                        'positionId': pkt.get('position'),
                        'verified': False,
                    })
                client.on('chat', onChat)

            def unsignedChat(message):
                client.write('chat', {'message': message})

            client.chat = getattr(client, '_signedChat', None) or unsignedChat
            client.emit('playerJoin')

        if mcData.supportFeature('hasConfigurationState'):
            client.write('login_acknowledged', {})
            _enter_config_state(client, onReady)
            client.on('start_configuration', lambda *a: _enter_config_state(client, None))
        else:
            client.state = states.PLAY
            onReady()
    client.once('success', onSuccess)


def _enter_config_state(client, finishCb):
    if client.state == states.CONFIGURATION:
        return
    if client.state == states.PLAY:
        client.write('configuration_acknowledged', {})
    client.state = states.CONFIGURATION

    client.once('select_known_packs', lambda *a: client.write('select_known_packs', {'packs': []}))
    client.once('code_of_conduct', lambda *a: client.write('accept_code_of_conduct', {}))

    def onFinish(*_):
        client.write('finish_configuration', {})
        client.state = states.PLAY
        if finishCb:
            finishCb()
    client.once('finish_configuration', onFinish)


# createClient.js
def createClient(options):
    assert options, 'options is required'
    assert options.get('username'), 'username is required'
    if not options.get('version') and not options.get('realms'):
        options['version'] = False

    optVersion = options.get('version') or defaultVersion
    mcData = _registry.load_registry(optVersion)
    if not mcData:
        raise Exception(f'unsupported protocol version: {optVersion}')
    version = mcData.version
    options['majorVersion'] = version.majorVersion
    options['protocolVersion'] = version.version
    hideErrors = options.get('hideErrors', False)

    ClientImpl = options.get('Client') or Client
    client = ClientImpl(False, version.minecraftVersion, options.get('customPackets'), hideErrors)

    _tcp_dns(client, options)

    def onReady():
        _setProtocol(client, options)
        _keepalive(client, options)
        _encrypt(client, options)
        _play(client, options)
        _compress(client, options)
        _pluginChannels(client, options)
        _versionChecking(client, options)

    auth = options.get('auth')
    if callable(auth):
        auth(client, options)
        onReady()
    elif auth == 'microsoft':
        async def doAuth():
            try:
                from pyflayer.protocol import auth as auth_mod
                session = await auth_mod.authenticate(options)
                client.session = session
                client.username = session['selectedProfile']['name']
                client.uuid = session['selectedProfile']['id']
                options['haveCredentials'] = True
                options['accessToken'] = session.get('accessToken')
            except Exception as err:
                client.emit('error', err)
                return
            onReady()
            options['connect'](client)
        asyncio.ensure_future(doAuth())
    else:  # offline (default)
        client.username = options['username']
        client.uuid = uuid_util.nameToMcOfflineUUID(client.username)
        options['auth'] = 'offline'
        onReady()
        options['connect'](client)

    return client
