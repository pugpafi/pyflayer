import math
from types import SimpleNamespace

import pytest

from pyflayer.prismarine.physics import Physics
from pyflayer.registry import load_registry
from pyflayer.vec3 import Vec3


class _Block:
    def __init__(self, type_, position, shapes, *, waterlogged=False, metadata=0):
        self.type = type_
        self.position = Vec3(*position)
        self.shapes = shapes
        self.isWaterlogged = waterlogged
        self.metadata = metadata
        self.boundingBox = 'block' if shapes else 'empty'


class _World:
    def __init__(self, blocks):
        self.blocks = blocks

    def getBlock(self, pos):
        key = (math.floor(pos.x), math.floor(pos.y), math.floor(pos.z))
        return self.blocks.get(key)


def _block(registry, name, position, shapes, **kwargs):
    return _Block(registry.blocksByName[name]['id'], position, shapes, **kwargs)


def _state(pos, vel, *, on_ground=True, sneak=False, height=1.8):
    control = {
        'forward': False,
        'back': False,
        'left': False,
        'right': False,
        'jump': False,
        'sprint': False,
        'sneak': sneak,
    }
    return SimpleNamespace(
        pos=Vec3(*pos),
        vel=Vec3(*vel),
        onGround=on_ground,
        isInWater=False,
        isInLava=False,
        isInWeb=False,
        isCollidedHorizontally=False,
        isCollidedVertically=False,
        elytraFlying=False,
        jumpTicks=0,
        jumpQueued=False,
        fireworkRocketDuration=0,
        attributes={},
        yaw=0,
        pitch=0,
        control=control,
        jumpBoost=0,
        dolphinsGrace=0,
        slowFalling=0,
        levitation=0,
        depthStrider=0,
        elytraEquipped=False,
        height=height,
    )


@pytest.fixture(scope='module')
def registry():
    return load_registry('1.21.11')


FULL = [[0, 0, 0, 1, 1, 1]]
BOTTOM_SLAB = [[0, 0, 0, 1, 0.5, 1]]
TOP_SLAB = [[0, 0.5, 0, 1, 1, 1]]
CARPET = [[0, 0, 0, 1, 0.0625, 1]]


def test_walks_up_half_block_slab_transition(registry):
    world = _World({
        (0, 0, 0): _block(registry, 'stone_slab', (0, 0, 0), BOTTOM_SLAB),
        (1, 0, 0): _block(registry, 'stone', (1, 0, 0), FULL),
    })
    state = _state((0.5, 0.5, 0.5), (0.4, -0.08, 0))

    Physics(registry, world)['simulatePlayer'](state, world)

    assert state.pos.x == pytest.approx(0.9)
    assert state.pos.y == pytest.approx(1.0)
    assert state.onGround
    assert not state.isCollidedHorizontally


def test_step_height_attribute_can_disable_slab_step(registry):
    world = _World({
        (0, 0, 0): _block(registry, 'stone_slab', (0, 0, 0), BOTTOM_SLAB),
        (1, 0, 0): _block(registry, 'stone', (1, 0, 0), FULL),
    })
    state = _state((0.5, 0.5, 0.5), (0.4, -0.08, 0))
    resource = registry.attributesByName['stepHeight']['resource']
    state.attributes[resource] = {'value': 0.0, 'modifiers': []}

    Physics(registry, world)['simulatePlayer'](state, world)

    assert state.pos.x == pytest.approx(0.7)
    assert state.pos.y == pytest.approx(0.5)
    assert state.isCollidedHorizontally


def test_sneak_edge_probe_uses_surface_height_not_cell_presence(registry):
    world = _World({
        (0, 0, 0): _block(registry, 'stone', (0, 0, 0), FULL),
        # This is in the scanned cell but is too far below the feet to support
        # vanilla crouch edge protection.
        (1, 0, 0): _block(registry, 'white_carpet', (1, 0, 0), CARPET),
    })
    state = _state((0.5, 1.0, 0.5), (0.8, -0.08, 0), sneak=True, height=1.5)

    Physics(registry, world)['simulatePlayer'](state, world)

    assert state.pos.x == pytest.approx(1.25)


def test_sneaking_allows_half_block_drop_onto_bottom_slab(registry):
    world = _World({
        (0, 0, 0): _block(registry, 'stone', (0, 0, 0), FULL),
        (1, 0, 0): _block(registry, 'stone_slab', (1, 0, 0), BOTTOM_SLAB),
    })
    state = _state((0.5, 1.0, 0.5), (0.8, -0.08, 0), sneak=True, height=1.5)

    Physics(registry, world)['simulatePlayer'](state, world)

    assert state.pos.x == pytest.approx(1.3)


def test_standing_above_waterlogged_bottom_slab_is_not_in_water(registry):
    world = _World({
        (0, 0, 0): _block(
            registry,
            'stone_slab',
            (0, 0, 0),
            BOTTOM_SLAB,
            waterlogged=True,
        ),
    })
    state = _state((0.5, 0.5, 0.5), (0, 0, 0))

    Physics(registry, world)['simulatePlayer'](state, world)

    assert not state.isInWater


def test_crouch_height_fits_below_top_slab_and_does_not_expand_into_it(registry):
    world = _World({
        (0, 0, 0): _block(registry, 'stone', (0, 0, 0), FULL),
        (0, 2, 0): _block(registry, 'stone_slab', (0, 2, 0), TOP_SLAB),
    })
    physics = Physics(registry, world)
    state = _state((0.5, 1.0, 0.5), (0, -0.08, 0), sneak=True)

    physics['simulatePlayer'](state, world)
    assert state.height == 1.5

    state.control['sneak'] = False
    physics['simulatePlayer'](state, world)
    assert state.height == 1.5


def test_121_applies_soul_sand_velocity_on_top(registry):
    world = _World({
        (0, 0, 0): _block(registry, 'soul_sand', (0, 0, 0), FULL),
    })
    state = _state((0.5, 1.0, 0.5), (0.2, -0.08, 0))

    Physics(registry, world)['simulatePlayer'](state, world)

    assert state.vel.x == pytest.approx(0.2 * 0.4 * 0.546)


def test_121_registry_includes_movement_effects(registry):
    assert registry.effectsByName['JumpBoost']['id'] == 7
    assert registry.effectsByName['Levitation']['id'] == 24
    assert registry.effectsByName['SlowFalling']['id'] == 27
    assert registry.effectsByName['DolphinsGrace']['id'] == 29
