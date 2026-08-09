# Signed chat support based on minecraft-protocol's client/chat.js.
import hashlib
import json
import time

from pyflayer.prismarine.chat import processNbtMessage
from pyflayer.protocol.datatypes import minecraft as _minecraft_types
from pyflayer.protocol.protodef import ProtoDef

_MESSAGE_EXPIRE_TIME = 420000  # 7 minutes (ms)

# transforms/binaryStream.js's `concat` helper
_concat_proto = ProtoDef(False)
_concat_proto.addTypes(_minecraft_types)  # for the 'UUID' type


def concat(*args):
    """concat('i32', 1, 'UUID', uuid, 'pstring', text, ...) -> bytes.
    JS's concat indexes the raw type-function tuple directly (`types[type][1](value,
    buffer, offset, {})`), bypassing getFieldInfo -- so typeArgs is always `{}`, not
    whatever a bare type-name string would resolve to via the normal read/write/sizeOf
    dispatch (which yields typeArgs=None for a bare name). That `{}` is what degrades
    'pstring' to "raw utf8 bytes, no length prefix". Mirror that exactly here instead
    of going through ProtoDef.sizeOf/write (whose third parameter is rootNode, not
    typeArgs -- using it directly was the bug this comment replaced)."""
    allocLen = 0
    for i in range(0, len(args), 2):
        type_, value = args[i], args[i + 1]
        sizeFn = _concat_proto.types[type_][2]
        allocLen += sizeFn(_concat_proto, value, {}, {}) if callable(sizeFn) else sizeFn
    buffer = bytearray(allocLen)
    offset = 0
    for i in range(0, len(args), 2):
        type_, value = args[i], args[i + 1]
        writeFn = _concat_proto.types[type_][1]
        offset = writeFn(_concat_proto, value, buffer, offset, {}, {})
    return bytes(buffer)


def _isFormatted(message):
    # Should match ChatComponent.isDecorated from Vanilla.
    try:
        comp = json.loads(message)
    except (ValueError, TypeError):
        return False
    if not isinstance(comp, dict):
        return False
    for key in comp:
        if key != 'text':
            return True
    if comp.get('text') and comp['text'] != message:
        return True
    return False


# The three JS `extends Array` ring-buffer classes.
class SignatureCache:
    capacity = 128

    def __init__(self):
        self._data = [None] * self.capacity
        self.index = 0

    def push(self, e):
        if not e:
            return
        self._data[self.index] = e
        self.index = (self.index + 1) % self.capacity

    def __getitem__(self, i):
        return self._data[i]


class LastSeenMessagesWithInvalidation:
    capacity = 20

    def __init__(self, offset=0, pending=0, data=None):
        self._data = data if data is not None else [None] * self.capacity
        self.offset = offset
        self.pending = pending

    def push(self, e):
        if not e:
            return False
        self._data[self.offset] = {'pending': True, 'signature': e}
        self.offset = (self.offset + 1) % self.capacity
        self.pending += 1
        return True

    def map(self, fn):
        new = LastSeenMessagesWithInvalidation(offset=self.offset, pending=self.pending)
        new._data = [fn(v) for v in self._data]
        return new

    def __getitem__(self, i):
        return self._data[i]

    def __setitem__(self, i, v):
        self._data[i] = v

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)


class LastSeenMessages:
    capacity = 5

    def __init__(self, data=None, pending=0):
        self._data = data if data is not None else [None] * self.capacity
        self.pending = pending

    def push(self, e):
        # We do not acknowledge unsigned messages.
        if not e or not e.get('signature') or len(e['signature']) == 0:
            return False
        # Insert a new entry at the top and shift everything to the right.
        last = self._data[0]
        self._data[0] = e
        if last and last.get('sender') != e.get('sender'):
            for i in range(1, self.capacity):
                current = self._data[i]
                self._data[i] = last
                last = current
                # If we found an existing entry for the sender ID, stop shifting.
                if not current or current.get('sender') == e.get('sender'):
                    break
        return True

    def __getitem__(self, i):
        return self._data[i]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)


class _CappedChatHistory:
    capacity = 1024

    def __init__(self):
        self._data = []

    def push(self, e):
        self._data.append(e)
        if len(self._data) > self.capacity:
            self._data.pop(0)

    def __getitem__(self, i):
        return self._data[i] if i < len(self._data) else None

    def __len__(self):
        return len(self._data)


