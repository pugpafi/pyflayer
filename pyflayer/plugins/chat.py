# Ported from mineflayer/lib/plugins/chat.js
import json
import re

from pyflayer.events import clearTimeout, setTimeout
from pyflayer.promise_utils import onceWithCleanup

USERNAME_REGEX = r'(?:\(.{1,15}\)|\[.{1,15}\]|.){0,5}?(\w+)'
LEGACY_VANILLA_CHAT_REGEX = re.compile(rf'^{USERNAME_REGEX}\s?[>:\-»\])~]+\s(.*)$')


def _safe_json_loads(s, default=None):
    """Some servers/messages carry plain text where a JSON chat component is
    expected; fall back instead of raising, matching the existing tolerant
    pattern used by _isFormatted() below."""
    try:
        return json.loads(s)
    except (ValueError, TypeError):
        return default


def inject(bot, options=None):
    options = options or {}
    CHAT_LENGTH_LIMIT = options.get('chatLengthLimit')
    if CHAT_LENGTH_LIMIT is None:
        CHAT_LENGTH_LIMIT = 100 if bot.supportFeature('lessCharsInChat') else 256
    defaultChatPatterns = options.get('defaultChatPatterns', True)

    from pyflayer.prismarine import chat as chat_mod
    ChatMessage = chat_mod.loader(bot.registry)

    # chat.pattern.type emits an event for bot.on() of the same type, e.g. chatType =
    # whisper triggers bot.on('whisper')
    patterns = {}
    length = [0]

    def chatAddPattern(patternValue, typeValue):  # deprecated
        return bot.addChatPattern(typeValue, patternValue, {'deprecated': True})
    bot.chatAddPattern = chatAddPattern

    def addChatPatternSet(name, pats, opts=None):
        opts = opts or {}
        if not all(isinstance(p, re.Pattern) for p in pats):
            raise Exception('Pattern parameter should be of type RegExp')
        patterns[length[0]] = {
            'name': name, 'patterns': pats, 'position': 0, 'matches': [], 'messages': [],
            'repeat': opts.get('repeat', True), 'parse': opts.get('parse', False),
        }
        length[0] += 1
        return length[0]
    bot.addChatPatternSet = addChatPatternSet

    def addChatPattern(name, pattern, opts=None):
        opts = opts or {}
        if not isinstance(pattern, re.Pattern):
            raise Exception('Pattern parameter should be of type RegExp')
        patterns[length[0]] = {
            'name': name, 'patterns': [pattern], 'position': 0, 'matches': [], 'messages': [],
            'deprecated': opts.get('deprecated', False), 'repeat': opts.get('repeat', True),
            'parse': opts.get('parse', False),
        }
        idx = length[0]
        length[0] += 1
        return idx
    bot.addChatPattern = addChatPattern

    def removeChatPattern(name):
        if isinstance(name, int):
            patterns.pop(name, None)
        else:
            for idx in [i for i, p in patterns.items() if p and p.get('name') == name]:
                patterns[idx] = None
    bot.removeChatPattern = removeChatPattern

    def findMatchingPatterns(msg):
        found = []
        for idx, pattern in patterns.items():
            if not pattern:
                continue
            position, pats = pattern['position'], pattern['patterns']
            if pats[position].search(msg):
                found.append(idx)
        return found

    def _on_messagestr(msg, *args):
        originalMsg = args[1] if len(args) > 1 else None
        foundPatterns = findMatchingPatterns(msg)

        for ix in foundPatterns:
            p = patterns[ix]
            p['matches'].append(msg)
            p['messages'].append(originalMsg)
            p['position'] += 1

            if p.get('deprecated'):
                m = p['patterns'][0].search(p['matches'][0])
                matches = list(m.groups()) if m else []
                firstMsg = p['messages'][0]
                bot.emit(p['name'], *matches, getattr(firstMsg, 'translate', None), *p['messages'])
                p['messages'] = []  # clear out old messages
            else:  # regular parsing
                if len(p['patterns']) > len(p['matches']):
                    continue  # not all matches yet
                if p.get('parse'):
                    allMatches = []
                    for i, pattern in enumerate(p['patterns']):
                        m = pattern.search(p['matches'][i])
                        allMatches.append(list(m.groups()) if m else [])
                    bot.emit(f"chat:{p['name']}", allMatches)
                else:
                    bot.emit(f"chat:{p['name']}", p['matches'])
            # possibly null-ish if the user deletes them as soon as the match event is emitted
            if patterns.get(ix) and patterns[ix].get('repeat'):
                patterns[ix]['position'] = 0
                patterns[ix]['matches'] = []
            else:
                patterns[ix] = None
    bot.on('messagestr', _on_messagestr)

    def addDefaultPatterns():
        # 1.19 changes the chat format to move the <sender> prefix from message contents
        # to a separate field.
        # TODO: new chat listener to handle this
        if not defaultChatPatterns:
            return
        bot.addChatPattern('whisper', re.compile(rf'^{USERNAME_REGEX} whispers(?: to you)?:? (.*)$'),
                           {'deprecated': True})
        bot.addChatPattern('whisper', re.compile(rf'^\[{USERNAME_REGEX} -> \w+\s?\] (.*)$'), {'deprecated': True})
        bot.addChatPattern('chat', LEGACY_VANILLA_CHAT_REGEX, {'deprecated': True})
    addDefaultPatterns()

    def _on_playerChat(data, *_):
        message = data.get('formattedMessage')
        verified = data.get('verified')
        if bot.supportFeature('clientsideChatFormatting'):
            parameters = {
                'sender': _safe_json_loads(data['senderName']) if data.get('senderName') else None,
                'target': _safe_json_loads(data['targetName']) if data.get('targetName') else None,
                'content': _safe_json_loads(message, {'text': message}) if message else {'text': data.get('plainMessage')},
            }
            dtype = data['type']
            registryIndex = dtype.get('chatType') if isinstance(dtype, dict) and dtype.get('chatType') is not None else dtype
            msg = ChatMessage.fromNetwork(registryIndex, parameters)

            if data.get('unsignedContent'):
                msg.unsigned = ChatMessage.fromNetwork(registryIndex, {
                    'sender': parameters['sender'], 'target': parameters['target'],
                    'content': _safe_json_loads(data['unsignedContent'], {'text': data['unsignedContent']}),
                })
        else:
            msg = ChatMessage.fromNotch(message)
        bot.emit('message', msg, 'chat', data.get('sender'), verified)
        bot.emit('messagestr', str(msg), 'chat', msg, data.get('sender'), verified)
    bot._client.on('playerChat', _on_playerChat)

    _chatPositions = {1: 'system', 2: 'game_info'}

    def _on_systemChat(data, *_):
        msg = ChatMessage.fromNotch(data['formattedMessage'])
        bot.emit('message', msg, _chatPositions.get(data['positionId']), None)
        bot.emit('messagestr', str(msg), _chatPositions.get(data['positionId']), msg, None)
        if data['positionId'] == 2:
            bot.emit('actionBar', msg, None)
    bot._client.on('systemChat', _on_systemChat)

    def chatWithHeader(header, message):
        if isinstance(message, (int, float)):
            message = str(message)
        if not isinstance(message, str):
            raise Exception('Chat message type must be a string or number: ' + str(type(message)))

        if not header and message.startswith('/'):
            # Do not try and split a command without a header
            bot._client.chat(message)
            return

        lengthLimit = CHAT_LENGTH_LIMIT - len(header)
        for subMessage in message.split('\n'):
            if not subMessage:
                continue
            for i in range(0, len(subMessage), lengthLimit):
                smallMsg = header + subMessage[i:i + lengthLimit]
                bot._client.chat(smallMsg)

    async def tabComplete(text, assumeCommand=False, sendBlockInSight=True, timeout=5000):
        position = None
        if sendBlockInSight:
            block = bot.blockAtCursor()
            if block:
                position = block.position

        bot._client.write('tab_complete', {'text': text, 'assumeCommand': assumeCommand, 'lookedAtBlock': position})

        packet, = await onceWithCleanup(bot._client, 'tab_complete', timeout=timeout)
        return packet['matches']
    bot.tabComplete = tabComplete

    def whisper(username, message):
        chatWithHeader(f'/tell {username} ', message)
    bot.whisper = whisper

    def chat(message):
        chatWithHeader('', message)
    bot.chat = chat

    def awaitMessage(*args):
        import asyncio
        args = list(args)
        # JS: pop a trailing numeric timeout arg if present, else default 20000ms
        timeout = args.pop() if args and isinstance(args[-1], (int, float)) else 20000
        future = asyncio.get_event_loop().create_future()
        resolveMessages = []
        for x in args:
            if isinstance(x, list):
                resolveMessages.extend(x)
            else:
                resolveMessages.append(x)

        def on_timeout():
            bot.off('messagestr', messageListener)
            if not future.done():
                future.set_exception(Exception(f'Timeout waiting for message after {timeout}ms'))
        timeoutHandle = setTimeout(on_timeout, timeout)

        def messageListener(msg, *_):
            matched = any((x.search(msg) if isinstance(x, re.Pattern) else msg == x) for x in resolveMessages)
            if matched:
                clearTimeout(timeoutHandle)
                if not future.done():
                    future.set_result(msg)
                bot.off('messagestr', messageListener)
        bot.on('messagestr', messageListener)
        return future
    bot.awaitMessage = awaitMessage
