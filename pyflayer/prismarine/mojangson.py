# Ported from mojangson@2.
"""Parse and write SNBT using prismarine-nbt-shaped trees.

``parse(text)`` returns the same JSON-ish node shape as
:mod:`pyflayer.prismarine.nbt`::

    parse('{Count:1b,id:"minecraft:stone"}')
    -> {'type': 'compound', 'value': {
           'Count': {'type': 'byte', 'value': 1},
           'id':    {'type': 'string', 'value': 'minecraft:stone'}}}

Like the JS library, the root node returned by ``parse`` carries no ``name``
key (unlike ``nbt.parse``, whose root always has one).

Handled syntax: compounds ``{k:v}``, lists ``[a,b]``, typed arrays ``[B;...]``
``[I;...]`` ``[L;...]``, single/double-quoted strings with escapes, unquoted
strings, numbers with type suffixes (``b s l f d``, case-insensitive),
booleans ``true``/``false`` (-> byte 1/0). Longs are plain Python ints (see
the deviation note in :mod:`pyflayer.prismarine.nbt`).

This parser is deliberately lenient enough to also accept plain JSON, because
mineflayer feeds base64-decoded JSON player-texture blobs through
``mojangson.simplify(mojangson.parse(...))`` (lib/plugins/entities.js).
"""

import re

from pyflayer.prismarine import nbt as _nbt

# Reuse prismarine-nbt simplify (identical tree shape).
simplify = _nbt.simplify

_UNQUOTED_CHARS = re.compile(r'[A-Za-z0-9._+\-]')
_UNQUOTED_KEY = re.compile(r'^[A-Za-z0-9._+\-]+$')
_INT_BODY = re.compile(r'^[-+]?\d+$')
_FLOAT_BODY = re.compile(r'^[-+]?(?:\d+\.\d*|\.\d+|\d+\.?)(?:[eE][-+]?\d+)?$')

_ESCAPES = {
    'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f',
    '"': '"', "'": "'", '\\': '\\', '/': '/'
}

_ARRAY_KINDS = {'B': 'byteArray', 'I': 'intArray', 'L': 'longArray'}


class MojangsonParseError(ValueError):
    pass


class _Parser:
    def __init__(self, text):
        self.text = text
        self.pos = 0

    # low level
    def error(self, message):
        return MojangsonParseError(f'{message} at position {self.pos} in mojangson {self.text!r}')

    def ws(self):
        text = self.text
        n = len(text)
        while self.pos < n and text[self.pos] in ' \t\r\n':
            self.pos += 1

    def peek(self):
        if self.pos >= len(self.text):
            return ''
        return self.text[self.pos]

    def expect(self, ch):
        if self.peek() != ch:
            raise self.error(f'expected {ch!r}')
        self.pos += 1

    # values
    def value(self):
        self.ws()
        ch = self.peek()
        if ch == '{':
            return self.compound()
        if ch == '[':
            return self.listOrArray()
        if ch == '"' or ch == "'":
            return {'type': 'string', 'value': self.quotedString()}
        return self.unquotedValue()

    def compound(self):
        self.expect('{')
        value = {}
        self.ws()
        if self.peek() == '}':
            self.pos += 1
            return {'type': 'compound', 'value': value}
        while True:
            self.ws()
            key = self.key()
            self.ws()
            self.expect(':')
            value[key] = self.value()
            self.ws()
            ch = self.peek()
            if ch == ',':
                self.pos += 1
                continue
            if ch == '}':
                self.pos += 1
                return {'type': 'compound', 'value': value}
            raise self.error("expected ',' or '}' in compound")

    def key(self):
        ch = self.peek()
        if ch == '"' or ch == "'":
            return self.quotedString()
        return self.unquotedToken()

    def listOrArray(self):
        self.expect('[')
        # Typed array? [B;...] [I;...] [L;...]
        save = self.pos
        self.ws()
        kind = self.peek()
        if kind in _ARRAY_KINDS:
            self.pos += 1
            self.ws()
            if self.peek() == ';':
                self.pos += 1
                return self.typedArray(_ARRAY_KINDS[kind])
        self.pos = save
        return self.list()

    def typedArray(self, arrayType):
        values = []
        self.ws()
        if self.peek() == ']':
            self.pos += 1
            return {'type': arrayType, 'value': values}
        while True:
            node = self.value()
            if node['type'] not in ('byte', 'short', 'int', 'long'):
                raise self.error(f'expected integer element in {arrayType}')
            values.append(node['value'])
            self.ws()
            ch = self.peek()
            if ch == ',':
                self.pos += 1
                continue
            if ch == ']':
                self.pos += 1
                return {'type': arrayType, 'value': values}
            raise self.error(f"expected ',' or ']' in {arrayType}")

    def list(self):
        self.ws()
        if self.peek() == ']':
            self.pos += 1
            return {'type': 'list', 'value': {'type': 'end', 'value': []}}
        elemType = None
        values = []
        while True:
            node = self.value()
            if elemType is None:
                elemType = node['type']
            # Like the JS grammar we take the first element's type; a strictly
            # homogeneous check would reject some real-world data.
            values.append(node['value'])
            self.ws()
            ch = self.peek()
            if ch == ',':
                self.pos += 1
                continue
            if ch == ']':
                self.pos += 1
                return {'type': 'list', 'value': {'type': elemType, 'value': values}}
            raise self.error("expected ',' or ']' in list")

    def quotedString(self):
        quote = self.peek()
        self.pos += 1
        text = self.text
        n = len(text)
        out = []
        while True:
            if self.pos >= n:
                raise self.error('unterminated quoted string')
            ch = text[self.pos]
            self.pos += 1
            if ch == quote:
                return ''.join(out)
            if ch == '\\':
                if self.pos >= n:
                    raise self.error('unterminated escape sequence')
                esc = text[self.pos]
                self.pos += 1
                if esc == 'u':
                    hexDigits = text[self.pos:self.pos + 4]
                    if len(hexDigits) < 4:
                        raise self.error('bad \\u escape')
                    out.append(chr(int(hexDigits, 16)))
                    self.pos += 4
                else:
                    out.append(_ESCAPES.get(esc, esc))
            else:
                out.append(ch)

    def unquotedToken(self):
        start = self.pos
        text = self.text
        n = len(text)
        while self.pos < n and _UNQUOTED_CHARS.match(text[self.pos]):
            self.pos += 1
        if self.pos == start:
            raise self.error('expected a value')
        return text[start:self.pos]

    def unquotedValue(self):
        token = self.unquotedToken()
        if token == 'true':
            return {'type': 'byte', 'value': 1}
        if token == 'false':
            return {'type': 'byte', 'value': 0}
        node = _numberNode(token)
        if node is not None:
            return node
        return {'type': 'string', 'value': token}