# inject(client, options) -- src/client/chat.js's `module.exports`
def inject(client, options=None):
    options = options or {}
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes as _hashes
    from cryptography.hazmat.primitives.asymmetric import padding as _padding
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    from pyflayer.registry import load_registry

    mcData = load_registry(client.version)
    client._players = {}
    client._lastChatSignature = None
    client._lastRejectedMessage = None

    # last n (5 or 20) messages the player has seen, from unique players
    if mcData.supportFeature('chainedChatWithHashing'):
        client._lastSeenMessages = LastSeenMessages()
    else:
        client._lastSeenMessages = LastSeenMessagesWithInvalidation()

    # 1.20.3+ serializes chat components in either NBT or JSON; normalize NBT shapes.
    # JS's processNbtMessage returns JSON.stringify(simplify(msg)) -- a JSON *string* --
    # and downstream consumers (mineflayer's chat plugin) JSON.parse it, so a plain
    # simplified component here breaks them.
    def processMessage(msg):
        if not mcData.supportFeature('chatPacketsUseNbtComponents'):
            return msg
        processed = processNbtMessage(msg)
        return None if processed is None else json.dumps(processed)

    client._signatureCache = SignatureCache()  # last 128 inbound signed messages (1.19.3 validation)
    client._lastChatHistory = _CappedChatHistory()  # last 1024 inbound messages, for report lookup

    def _rsa_verify(pubkey, signable, signature):
        try:
            pubkey.verify(signature, signable, _padding.PKCS1v15(), _hashes.SHA256())
            return True
        except InvalidSignature:
            return False

    def _rsa_sign(privkey, signable):
        return privkey.sign(signable, _padding.PKCS1v15(), _hashes.SHA256())

    def updateAndValidateSession(uuid, message, currentSignature, index, previousMessages, salt, timestamp):
        player = client._players.get(uuid)
        if not (player and player.get('hasChainIntegrity')):
            return False

        if (not player.get('lastSignature') or player['lastSignature'] == currentSignature
                or index > player.get('sessionIndex', -1)):
            player['lastSignature'] = currentSignature
            player['sessionIndex'] = index
        else:
            player['hasChainIntegrity'] = False

        if player['hasChainIntegrity']:
            length = len(message.encode('utf-8'))
            validBuffers = []
            for msg in previousMessages:
                sig = msg.get('signature') or client._signatureCache[msg.get('id')]
                if isinstance(sig, (bytes, bytearray)):
                    validBuffers.append(bytes(sig))

            if validBuffers:
                acknowledgements = ['i32', len(validBuffers), 'buffer', b''.join(validBuffers)]
            else:
                acknowledgements = ['i32', 0]
            signable = concat('i32', 1, 'UUID', uuid, 'UUID', player['sessionUuid'], 'i32', index,
                              'i64', salt, 'i64', timestamp // 1000, 'i32', length, 'pstring', message,
                              *acknowledgements)
            player['hasChainIntegrity'] = _rsa_verify(player['publicKey'], signable, currentSignature)

        return player['hasChainIntegrity']

    def updateAndValidateChat(uuid, previousSignature, currentSignature, payload):
        player = client._players.get(uuid)
        if not (player and player.get('hasChainIntegrity')):
            return False

        if not player.get('lastSignature'):
            player['lastSignature'] = currentSignature
        elif player['lastSignature'] == previousSignature:
            player['lastSignature'] = currentSignature
        else:
            player['hasChainIntegrity'] = False

        if player['hasChainIntegrity']:
            signable = (bytes(previousSignature) if previousSignature else b'') + concat('UUID', uuid) + bytes(payload)
            player['hasChainIntegrity'] = _rsa_verify(player['publicKey'], signable, currentSignature)

        return player['hasChainIntegrity']

    def _on_player_remove(packet, *_):
        for player in packet['players']:
            # 1.19.3+ sends a bare array of UUID strings; older formats sent
            # {'UUID': ...} objects
            uuid = player if isinstance(player, str) else player.get('UUID')
            client._players.pop(uuid, None)
    client.on('player_remove', _on_player_remove)

    def _on_player_info(packet, *_):
        for player in packet['data']:
            if player.get('chatSession'):
                keyBytes = bytes(player['chatSession']['publicKey']['keyBytes'])
                client._players[player['uuid']] = {
                    'publicKey': load_der_public_key(keyBytes),
                    'publicKeyDER': keyBytes,
                    'sessionUuid': player['chatSession']['uuid'],
                    'sessionIndex': True,
                    'hasChainIntegrity': True,
                }
            if player.get('crypto'):
                keyBytes = bytes(player['crypto']['publicKey'])
                client._players[player['uuid']] = {
                    'publicKey': load_der_public_key(keyBytes),
                    'publicKeyDER': keyBytes,
                    'signature': player['crypto'].get('signature'),
                    'displayName': player.get('displayName') or player.get('name'),
                    'hasChainIntegrity': True,
                }
            if packet.get('action') == 'remove_player':  # Only 1.8-1.9
                client._players.pop(player['uuid'], None)
    client.on('player_info', _on_player_info)

    def _on_profileless_chat(packet, *_):
        # Profileless chat is parsed as an unsigned player chat message but logged as
        # a system message.
        client.emit('playerChat', {
            'formattedMessage': processMessage(packet['message']),
            'type': packet.get('type'),
            'senderName': processMessage(packet.get('name')),
            'targetName': processMessage(packet.get('target')),
            'verified': False,
        })
        client._lastChatHistory.push({
            'type': 2,  # System message
            'message': {'decorated': packet.get('content')},
            'timestamp': time.time() * 1000,
        })
    client.on('profileless_chat', _on_profileless_chat)

    def _on_system_chat(packet, *_):
        client.emit('systemChat', {
            'positionId': 2 if packet.get('isActionBar') else 1,
            'formattedMessage': processMessage(packet['content']),
        })
        client._lastChatHistory.push({
            'type': 2, 'message': {'decorated': packet['content']}, 'timestamp': time.time() * 1000,
        })
    client.on('system_chat', _on_system_chat)

    def _on_message_header(packet, *_):  # [1.19.2]
        updateAndValidateChat(packet['senderUuid'], packet.get('previousSignature'), packet['signature'],
                              packet['messageHash'])
        client._lastChatHistory.push({
            'type': 1, 'previousSignature': packet.get('previousSignature'),
            'signature': packet['signature'], 'messageHash': packet['messageHash'],
        })
    client.on('message_header', _on_message_header)

    def _on_hide_message(packet, *_):
        if mcData.supportFeature('useChatSessions'):
            signature = packet.get('signature') or client._signatureCache[packet.get('id')]
            if signature:
                def _clear(ack):
                    if ack and ack.get('signature') == signature and ack.get('pending'):
                        return None
                    return ack
                client._lastSeenMessages = client._lastSeenMessages.map(_clear)
    client.on('hide_message', _on_hide_message)

    def _on_player_chat(packet, *_):
        if mcData.supportFeature('useChatSessions'):
            tsDelta = int(time.time() * 1000) - packet['timestamp']
            expired = not packet.get('timestamp') or tsDelta > _MESSAGE_EXPIRE_TIME or tsDelta < 0
            verified = (not packet.get('unsignedChatContent')
                       and updateAndValidateSession(packet['senderUuid'], packet['plainMessage'], packet['signature'],
                                                    packet['index'], packet['previousMessages'], packet['salt'],
                                                    packet['timestamp'])
                       and not expired)
            if verified:
                client._signatureCache.push(packet['signature'])
            client.emit('playerChat', {
                'globalIndex': packet.get('globalIndex'),
                'plainMessage': packet['plainMessage'],
                'unsignedContent': processMessage(packet.get('unsignedChatContent')),
                'type': packet.get('type'),
                'sender': packet['senderUuid'],
                'senderName': processMessage(packet.get('networkName')),
                'targetName': processMessage(packet.get('networkTargetName')),
                'verified': verified,
            })

            player = client._players.get(packet['senderUuid'])
            client._lastChatHistory.push({
                'type': 0, 'signature': packet['signature'], 'message': {'plain': packet['plainMessage']},
                'session': {'index': packet['index'], 'uuid': player.get('sessionUuid') if player else None},
                'timestamp': packet['timestamp'], 'salt': packet['salt'],
                'lastSeen': [m.get('signature') or client._signatureCache[m.get('id')]
                            for m in packet['previousMessages']],
            })

            if client._lastSeenMessages.push(packet['signature']) and client._lastSeenMessages.pending > 64:
                client.write('message_acknowledgement', {'count': client._lastSeenMessages.pending})
                client._lastSeenMessages.pending = 0
            return

        if mcData.supportFeature('chainedChatWithHashing'):
            hash_ = hashlib.sha256()
            hash_.update(concat('i64', packet['salt'], 'i64', packet['timestamp'] // 1000,
                                'pstring', packet['plainMessage'], 'i8', 70))
            if packet.get('formattedMessage'):
                hash_.update(packet['formattedMessage'] if isinstance(packet['formattedMessage'], (bytes, bytearray))
                            else str(packet['formattedMessage']).encode('utf-8'))
            for previousMessage in packet['previousMessages']:
                hash_.update(concat('i8', 70, 'UUID', previousMessage['messageSender']))
                hash_.update(bytes(previousMessage['messageSignature']))

            tsDelta = int(time.time() * 1000) - packet['timestamp']
            expired = not packet.get('timestamp') or tsDelta > _MESSAGE_EXPIRE_TIME or tsDelta < 0
            verified = (not packet.get('unsignedChatContent')
                       and updateAndValidateChat(packet['senderUuid'], packet.get('previousSignature'),
                                                 packet['signature'], hash_.digest())
                       and not expired)
            client.emit('playerChat', {
                'plainMessage': packet['plainMessage'], 'unsignedContent': packet.get('unsignedChatContent'),
                'formattedMessage': packet.get('formattedMessage'), 'type': packet.get('type'),
                'sender': packet['senderUuid'], 'senderName': packet.get('networkName'),
                'targetName': packet.get('networkTargetName'), 'verified': verified,
            })

            client._lastChatHistory.push({
                'type': 0, 'previousSignature': packet.get('previousSignature'), 'signature': packet['signature'],
                'message': {'plain': packet['plainMessage'], 'decorated': packet.get('formattedMessage')},
                'messageHash': packet.get('messageHash'), 'timestamp': packet['timestamp'], 'salt': packet['salt'],
                'lastSeen': packet['previousMessages'],
            })

            pushed = client._lastSeenMessages.push({'sender': packet['senderUuid'], 'signature': packet['signature']})
            if pushed:
                client._lastSeenMessages.pending = getattr(client._lastSeenMessages, 'pending', 0) + 1
                if client._lastSeenMessages.pending > 64:
                    client.write('message_acknowledgement', {
                        'previousMessages': [{'messageSender': e['sender'], 'messageSignature': e['signature']}
                                            for e in client._lastSeenMessages if e],
                        'lastRejectedMessage': client._lastRejectedMessage,
                    })
                    client._lastSeenMessages.pending = 0
            return

        pubKey = (client._players.get(packet['senderUuid']) or {}).get('publicKey')
        client.emit('playerChat', {
            'formattedMessage': packet.get('signedChatContent') or packet.get('unsignedChatContent'),
            'type': packet.get('type'), 'sender': packet['senderUuid'], 'senderName': packet.get('senderName'),
            'senderTeam': packet.get('senderTeam'),
            'verified': bool(pubKey and not packet.get('unsignedChatContent')) and client.verifyMessage(pubKey, packet),
        })
    client.on('player_chat', _on_player_chat)

    sliceIndexForMessage = {}

    def _on_declare_commands(packet, *_):
        nodes = packet['nodes']

        def visit(commandName, node, depth=0):
            name = node['extraNodeData']['name']
            if node['extraNodeData'].get('parser') == 'minecraft:message':
                sliceIndexForMessage[commandName] = (name, depth)
            for child in node['children']:
                visit(commandName, nodes[child], depth + 1)

        for commandNode in nodes[0]['children']:
            node = nodes[commandNode]
            commandName = node['extraNodeData']['name']
            visit(commandName, node, 0)
    client.on('declare_commands', _on_declare_commands)

    def signaturesForCommand(string, ts, salt, preview, acknowledgements):
        signatures = []
        slices = string.split(' ')
        if slices[0] in sliceIndexForMessage:
            fieldName, sliceIndex = sliceIndexForMessage[slices[0]]
            sliced = slices[sliceIndex:]
            if sliced:
                signable = ' '.join(sliced)
                signatures.append({'argumentName': fieldName,
                                   'signature': client.signMessage(signable, ts, salt, preview, acknowledgements)})
        return signatures

    state = {'pendingChatRequest': None, 'lastPreviewRequestId': 0}

    def getAcknowledgements():
        from pyflayer.protocol.datatypes import (
            computeChatChecksum,  # noqa: F401 (re-export parity)
        )
        acc = 0
        acknowledgements = []
        lsm = client._lastSeenMessages
        for i in range(lsm.capacity):
            idx = (lsm.offset + i) % 20
            message = lsm[idx]
            if message:
                acc |= 1 << i
                acknowledgements.append(message['signature'])
                message['pending'] = False

        bitset = bytearray(3)
        bitset[0] = acc & 0xFF
        bitset[1] = (acc >> 8) & 0xFF
        bitset[2] = (acc >> 16) & 0xFF

        return acknowledgements, bytes(bitset)

    def _signedChat(message, chatOptions=None):
        from pyflayer.protocol.datatypes import computeChatChecksum
        chatOptions = dict(chatOptions or {})
        chatOptions['timestamp'] = chatOptions.get('timestamp') or int(time.time() * 1000)
        chatOptions['salt'] = chatOptions.get('salt') or 1

        if message.startswith('/'):
            command = message[1:]
            if mcData.supportFeature('useChatSessions'):  # 1.19.3+
                acknowledgements, acknowledged = getAcknowledgements()
                canSign = getattr(client, 'profileKeys', None) and getattr(client, '_session', None)
                chatPacket = {
                    'command': command, 'timestamp': chatOptions['timestamp'], 'salt': chatOptions['salt'],
                    'argumentSignatures': (signaturesForCommand(command, chatOptions['timestamp'], chatOptions['salt'],
                                                               chatOptions.get('preview'), acknowledgements)
                                          if canSign else []),
                    'messageCount': client._lastSeenMessages.pending,
                    'checksum': computeChatChecksum(client._lastSeenMessages),  # 1.21.5+
                    'acknowledged': acknowledged,
                }
                packetName = ('chat_command_signed'
                             if (mcData.supportFeature('seperateSignedChatCommandPacket') and canSign)
                             else 'chat_command')
                client.write(packetName, chatPacket)
                client._lastSeenMessages.pending = 0
            else:
                client.write('chat_command', {
                    'command': command, 'timestamp': chatOptions['timestamp'], 'salt': chatOptions['salt'],
                    'argumentSignatures': (signaturesForCommand(command, chatOptions['timestamp'], chatOptions['salt'], None, [])
                                          if getattr(client, 'profileKeys', None) else []),
                    'signedPreview': chatOptions.get('didPreview'),
                    'previousMessages': [{'messageSender': e['sender'], 'messageSignature': e['signature']}
                                        for e in client._lastSeenMessages if e],
                    'checksum': computeChatChecksum(client._lastSeenMessages),
                    'lastRejectedMessage': client._lastRejectedMessage,
                })
            return

        if mcData.supportFeature('useChatSessions'):
            acknowledgements, acknowledged = getAcknowledgements()
            client.write('chat_message', {
                'message': message, 'timestamp': chatOptions['timestamp'], 'salt': chatOptions['salt'],
                'signature': (client.signMessage(message, chatOptions['timestamp'], chatOptions['salt'], None,
                                                 acknowledgements)
                             if (getattr(client, 'profileKeys', None) and getattr(client, '_session', None)) else None),
                'offset': client._lastSeenMessages.pending,
                'checksum': computeChatChecksum(client._lastSeenMessages),  # 1.21.5+
                'acknowledged': acknowledged,
            })
            client._lastSeenMessages.pending = 0
            return

        if chatOptions.get('skipPreview') or not client.serverFeatures.get('chatPreview'):
            client.write('chat_message', {
                'message': message, 'timestamp': chatOptions['timestamp'], 'salt': chatOptions['salt'],
                'signature': (client.signMessage(message, chatOptions['timestamp'], chatOptions['salt'],
                                                 chatOptions.get('preview'))
                             if getattr(client, 'profileKeys', None) else b''),
                'signedPreview': chatOptions.get('didPreview'),
                'previousMessages': [{'messageSender': e['sender'], 'messageSignature': e['signature']}
                                    for e in client._lastSeenMessages if e],
                'lastRejectedMessage': client._lastRejectedMessage,
                'checksum': computeChatChecksum(client._lastSeenMessages),  # 1.21.5+
            })
            client._lastSeenMessages.pending = 0
        elif client.serverFeatures.get('chatPreview'):
            client.write('chat_preview', {'query': state['lastPreviewRequestId'], 'message': message})
            state['pendingChatRequest'] = {'id': state['lastPreviewRequestId'], 'message': message, 'options': chatOptions}
            state['lastPreviewRequestId'] += 1
    client._signedChat = _signedChat

    def _on_chat_preview(packet, *_):
        pending = state['pendingChatRequest']
        if pending and pending['id'] == packet.get('queryId'):
            opts = dict(pending['options'])
            opts['skipPreview'] = True
            opts['didPreview'] = True
            opts['preview'] = packet['message'] if _isFormatted(packet['message']) else None
            client._signedChat(pending['message'], opts)
            state['pendingChatRequest'] = None
    client.on('chat_preview', _on_chat_preview)

    # Signing methods
    def signMessage(message, timestamp, salt=0, preview=None, acknowledgements=None):
        if not getattr(client, 'profileKeys', None):
            raise Exception("Can't sign message without profile keys, please set valid auth mode")

        if mcData.supportFeature('useChatSessions'):
            if not client._session.get('uuid'):
                raise Exception("Chat session not initialized. Can't send chat")

            length = len(message.encode('utf-8'))
            acks = acknowledgements or []
            previousMessages = (['i32', len(acks), 'buffer', b''.join(acks)] if acks else ['i32', 0])

            index = client._session['index']
            client._session['index'] += 1
            signable = concat('i32', 1, 'UUID', client.uuid, 'UUID', client._session['uuid'], 'i32', index,
                              'i64', salt, 'i64', timestamp // 1000, 'i32', length, 'pstring', message,
                              *previousMessages)
            return _rsa_sign(client.profileKeys['private'], signable)

        elif mcData.supportFeature('chainedChatWithHashing'):  # 1.19.2
            parts = []
            if client._lastChatSignature:
                parts.append(bytes(client._lastChatSignature))
            parts.append(concat('UUID', client.uuid))

            if isinstance(message, (bytes, bytearray)):
                parts.append(bytes(message))
            else:
                hash_ = hashlib.sha256()
                hash_.update(concat('i64', salt, 'i64', timestamp // 1000, 'pstring', message, 'i8', 70))
                if preview:
                    hash_.update(preview if isinstance(preview, (bytes, bytearray)) else str(preview).encode('utf-8'))
                for previousMessage in client._lastSeenMessages:
                    if not previousMessage:
                        continue
                    hash_.update(concat('i8', 70, 'UUID', previousMessage['sender']))
                    hash_.update(bytes(previousMessage['signature']))
                parts.append(hash_.digest())

            client._lastChatSignature = _rsa_sign(client.profileKeys['private'], b''.join(parts))
        else:  # 1.19
            signable = concat('i64', salt, 'UUID', client.uuid, 'i64', timestamp // 1000,
                              'pstring', json.dumps({'text': message}))
            client._lastChatSignature = _rsa_sign(client.profileKeys['private'], signable)

        return client._lastChatSignature
    client.signMessage = signMessage

    def verifyMessage(pubKey, packet):
        if mcData.supportFeature('chainedChatWithHashing'):  # 1.19.1+
            raise Exception(
                "Please listen to the 'playerChat' event instead to check message validity. "
                "client.verifyMessage is deprecated and only works on version 1.19.")

        if isinstance(pubKey, (bytes, bytearray)):
            pubKey = load_der_public_key(bytes(pubKey))
        signable = concat('i64', packet['salt'], 'UUID', packet['senderUuid'], 'i64', packet['timestamp'] // 1000,
                          'pstring', packet['signedChatContent'])
        return _rsa_verify(pubKey, signable, packet['signature'])
    client.verifyMessage = verifyMessage

    def reportPlayer(uuid, reason, reportedSignatures, comments):
        evidence = []

        def addEvidence(entry):
            evidence.append({
                'previousHeaderSignature': entry.get('previousSignature'), 'uuid': entry.get('senderUuid'),
                'message': entry.get('message'), 'messageHash': entry.get('messageHash'),
                'signature': entry.get('signature'), 'timestamp': entry.get('timestamp'),
                'salt': entry.get('salt'), 'lastSeen': entry.get('lastSeen'),
            })

        for i in range(client._lastChatHistory.capacity):
            entry = client._lastChatHistory[i]
            if not entry:
                continue
            for reportSig in reportedSignatures:
                if reportSig == entry.get('signature'):
                    addEvidence(entry)

        # Reporting depends on prismarine-auth's Realms report API.
        raise NotImplementedError(
            'reportPlayer requires the prismarine-auth report API, which is not ported.')
    client.reportPlayer = reportPlayer
