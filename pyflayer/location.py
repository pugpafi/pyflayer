# Ported from mineflayer/lib/location.js
import math as _math

from pyflayer.vec3 import Vec3

CHUNK_SIZE = Vec3(16, 16, 16)


class Location:
    def __init__(self, absoluteVector):
        self.floored = absoluteVector.floored()
        self.blockPoint = self.floored.modulus(CHUNK_SIZE)
        self.chunkCorner = self.floored.minus(self.blockPoint)
        self.blockIndex = (self.blockPoint.x +
                           CHUNK_SIZE.x * self.blockPoint.z +
                           CHUNK_SIZE.x * CHUNK_SIZE.z * self.blockPoint.y)
        self.biomeBlockIndex = self.blockPoint.x + CHUNK_SIZE.x * self.blockPoint.z
        self.chunkYIndex = _math.floor(absoluteVector.y / 16)
