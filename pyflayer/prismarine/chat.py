# Ported from prismarine-chat@1.

import copy
import json as _jsonlib
import re
import warnings
import weakref

# Formatting tables

_MOTD_COLOR_CODES = {
    'black': '§0',
    'dark_blue': '§1',
    'dark_green': '§2',
    'dark_aqua': '§3',
    'dark_red': '§4',
    'dark_purple': '§5',
    'gold': '§6',
    'gray': '§7',
    'dark_gray': '§8',
    'blue': '§9',
    'green': '§a',
    'aqua': '§b',
    'red': '§c',
    'light_purple': '§d',
    'yellow': '§e',
    'white': '§f',
    'reset': '§r'
}

_MOTD_FORMAT_CODES = {
    'bold': '§l',
    'italic': '§o',
    'underlined': '§n',
    'strikethrough': '§m',
    'obfuscated': '§k'
}

# § code -> ANSI escape (same table as prismarine-chat's defaultAnsiCodes)
defaultAnsiCodes = {
    '§0': '[30m',
    '§1': '[34m',
    '§2': '[32m',
    '§3': '[36m',
    '§4': '[31m',
    '§5': '[35m',
    '§6': '[33m',
    '§7': '[37m',
    '§8': '[90m',
    '§9': '[94m',
    '§a': '[92m',
    '§b': '[96m',
    '§c': '[91m',
    '§d': '[95m',
    '§e': '[93m',
    '§f': '[97m',
    '§l': '[1m',
    '§o': '[3m',
    '§n': '[4m',
    '§m': '[9m',
    '§k': '[6m',
    '§r': '[0m'
}

_CODE_TO_COLOR = {
    '0': 'black', '1': 'dark_blue', '2': 'dark_green', '3': 'dark_aqua',
    '4': 'dark_red', '5': 'dark_purple', '6': 'gold', '7': 'gray',
    '8': 'dark_gray', '9': 'blue', 'a': 'green', 'b': 'aqua',
    'c': 'red', 'd': 'light_purple', 'e': 'yellow', 'f': 'white'
}

_CODE_TO_FORMAT = {
    'k': 'obfuscated', 'l': 'bold', 'm': 'strikethrough', 'n': 'underlined', 'o': 'italic'
}

_LEGACY_CODES = set(_CODE_TO_COLOR) | set(_CODE_TO_FORMAT) | {'r'}

_STYLE_KEYS = ('color', 'bold', 'italic', 'underlined', 'strikethrough', 'obfuscated')

_KNOWN_JSON_KEYS = {
    'text', '', 'translate', 'with', 'fallback', 'extra', 'score', 'selector',
    'keybind', 'color', 'bold', 'italic', 'underlined', 'strikethrough',
    'obfuscated', 'clickEvent', 'hoverEvent', 'insertion', 'font', 'type', 'nbt',
    'block', 'entity', 'storage', 'interpret', 'separator'
}

# Java String.format subset used by Minecraft lang files: %s, %d, %1$s, %%

_FORMAT_TOKEN = re.compile(r'%(?:(\d+)\$)?([A-Za-z%])')


def vsprintf(fmt, args):
    """Substitute %s / %d / %1$s tokens like the JS lib's mini formatter."""
    state = {'i': 0}

    def repl(m):
        if m.group(2) == '%':
            return '%'
        if m.group(1) is not None:
            idx = int(m.group(1)) - 1
        else:
            idx = state['i']
            state['i'] += 1
        if 0 <= idx < len(args):
            return str(args[idx])
        return m.group(0)  # missing argument: leave the token as-is

    return _FORMAT_TOKEN.sub(repl, str(fmt))


# NBT (1.20.3+ chatPacketsUseNbtComponents) handling

_NBT_TYPES = {
    'byte', 'short', 'int', 'long', 'float', 'double', 'string', 'list',
    'compound', 'byteArray', 'intArray', 'longArray', 'shortArray', 'end'
}


def _isNbtNode(obj):
    """True for a prismarine-nbt shaped node: {'type': ..., 'value': ...}."""
    return (
        isinstance(obj, dict) and
        isinstance(obj.get('type'), str) and
        obj.get('type') in _NBT_TYPES and
        ('value' in obj or obj.get('type') == 'end')
    )