def _numberNode(token):
    """Classify an unquoted token as a suffixed/unsuffixed SNBT number, or None."""
    if not token:
        return None
    suffix = token[-1]
    lower = suffix.lower()
    if lower in 'bsl' and _INT_BODY.match(token[:-1] or ''):
        typeName = {'b': 'byte', 's': 'short', 'l': 'long'}[lower]
        return {'type': typeName, 'value': int(token[:-1])}
    if lower in 'fd' and _FLOAT_BODY.match(token[:-1] or ''):
        typeName = {'f': 'float', 'd': 'double'}[lower]
        return {'type': typeName, 'value': float(token[:-1])}
    if _INT_BODY.match(token):
        return {'type': 'int', 'value': int(token)}
    if _FLOAT_BODY.match(token) and any(c in token for c in '.eE'):
        return {'type': 'double', 'value': float(token)}
    return None


def parse(text):
    """Parse a mojangson string into a prismarine-nbt shaped tree."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode('utf-8')
    p = _Parser(text)
    node = p.value()
    p.ws()
    if p.pos != len(p.text):
        raise p.error('unexpected trailing characters')
    return node


# stringify / normalize

_NUMBER_SUFFIX = {'byte': 'b', 'short': 's', 'int': '', 'long': 'l', 'float': 'f', 'double': 'd'}
_ARRAY_PREFIX = {'byteArray': ('B', 'b'), 'intArray': ('I', ''), 'longArray': ('L', 'l')}


def _numberToString(value):
    # Match JS String(): integral floats print without the trailing '.0'.
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _quoteString(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'


def _keyToString(key):
    if _UNQUOTED_KEY.match(key):
        return key
    return _quoteString(key)


def stringify(node):
    """Serialize an nbt-shaped tree back to a mojangson string."""
    type = node['type']
    value = node['value']
    if type in _NUMBER_SUFFIX:
        return _numberToString(value) + _NUMBER_SUFFIX[type]
    if type == 'string':
        return _quoteString(value)
    if type == 'compound':
        parts = [f'{_keyToString(k)}:{stringify(v)}' for k, v in value.items()]
        return '{' + ','.join(parts) + '}'
    if type == 'list':
        elemType = value.get('type', 'end')
        elems = value.get('value', [])
        parts = [stringify({'type': elemType, 'value': v}) for v in elems]
        return '[' + ','.join(parts) + ']'
    if type in _ARRAY_PREFIX:
        prefix, suffix = _ARRAY_PREFIX[type]
        return '[' + prefix + ';' + ','.join(str(v) + suffix for v in value) + ']'
    if type == 'end':
        return ''
    raise ValueError(f"cannot stringify nbt tag type '{type}'")


def normalize(text):
    """Parse then re-stringify a mojangson string (canonical form)."""
    return stringify(parse(text))
