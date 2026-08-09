# Ported from mineflayer/lib/math.js

def clamp(mn, x, mx):
    return max(mn, min(x, mx))


def euclideanMod(numerator, denominator):
    result = numerator % denominator
    # Python's % already returns a result with the sign of the denominator,
    # matching the JS euclideanMod intent for positive denominators.
    return result + denominator if result < 0 else result