def _fallbackSimplify(node):
    """Minimal prismarine-nbt simplify(), used only if pyflayer.prismarine.nbt
    is not available yet."""
    if not isinstance(node, dict):
        return node
    type_ = node.get('type')
    value = node.get('value')
    if type_ == 'compound':
        return {k: _fallbackSimplify(v) for k, v in (value or {}).items()}
    if type_ == 'list':
        inner = value or {}
        innerType = inner.get('type')
        return [_fallbackSimplify({'type': innerType, 'value': v}) for v in (inner.get('value') or [])]
    if type_ == 'long' and isinstance(value, (list, tuple)) and len(value) == 2:
        result = (value[0] << 32) | (value[1] & 0xFFFFFFFF)
        if result >= 2 ** 63:
            result -= 2 ** 64
        return result
    if type_ in ('byteArray', 'intArray', 'longArray', 'shortArray'):
        return list(value or [])
    return value


def _simplifyNbt(node):
    try:
        from pyflayer.prismarine.nbt import simplify
    except ImportError:
        return _fallbackSimplify(node)
    return simplify(node)


def processNbtMessage(msg):
    """Convert an NBT-shaped chat component (1.20.3+) into a plain component
    (str / dict / list) accepted by the ChatMessage constructor.
    Returns None for null / end tags (like the JS helper)."""
    if msg is None:
        return None
    if isinstance(msg, str):
        return msg
    if _isNbtNode(msg):
        if msg.get('type') == 'end':
            return None
        return _simplifyNbt(msg)
    # already a plain component
    return msg


# MessageBuilder (registry independent, like the JS lib)

class MessageBuilder:
    """Port of prismarine-chat's MessageBuilder. All setters return self so
    calls can be chained; toJSON() produces a chat component dict.
    JS `builder.with` is exposed as `with_` (serialized as 'with')."""

    def __init__(self):
        self.bold = None
        self.italic = None
        self.underlined = None
        self.strikethrough = None
        self.obfuscated = None
        self.color = None
        self.text = None
        self.font = None
        self.insertion = None
        self.keybind = None
        self.score = None
        self.selector = None
        self.translate = None
        self.clickEvent = None
        self.hoverEvent = None
        self.extra = []
        self.with_ = []

    # style setters
    def setBold(self, val):
        self.bold = val
        return self

    def setItalic(self, val):
        self.italic = val
        return self

    def setUnderlined(self, val):
        self.underlined = val
        return self

    def setStrikethrough(self, val):
        self.strikethrough = val
        return self

    def setObfuscated(self, val):
        self.obfuscated = val
        return self

    def setColor(self, val):
        self.color = val
        return self

    def setFont(self, val):
        self.font = val
        return self

    # content setters
    def setText(self, val):
        self.text = val
        return self

    def setInsertion(self, val):
        self.insertion = val
        return self

    def setKeybind(self, val):
        self.keybind = val
        return self

    def setScore(self, name, objective):
        self.score = {'name': name, 'objective': objective}
        return self

    def setSelector(self, val):
        self.selector = val
        return self

    def setTranslate(self, val):
        self.translate = val
        return self

    def setClickEvent(self, action, value):
        self.clickEvent = {'action': action, 'value': value}
        return self

    def setHoverEvent(self, action, data, type_='show_text'):
        # Kept simple (raw contents); the JS lib builds typed contents objects.
        self.hoverEvent = {'action': action, 'contents': data, 'type': type_}
        return self

    def addExtra(self, *extras):
        for extra in extras:
            self.extra.append(extra)
        return self

    def addWith(self, *withs):
        for w in withs:
            self.with_.append(w)
        return self

    def resetFormatting(self):
        self.setBold(False)
        self.setItalic(False)
        self.setUnderlined(False)
        self.setStrikethrough(False)
        self.setObfuscated(False)
        self.setColor('reset')
        return self

    # serialization
    def toJSON(self):
        obj = {}
        for key in ('text', 'color', 'font', 'bold', 'italic', 'underlined',
                    'strikethrough', 'obfuscated', 'insertion', 'keybind',
                    'selector', 'translate'):
            val = getattr(self, key)
            if val is not None:
                obj[key] = val
        if self.score is not None:
            obj['score'] = self.score
        if self.clickEvent is not None:
            obj['clickEvent'] = self.clickEvent
        if self.hoverEvent is not None:
            obj['hoverEvent'] = self.hoverEvent
        if self.extra:
            obj['extra'] = [e.toJSON() if isinstance(e, MessageBuilder) else e for e in self.extra]
        if self.with_:
            obj['with'] = [w.toJSON() if isinstance(w, MessageBuilder) else w for w in self.with_]
        return obj

    def toString(self):
        return _jsonlib.dumps(self.toJSON())

    def __str__(self):
        return self.toString()

    # legacy string parsing
    @staticmethod
    def fromString(text, options=None):
        """Parse a legacy formatted string ('§aHello §lWorld') into a
        MessageBuilder tree. Returns None if the string yields no content
        (mineflayer's team.js relies on the None return)."""
        opts = options or {}
        sep = opts.get('colorSeparator', '&')
        if text is None:
            return None
        text = str(text)

        segments = []
        state = MessageBuilder()
        buf = []

        def cloneStyle(src):
            b = MessageBuilder()
            for k in _STYLE_KEYS:
                setattr(b, k, getattr(src, k))
            return b

        def flush():
            if buf:
                seg = cloneStyle(state)
                seg.setText(''.join(buf))
                segments.append(seg)
                del buf[:]

        i = 0
        n = len(text)
        slen = len(sep)
        while i < n:
            if (slen and text.startswith(sep, i) and i + slen < n and
                    text[i + slen].lower() in _LEGACY_CODES):
                code = text[i + slen].lower()
                flush()
                if code == 'r':
                    state.resetFormatting()
                elif code in _CODE_TO_COLOR:
                    # vanilla semantics: a color code also resets formatting
                    state.resetFormatting()
                    state.setColor(_CODE_TO_COLOR[code])
                else:
                    setattr(state, _CODE_TO_FORMAT[code], True)
                i += slen + 1
            else:
                buf.append(text[i])
                i += 1
        flush()

        if not segments:
            return None
        root = segments[0]
        for seg in segments[1:]:
            root.addExtra(seg)
        return root


