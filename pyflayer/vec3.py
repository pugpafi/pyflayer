# Ported from vec3@0.1.
import math
import re


def _euclideanMod(numerator, denominator):
    # JS: const result = numerator % denominator; return result < 0 ? result + denominator : result
    # (JS % is truncated division remainder -> math.fmod, not Python %)
    result = math.fmod(numerator, denominator)
    return result + denominator if result < 0 else result


def _jsRound(value):
    # JS Math.round: half-up towards +Infinity (Python round() is banker's rounding)
    return math.floor(value + 0.5)


class Vec3:
    __slots__ = ('x', 'y', 'z')

    def __init__(self, x, y, z):
        self.x = x
        self.y = y
        self.z = z

    def isZero(self):
        return self.x == 0 and self.y == 0 and self.z == 0

    def at(self, id):
        return self.toArray()[id]

    def xz(self):
        return [self.x, self.z]

    def xy(self):
        return [self.x, self.y]

    def yz(self):
        return [self.y, self.z]

    def xzy(self):
        return Vec3(self.x, self.z, self.y)

    def set(self, x, y, z):
        self.x = x
        self.y = y
        self.z = z
        return self

    def update(self, other):
        self.x = other.x
        self.y = other.y
        self.z = other.z
        return self

    def rounded(self):
        return self.clone().round()

    def round(self):
        self.x = _jsRound(self.x)
        self.y = _jsRound(self.y)
        self.z = _jsRound(self.z)
        return self

    def floored(self):
        return self.clone().floor()

    def floor(self):
        self.x = math.floor(self.x)
        self.y = math.floor(self.y)
        self.z = math.floor(self.z)
        return self

    def offset(self, dx, dy, dz):
        return Vec3(self.x + dx, self.y + dy, self.z + dz)

    def translate(self, dx, dy, dz):
        self.x += dx
        self.y += dy
        self.z += dz
        return self

    def add(self, other):
        self.x += other.x
        self.y += other.y
        self.z += other.z
        return self

    def subtract(self, other):
        self.x -= other.x
        self.y -= other.y
        self.z -= other.z
        return self

    def multiply(self, other):
        self.x *= other.x
        self.y *= other.y
        self.z *= other.z
        return self

    def divide(self, other):
        self.x /= other.x
        self.y /= other.y
        self.z /= other.z
        return self

    def plus(self, other):
        return self.offset(other.x, other.y, other.z)

    def minus(self, other):
        return self.offset(-other.x, -other.y, -other.z)

    def scaled(self, scalar):
        return Vec3(self.x * scalar, self.y * scalar, self.z * scalar)

    def abs(self):
        return Vec3(abs(self.x), abs(self.y), abs(self.z))

    def volume(self):
        return self.x * self.y * self.z

    def modulus(self, other):
        return Vec3(
            _euclideanMod(self.x, other.x),
            _euclideanMod(self.y, other.y),
            _euclideanMod(self.z, other.z))

    def distanceTo(self, other):
        dx = other.x - self.x
        dy = other.y - self.y
        dz = other.z - self.z
        return math.sqrt(dx * dx + dy * dy + dz * dz)

    def distanceSquared(self, other):
        dx = other.x - self.x
        dy = other.y - self.y
        dz = other.z - self.z
        return dx * dx + dy * dy + dz * dz

    def equals(self, other, error=0):
        if other is None:
            return False
        return (abs(self.x - other.x) <= error and
                abs(self.y - other.y) <= error and
                abs(self.z - other.z) <= error)

    def toString(self):
        return f'({self.x}, {self.y}, {self.z})'

    def clone(self):
        return self.offset(0, 0, 0)

    def min(self, other):
        return Vec3(min(self.x, other.x), min(self.y, other.y), min(self.z, other.z))

    def max(self, other):
        return Vec3(max(self.x, other.x), max(self.y, other.y), max(self.z, other.z))

    def norm(self):
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def dot(self, other):
        return self.x * other.x + self.y * other.y + self.z * other.z

    def cross(self, other):
        return Vec3(self.y * other.z - self.z * other.y,
                    self.z * other.x - self.x * other.z,
                    self.x * other.y - self.y * other.x)

    def unit(self):
        norm = self.norm()
        if norm == 0:
            return self.clone()
        return self.scaled(1 / norm)

    def normalize(self):
        norm = self.norm()
        if norm != 0:
            self.x /= norm
            self.y /= norm
            self.z /= norm
        return self

    def scale(self, scalar):
        self.x *= scalar
        self.y *= scalar
        self.z *= scalar
        return self

    def xyDistanceTo(self, other):
        dx = other.x - self.x
        dy = other.y - self.y
        return math.sqrt(dx * dx + dy * dy)

    def xzDistanceTo(self, other):
        dx = other.x - self.x
        dz = other.z - self.z
        return math.sqrt(dx * dx + dz * dz)

    def yzDistanceTo(self, other):
        dy = other.y - self.y
        dz = other.z - self.z
        return math.sqrt(dy * dy + dz * dz)

    def innerProduct(self, other):
        return self.x * other.x + self.y * other.y + self.z * other.z

    def manhattanDistanceTo(self, other):
        return abs(other.x - self.x) + abs(other.y - self.y) + abs(other.z - self.z)

    def toArray(self):
        return [self.x, self.y, self.z]

    # Python protocol glue (no JS counterpart)
    def __str__(self):
        return self.toString()

    def __repr__(self):
        return f'Vec3({self.x}, {self.y}, {self.z})'

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z

    def __eq__(self, other):
        if not isinstance(other, Vec3):
            return NotImplemented
        return self.equals(other)

    def __ne__(self, other):
        result = self.__eq__(other)
        if result is NotImplemented:
            return result
        return not result

    # Vec3 is mutable, so a value-based hash would be a trap. Keep identity
    # hash (like JS object identity in Maps/Sets).
    __hash__ = object.__hash__

    def __add__(self, other):
        if not isinstance(other, Vec3):
            return NotImplemented
        return self.plus(other)

    def __sub__(self, other):
        if not isinstance(other, Vec3):
            return NotImplemented
        return self.minus(other)

    def __mul__(self, scalar):
        if not isinstance(scalar, (int, float)):
            return NotImplemented
        return self.scaled(scalar)

    __rmul__ = __mul__

    def __neg__(self):
        return self.scaled(-1)


