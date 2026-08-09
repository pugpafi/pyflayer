# Ported from bedrock-protocol/src/{client.js,connection.js,createClient.js} --
# offline-mode-only client (see login.py for why online/Xbox auth isn't ported).
import asyncio
import json

from pyflayer.events import (
    EventEmitter,
    clearInterval,
    clearTimeout,
    setInterval,
    setTimeout,
)
from pyflayer.protocol.bedrock import encryption as _encryption
from pyflayer.protocol.bedrock import keyexchange as _keyexchange
from pyflayer.protocol.bedrock import login as _login
from pyflayer.protocol.bedrock.framer import Framer
from pyflayer.protocol.bedrock.raknet import RakNetClient, RakNetTimeout
from pyflayer.protocol.bedrock.serializer import createDeserializer, createSerializer
from pyflayer.registry import load_registry, versionsByMinecraftVersion
from pyflayer.util import uuid_util

MIN_VERSION = '1.16.201'
CURRENT_VERSION = '1.26.30'

_default_options = {
    'version': CURRENT_VERSION,
    'autoInitPlayer': True,
    'offline': True,
    'connectTimeout': 9000,
    'compressionAlgorithm': 'deflate',
    'compressionLevel': 7,
    'compressionThreshold': 512,
}


class ClientStatus:
    Disconnected = 0
    Connecting = 1
    Authenticating = 2
    Initializing = 3
    Initialized = 4


