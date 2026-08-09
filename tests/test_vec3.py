# Smoke tests for pyflayer.vec3 (port of npm vec3).
from pyflayer.vec3 import Vec3, v


def test_arithmetic():
    a = Vec3(1, 2, 3)
    b = Vec3(4, 5, 6)
    assert a.plus(b) == Vec3(5, 7, 9)
    assert b.minus(a) == Vec3(3, 3, 3)
    # Python operator sugar (no JS counterpart)
    assert (a + b) == Vec3(5, 7, 9)
    assert (b - a) == Vec3(3, 3, 3)
    assert a * 2 == Vec3(2, 4, 6)
    assert -a == Vec3(-1, -2, -3)


def test_floored_and_offset():
    p = Vec3(1.7, -0.5, 3.2)
    assert p.floored() == Vec3(1, -1, 3)
    assert p.offset(1, 1, 1) == Vec3(2.7, 0.5, 4.2)


def test_distance():
    assert Vec3(0, 3, 4).distanceTo(Vec3(0, 0, 0)) == 5


def test_v_helper():
    assert v(1, 2, 3) == Vec3(1, 2, 3)