_STRING_RE = re.compile(r'^\(?\s*(-?[\d.]+)[,\s]+(-?[\d.]+)[,\s]+(-?[\d.]+)\s*\)?$')


def _num(value):
    # parseFloat equivalent, but keep exact-integer inputs as Python ints so
    # block coordinates stay ints (JS numbers do not distinguish 1 from 1.0).
    if isinstance(value, (int, float)):
        return value
    s = str(value).strip()
    try:
        return int(s)
    except ValueError:
        return float(s)


def v(x=None, y=None, z=None):
    """Factory matching the npm vec3 module's default export.

    Accepts: v() / v(None) -> Vec3(0, 0, 0); v(x, y, z); v([x, y, z]) or a
    tuple; v(Vec3) or any object/dict with x/y/z (returns a copy);
    v('(x, y, z)') / v('x, y, z') / v('x y z').
    """
    if x is None:
        return Vec3(0, 0, 0)
    if isinstance(x, (list, tuple)):
        return Vec3(_num(x[0]), _num(x[1]), _num(x[2]))
    if isinstance(x, dict):
        return Vec3(_num(x['x']), _num(x['y']), _num(x['z']))
    if isinstance(x, str) and y is None:
        match = _STRING_RE.match(x)
        if match:
            return Vec3(_num(match.group(1)), _num(match.group(2)), _num(match.group(3)))
        raise ValueError('vec3: cannot parse: ' + x)
    if hasattr(x, 'x') and hasattr(x, 'y') and hasattr(x, 'z'):
        return Vec3(_num(x.x), _num(x.y), _num(x.z))
    return Vec3(_num(x), _num(y), _num(z))
