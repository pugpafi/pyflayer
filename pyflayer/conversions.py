# Ported from mineflayer/lib/conversions.js
import math as _math

from pyflayer.math import euclideanMod
from pyflayer.vec3 import Vec3

PI = _math.pi
PI_2 = _math.pi * 2
TO_RAD = PI / 180
TO_DEG = 1 / TO_RAD
FROM_NOTCH_BYTE = 360 / 256
# From minecraft.wiki: Velocity is believed to be in units of 1/8000 of a block per server tick (50ms)
FROM_NOTCH_VEL = 1 / 8000


def toRadians(degrees):
    return TO_RAD * degrees


def toDegrees(radians):
    return TO_DEG * radians


def fromNotchianYaw(yaw):
    return euclideanMod(PI - toRadians(yaw), PI_2)


def fromNotchianPitch(pitch):
    return euclideanMod(toRadians(-pitch) + PI, PI_2) - PI


def fromNotchVelocity(vel):
    return Vec3(vel.x * FROM_NOTCH_VEL, vel.y * FROM_NOTCH_VEL, vel.z * FROM_NOTCH_VEL)


def toNotchianYaw(yaw):
    return toDegrees(PI - yaw)


def toNotchianPitch(pitch):
    return toDegrees(-pitch)


def fromNotchianYawByte(yaw):
    return fromNotchianYaw(yaw * FROM_NOTCH_BYTE)


def fromNotchianPitchByte(pitch):
    return fromNotchianPitch(pitch * FROM_NOTCH_BYTE)