class Client(EventEmitter):
    def __init__(self, options):
        super().__init__()
        self.options = {**_default_options, **options}
        # 'bedrock' (or a falsy version) means "use the latest version this pyflayer
        # release supports" -- lets scripts avoid hardcoding a version string that
        # goes stale the moment a newer Bedrock release ships. See CONVENTIONS.md's
        # "Bedrock Edition" section for how CURRENT_VERSION gets bumped upstream.
        if not self.options.get('version') or str(self.options['version']).lower() == 'bedrock':
            self.options['version'] = CURRENT_VERSION
        self.status = ClientStatus.Disconnected

        self.startGameData = {}
        self.registry = load_registry(f"bedrock_{self.options['version']}")
        self.options['protocolVersion'] = self.registry.version.version
        if self.options['protocolVersion'] is None:
            raise Exception(f"Unsupported version: '{self.options['version']}', no data available")

        # Bedrock stopped requiring session-wide compression as of 1.19.30; before
        # that every batch is deflate-compressed regardless of the threshold check.
        self.compressionAlgorithm = 'none' if self.versionGreaterThanOrEqualTo('1.19.30') else 'deflate'
        self.compressionThreshold = 512
        self.compressionLevel = self.options['compressionLevel']
        self.compressionHeader = 0
        self.compressionReady = False
        self.batchHeader = 0xFE

        self.features = {
            'compressorInHeader': self.registry.supportFeature('compressorInPacketHeader'),
            'itemRegistryPacket': self.registry.supportFeature('itemRegistryPacket'),
            'newLoginIdentityFields': self.registry.supportFeature('newLoginIdentityFields'),
        }

        self.serializer = createSerializer(self.options['version'])
        self.deserializer = createDeserializer(self.options['version'])

        self.sendQ = []
        self._loop_handle = None
        self.connectTimeout = None
        self.session = None  # only ever set by Microsoft-auth (not ported); stays None

        _keyexchange.KeyExchange(self, self.options)
        _login.Login(self, self.options)

        self.connection = RakNetClient(
            self.options['host'], self.options['port'],
            protocol_version=11 if self.versionGreaterThanOrEqualTo('1.19.30') else 10)

        self.on('session', self._onSession)

    # version helpers (connection.js)
    def versionLessThan(self, version):
        return self._compareVersion(version) < 0

    def versionGreaterThan(self, version):
        return self._compareVersion(version) > 0

    def versionGreaterThanOrEqualTo(self, version):
        return self._compareVersion(version) >= 0

    def versionLessThanOrEqualTo(self, version):
        return self._compareVersion(version) <= 0

    def _compareVersion(self, version):
        # Mirrors options.js's Versions[] lookup: a lightweight minecraftVersion ->
        # protocol-number index built from the vendored common/protocolVersions.json,
        # not a full load_registry() (which needs a whole protocol.json + game data
        # snapshot that's only vendored for the single "latest" bedrock version).
        entry = versionsByMinecraftVersion['bedrock'].get(version)
        if entry is None:
            raise Exception(f'Unknown version: {version}')
        target = entry['version']
        current = self.options['protocolVersion']
        return (current > target) - (current < target)

    # lifecycle
    async def connect(self):
        if self.options.get('offline', False):
            self._createOfflineSession()
        else:
            await self._createOnlineSession()
        self.startQueue()

    def _createOfflineSession(self):
        if not self.options.get('username'):
            raise Exception('Must specify a valid username')
        self.profile = {
            'name': self.options['username'],
            'uuid': uuid_util.nameToMcOfflineUUID(self.options['username']),
            'xuid': 0,
        }
        self.username = self.profile['name']
        self.accessToken = []
        self.multiplayerToken = ''
        self.emit('session', self.profile)

    async def _createOnlineSession(self):
        # Microsoft/Xbox Live sign-in -- see pyflayer/protocol/bedrock/auth.py. Matches
        # bedrock-protocol's client/auth.js authenticate(): failures are reported via the
        # 'error' event rather than raised, since connect() runs as a fire-and-forget task.
        from pyflayer.protocol.bedrock import auth as _auth
        try:
            result = await _auth.authenticate(self.clientX509, self.options)
        except Exception as err:
            self.emit('error', err)
            return
        self.profile = result['profile']
        self.username = self.profile['name']
        self.accessToken = result['chain']
        self.multiplayerToken = result['multiplayerToken']
        self.emit('session', self.profile)

    def _onSession(self, sessionData):
        self.connection.onConnected = self._onConnected
        self.connection.onCloseConnection = self._onCloseConnection
        self.connection.onEncapsulated = self._onEncapsulated

        async def do_connect():
            try:
                await self.connection.connect(self.options['connectTimeout'] / 1000)
            except RakNetTimeout as e:
                self.emit('error', e)

        asyncio.ensure_future(do_connect())
        self.connectTimeout = setTimeout(self._onConnectTimeout, self.options['connectTimeout'])

    def _onConnectTimeout(self):
        if self.status == ClientStatus.Disconnected:
            self.connection.close()
            self.emit('error', Exception('Connect timed out'))

    def _onConnected(self):
        self.status = ClientStatus.Connecting
        if self.versionGreaterThanOrEqualTo('1.19.30'):
            self.queue('request_network_settings', {'client_protocol': self.options['protocolVersion']})
        else:
            self.sendLogin()

    def _onCloseConnection(self, reason=None):
        if self.status == ClientStatus.Disconnected:
            pass
        self.close()

    def _onEncapsulated(self, buffer, address):
        self.handle(bytes(buffer))

    def startQueue(self):
        self.sendQ = []
        self._loop_handle = setInterval(self._tick, 20)

    def _tick(self):
        if self.sendQ:
            batch = Framer(self)
            batch.addEncodedPackets(self.sendQ)
            self.sendQ = []
            if getattr(self, 'encryptionEnabled', False):
                self.sendEncryptedBatch(batch)
            else:
                self.sendDecryptedBatch(batch)

    # send/receive plumbing (connection.js)
    def _processOutbound(self, name, params):
        pass

    def write(self, name, params):
        self._processOutbound(name, params)
        batch = Framer(self)
        packet = self.serializer.createPacketBuffer({'name': name, 'params': params})
        batch.addEncodedPacket(packet)
        if getattr(self, 'encryptionEnabled', False):
            self.sendEncryptedBatch(batch)
        else:
            self.sendDecryptedBatch(batch)

    def queue(self, name, params):
        self._processOutbound(name, params)
        packet = self.serializer.createPacketBuffer({'name': name, 'params': params})
        if name == 'level_chunk':
            self.sendBuffer(packet)
            return
        self.sendQ.append(packet)

    def sendBuffer(self, buffer, immediate=False):
        if immediate:
            batch = Framer(self)
            batch.addEncodedPacket(buffer)
            if getattr(self, 'encryptionEnabled', False):
                self.sendEncryptedBatch(batch)
            else:
                self.sendDecryptedBatch(batch)
        else:
            self.sendQ.append(buffer)

    def sendDecryptedBatch(self, batch):
        self.sendMCPE(batch.encode(), True)

    def sendEncryptedBatch(self, batch):
        self._encrypt(batch.getBuffer())

    def sendMCPE(self, buffer, immediate=False):
        if not self.connection.connected or self.status == ClientStatus.Disconnected:
            return
        self.connection.send_reliable(buffer, immediate)

    def onEncryptedPacket(self, buf):
        packet = (bytes([self.batchHeader]) + buf) if self.batchHeader is not None else buf
        self.sendMCPE(packet)

    def onDecryptedPacket(self, buf):
        for packet in Framer.getPackets(buf):
            self.readPacket(packet)

    def startEncryption(self, iv):
        self.encryptionEnabled = True
        self._decrypt = _encryption.createDecryptor(self, iv)
        self._encrypt = _encryption.createEncryptor(self, iv)

    def handle(self, buffer):
        if getattr(self, 'encryptionEnabled', False):
            self._decrypt(buffer[1:])
        else:
            for packet in Framer.decode(self, buffer):
                self.readPacket(packet)

    # login
    def sendLogin(self):
        self.status = ClientStatus.Authenticating
        self.createClientChain(None, self.options.get('offline', False))

        chain = [self.clientIdentityChain] + list(self.accessToken)
        if self.features.get('newLoginIdentityFields'):
            encodedChain = json.dumps({
                'Certificate': json.dumps({'chain': chain}),
                'AuthenticationType': 2 if self.options.get('offline') else 0,
                'Token': self.multiplayerToken or '',
            })
        else:
            encodedChain = json.dumps({'chain': chain})

        self.write('login', {
            'protocol_version': self.options['protocolVersion'],
            'tokens': {'identity': encodedChain, 'client': self.clientUserChain},
        })
        self.emit('loggingIn')

    def updateCompressorSettings(self, packet):
        self.compressionAlgorithm = packet.get('compression_algorithm') or 'deflate'
        self.compressionThreshold = packet.get('compression_threshold')
        self.compressionReady = True

    def onPlayStatus(self, statusPacket):
        if self.status == ClientStatus.Initializing and self.options.get('autoInitPlayer', True):
            if statusPacket.get('status') == 'player_spawn':
                self.status = ClientStatus.Initialized
                if not self.startGameData.get('runtime_entity_id'):
                    self.once('start_game', lambda *_: self.write(
                        'set_local_player_as_initialized',
                        {'runtime_entity_id': self.entityId}))
                else:
                    self.write('set_local_player_as_initialized', {'runtime_entity_id': self.entityId})
                self.emit('spawn')

    def onDisconnectRequest(self, packet):
        self.emit('kick', packet)
        self.close()

    @property
    def entityId(self):
        return self.startGameData.get('runtime_entity_id')

    def disconnect(self, reason='Client leaving', hide=False):
        if self.status == ClientStatus.Disconnected:
            return
        self.write('disconnect', {
            'hide_disconnect_screen': hide, 'message': reason, 'filtered_message': '',
        })
        self.close(reason)

    def close(self, reason=None):
        if self.status != ClientStatus.Disconnected:
            self.emit('close')
        clearInterval(self._loop_handle)
        clearTimeout(self.connectTimeout)
        self.sendQ = []
        if self.connection is not None:
            self.connection.close(reason)
        self.removeAllListeners()
        self.status = ClientStatus.Disconnected

    def readPacket(self, packet):
        try:
            des = self.deserializer.parsePacketBuffer(packet)
        except Exception as e:
            self.emit('error', e)
            return
        pakData = {'name': des['data']['name'], 'params': des['data']['params']}
        self.emit('packet', des)

        name = des['data']['name']
        if name == 'server_to_client_handshake':
            self.emit('client.server_handshake', des['data']['params'])
        elif name == 'network_settings':
            self.updateCompressorSettings(des['data']['params'])
            if self.status == ClientStatus.Connecting:
                self.sendLogin()
        elif name == 'disconnect':
            self.emit(name, des['data']['params'])
            self.onDisconnectRequest(des['data']['params'])
        elif name == 'start_game':
            self.startGameData = pakData['params']
            self._updateShieldId(pakData['params'])
        elif name == 'item_registry':
            self._updateShieldId(pakData['params'])
        elif name == 'play_status':
            if self.status == ClientStatus.Authenticating:
                self.emit('join')
                self.status = ClientStatus.Initializing
            self.onPlayStatus(pakData['params'])
        else:
            if self.status not in (ClientStatus.Initializing, ClientStatus.Initialized):
                return

        self.emit(name, des['data']['params'])

    def _updateShieldId(self, params):
        for state in (params.get('itemstates') or []):
            if state.get('name') == 'minecraft:shield':
                self.serializer.proto.setVariable('ShieldItemID', state['runtime_id'])
                self.deserializer.proto.setVariable('ShieldItemID', state['runtime_id'])
                break

    async def ping(self):
        return await self.connection.ping(self.options['connectTimeout'])


def createClient(options):
    options = dict(options or {})
    client = Client(options)
    asyncio.ensure_future(client.connect())
    return client