# loader

_loaderCache = weakref.WeakKeyDictionary()
_CACHE_ATTR = '_prismarineChatClass'


def loader(registry):
    """Return a ChatMessage class bound to `registry` (cached per registry)."""
    if isinstance(registry, str):
        # JS loader also accepts a version string
        from pyflayer.registry import load_registry
        registry = load_registry(registry)

    try:
        cached = _loaderCache.get(registry)
    except TypeError:
        cached = getattr(registry, _CACHE_ATTR, None)
    if cached is not None:
        return cached

    cls = _makeChatMessageClass(registry)

    try:
        _loaderCache[registry] = cls
    except TypeError:
        try:
            setattr(registry, _CACHE_ATTR, cls)
        except (AttributeError, TypeError):
            pass  # unhashable and read-only registry: no caching possible
    return cls


def _makeChatMessageClass(registry):
    def _language():
        return getattr(registry, 'language', None) or {}

    class ChatMessage:
        def __init__(self, message, displayWarning=False):
            if isinstance(message, str):
                self.json = {'text': message}
            elif isinstance(message, list):
                self.json = {'extra': message}
            elif isinstance(message, dict):
                self.json = message
            else:
                raise Exception(
                    f'Expected String or Object for Message argument, got {type(message).__name__}')
            self.parse(displayWarning)

        # parsing
        def parse(self, displayWarning=False):
            """(Re)derive attributes from self.json. Called by the constructor
            and again by append()."""
            json_ = self.json

            # reset all derived attributes
            self.text = None
            self.translate = None
            self.with_ = None
            setattr(self, 'with', None)
            self.extra = None
            self.score = None
            self.selector = None
            self.keybind = None
            self.clickEvent = None
            self.hoverEvent = None
            self.insertion = None
            self.font = None
            for key in _STYLE_KEYS:
                setattr(self, key, None)

            # text ('' key is the NBT shorthand used by 1.20.3+ components)
            text = json_.get('text')
            if text is None:
                text = json_.get('')
            if isinstance(text, bool):
                text = None
            if isinstance(text, (str, int, float)):
                self.text = text

            # translate (+ with)
            translate = json_.get('translate')
            if isinstance(translate, str):
                self.translate = translate
                with_ = json_.get('with')
                if with_ is not None:
                    if not isinstance(with_, list):
                        raise Exception('with property must be an array in ChatMessage')
                    parsed = []
                    for entry in with_:
                        if _isNbtNode(entry):
                            entry = processNbtMessage(entry)
                        if isinstance(entry, (str, dict, list)):
                            parsed.append(ChatMessage(entry, displayWarning))
                        elif entry is None:
                            parsed.append(ChatMessage(''))
                        else:  # numbers / booleans coming from NBT
                            parsed.append(ChatMessage({'text': entry}))
                    self.with_ = parsed
                    setattr(self, 'with', parsed)

            # extra
            extra = json_.get('extra')
            if extra is not None:
                if not isinstance(extra, list):
                    raise Exception('extra property must be an array in ChatMessage')
                parsedExtra = []
                for entry in extra:
                    if _isNbtNode(entry):
                        entry = processNbtMessage(entry)
                    if isinstance(entry, (str, dict, list)):
                        parsedExtra.append(ChatMessage(entry, displayWarning))
                    elif entry is None:
                        parsedExtra.append(ChatMessage(''))
                    else:
                        parsedExtra.append(ChatMessage({'text': entry}))
                self.extra = parsedExtra

            # score / selector / keybind
            score = json_.get('score')
            if isinstance(score, dict):
                self.score = score
            selector = json_.get('selector')
            if isinstance(selector, str):
                self.selector = selector
            keybind = json_.get('keybind')
            if isinstance(keybind, str):
                self.keybind = keybind

            # events (kept raw; the JS lib additionally parses show_item
            # hover values with mojangson -- not needed by mineflayer)
            if json_.get('clickEvent') is not None:
                self.clickEvent = json_['clickEvent']
            if json_.get('hoverEvent') is not None:
                self.hoverEvent = json_['hoverEvent']
            if json_.get('insertion') is not None:
                self.insertion = json_['insertion']
            if json_.get('font') is not None:
                self.font = json_['font']

            # styling
            for key in _STYLE_KEYS:
                if json_.get(key) is not None:
                    setattr(self, key, json_[key])

            if displayWarning:
                for key in json_:
                    if key not in _KNOWN_JSON_KEYS:
                        warnings.warn(
                            f'ChatMessage: unknown message field {key!r}',
                            RuntimeWarning,
                            stacklevel=2,
                        )

        # flattening
        def _ownString(self, lang):
            """This node's text without extras (helper for toString/getText)."""
            if self.text is not None:
                return str(self.text)
            if self.translate is not None:
                args = [w.toString(lang) for w in (self.with_ or [])]
                fmt = lang.get(self.translate)
                if fmt is None:
                    fmt = self.json.get('fallback')
                if fmt is None:
                    fmt = self.translate
                return vsprintf(fmt, args)
            if self.selector is not None:
                return str(self.selector)
            if self.keybind is not None:
                return str(lang.get(self.keybind, self.keybind))
            if self.score is not None:
                value = self.score.get('value')
                return '' if value is None else str(value)
            return ''

        def toString(self, lang=None):
            """Flatten the message into plain text."""
            if lang is None:
                lang = _language()
            message = self._ownString(lang)
            if self.extra:
                message += ''.join(entry.toString(lang) for entry in self.extra)
            return message

        def valueOf(self):
            return self.toString()

        def __str__(self):
            return self.toString()

        def __repr__(self):
            return f'ChatMessage({self.json!r})'

        @property
        def length(self):
            count = len(str(self.text)) if self.text is not None else 0
            if self.extra:
                count += sum(entry.length for entry in self.extra)
            return count

        def getText(self, idx, lang=None):
            """Return a text part: part 0 is this node's own text, parts 1..n
            are the flattened extras. Non-int idx returns the whole string."""
            if lang is None:
                lang = _language()
            if not isinstance(idx, int) or isinstance(idx, bool):
                return self.toString(lang)
            parts = [self._ownString(lang)]
            if self.extra:
                parts.extend(entry.toString(lang) for entry in self.extra)
            if 0 <= idx < len(parts):
                return parts[idx]
            return ''

        def toMotd(self, lang=None, parent=None):
            """Flatten into a legacy §-coded string. `parent` carries the
            inherited style (maps style key -> § code)."""
            if lang is None:
                lang = _language()
            inherited = dict(parent) if parent else {}

            if self.color is not None:
                code = _MOTD_COLOR_CODES.get(self.color)
                if code is not None:
                    inherited['color'] = code
                # unknown colors (e.g. hex '#rrggbb') can't be encoded as § codes
            for prop in ('bold', 'italic', 'underlined', 'strikethrough', 'obfuscated'):
                if getattr(self, prop):
                    inherited[prop] = _MOTD_FORMAT_CODES[prop]

            styleStr = ''.join(inherited.get(k, '') for k in _STYLE_KEYS)

            message = ''
            if self.text is not None:
                message += styleStr + str(self.text)
            elif self.translate is not None:
                # each substituted arg restores this node's style afterwards
                args = [w.toMotd(lang, inherited) + ('§r' + styleStr if styleStr else '')
                        for w in (self.with_ or [])]
                fmt = lang.get(self.translate)
                if fmt is None:
                    fmt = self.json.get('fallback')
                if fmt is None:
                    fmt = self.translate
                message += styleStr + vsprintf(fmt, args)
            elif self.selector is not None:
                message += styleStr + str(self.selector)
            elif self.keybind is not None:
                message += styleStr + str(lang.get(self.keybind, self.keybind))
            elif self.score is not None:
                value = self.score.get('value')
                message += styleStr + ('' if value is None else str(value))

            if self.extra:
                message += ''.join(entry.toMotd(lang, inherited) for entry in self.extra)
            return message

        def toAnsi(self, lang=None, codes=None):
            """toMotd() with the § codes replaced by ANSI escapes."""
            if codes is None:
                codes = defaultAnsiCodes
            message = self.toMotd(lang)
            for k, v in codes.items():
                message = message.replace(k, v)
            return message + codes.get('§r', '')

        # mutation
        def clone(self):
            return ChatMessage(copy.deepcopy(self.json))

        def append(self, *messages):
            """Append messages (ChatMessage / str / component dict) to this
            message's extra, then re-parse."""
            if not isinstance(self.json.get('extra'), list):
                self.json['extra'] = []
            for message in messages:
                if isinstance(message, ChatMessage):
                    self.json['extra'].append(message.json)
                elif isinstance(message, (dict, list)):
                    self.json['extra'].append(message)
                else:
                    self.json['extra'].append({'text': message})
            self.parse()

        # constructors from network data
        @classmethod
        def fromNotch(cls, msg):
            """Build a ChatMessage from raw packet data. Accepts:
            - NBT-shaped dict ({'type': 'compound'/'string'/..., 'value': ...})
              as sent by 1.20.3+ (chatPacketsUseNbtComponents)
            - a JSON string (most versions)
            - a legacy §-coded string (pre-1.13 team names, MOTD, ...)
            - an already-decoded component dict/list"""
            if msg is None:
                return cls('')

            if _isNbtNode(msg):
                processed = processNbtMessage(msg)
                return cls('' if processed is None else processed)

            if isinstance(msg, (dict, list)):
                return cls(msg)

            if isinstance(msg, str):
                try:
                    parsed = _jsonlib.loads(msg)
                except ValueError:
                    parsed = _UNPARSED
                if parsed is not _UNPARSED:
                    if isinstance(parsed, (dict, list)):
                        return cls(parsed)
                    if parsed is None:
                        return cls('')
                    return cls(parsed if isinstance(parsed, str) else str(parsed))
                # not JSON: legacy formatted string
                result = MessageBuilder.fromString(msg, {'colorSeparator': '§'})
                return cls(result.toJSON() if result is not None else '')

            return cls(str(msg))

        @classmethod
        def fromNetwork(cls, chatType, params):
            """1.19+ client-side chat formatting: look up the chat format by
            its registry index and build a translate component from `params`
            (dict with keys like 'sender', 'target', 'content')."""
            formatting = getattr(registry, 'chatFormattingById', None) or {}
            fmt = formatting.get(chatType)
            if fmt is None:
                raise Exception(f'Unknown chat format code: {chatType!r}')
            return cls({
                'translate': fmt['formatString'],
                'with': [params.get(param) for param in fmt['parameters']]
            })

    ChatMessage.MessageBuilder = MessageBuilder
    ChatMessage.__name__ = 'ChatMessage'
    ChatMessage.__qualname__ = 'ChatMessage'
    return ChatMessage


_UNPARSED = object()
