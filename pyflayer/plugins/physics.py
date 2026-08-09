# Ported from mineflayer/lib/plugins/physics.js
import math
import time
import warnings

from pyflayer import conversions as conv
from pyflayer import math as pmath
from pyflayer.events import clearInterval, clearTimeout, setInterval, setTimeout
from pyflayer.prismarine.physics import Physics, PlayerState
from pyflayer.promise_utils import createDoneTask, createTask
from pyflayer.protocol import states as _protocol_states
from pyflayer.vec3 import Vec3

PI = math.pi
PI_2 = math.pi * 2
PHYSICS_INTERVAL_MS = 50
PHYSICS_TIMESTEP = PHYSICS_INTERVAL_MS / 1000  # 0.05


def _fround(value):
    import struct
    return struct.unpack('f', struct.pack('f', value))[0]


def _now_ms():
    return time.perf_counter() * 1000


def inject(bot, options=None):
    options = options or {}
    physicsEnabled = options.get('physicsEnabled')
    maxCatchupTicks = options.get('maxCatchupTicks')

    PHYSICS_CATCHUP_TICKS = 4 if maxCatchupTicks is None else maxCatchupTicks

    class _World:
        def getBlock(self, pos):
            return bot.blockAt(pos, False)
    world = _World()
    physics = Physics(bot.registry, world)

    positionUpdateSentEveryTick = bot.supportFeature('positionUpdateSentEveryTick')
    # 1.21.2+ clients end every client tick with an (empty) tick_end packet,
    # and announce once with player_loaded that they are ready to be
    # simulated. The server counts tick_end packets and, per the protocol,
    # "skips ticking the player entity until the tick on which
    # [player_loaded] is sent". mineflayer implements neither.
    sendsTickEnd = bot.registry.version.isNewerOrEqualTo('1.21.2')
    playerLoadedSent = [False]

    bot.jumpQueued = False
    bot.jumpTicks = 0  # autojump cooldown

    controlState = {
        'forward': False, 'back': False, 'left': False, 'right': False,
        'jump': False, 'sprint': False, 'sneak': False,
    }
    state = {
        'lastSentYaw': None, 'lastSentPitch': None, 'doPhysicsTimer': None,
        'lastPhysicsFrameTime': None, 'shouldUsePhysics': False, 'deadTicks': 21,
        'timeAccumulator': 0, 'respawnTimer': 0,
    }
    bot.physicsEnabled = True if physicsEnabled is None else physicsEnabled

    lastSent = {
        'x': 0, 'y': 0, 'z': 0, 'yaw': 0, 'pitch': 0, 'onGround': False, 'time': 0,
        'flags': {'onGround': False, 'hasHorizontalCollision': False},
    }

    def deltaYaw(yaw1, yaw2):
        dYaw = (yaw1 - yaw2) % PI_2
        if dYaw < -PI:
            dYaw += PI_2
        elif dYaw > PI:
            dYaw -= PI_2
        return dYaw

    def isEntityRemoved():
        # returns True if bot should NOT send position packets
        if getattr(bot, 'isAlive', None) is True:
            state['deadTicks'] = 0
        if getattr(bot, 'isAlive', None) is False and state['deadTicks'] <= 20:
            state['deadTicks'] += 1
        return state['deadTicks'] >= 20

    def sendPacketPosition(position, onGround):
        if not (math.isfinite(position.x) and math.isfinite(position.y) and math.isfinite(position.z)):
            return
        oldPos = Vec3(lastSent['x'], lastSent['y'], lastSent['z'])
        lastSent['x'], lastSent['y'], lastSent['z'] = position.x, position.y, position.z
        lastSent['onGround'] = onGround
        lastSent['flags'] = {
            'onGround': onGround,
            'hasHorizontalCollision': bool(bot.entity.isCollidedHorizontally),
        }  # 1.21.3+
        bot._client.write('position', lastSent)
        bot.emit('move', oldPos)

    def sendPacketLook(yaw, pitch, onGround):
        oldPos = Vec3(lastSent['x'], lastSent['y'], lastSent['z'])
        lastSent['yaw'], lastSent['pitch'] = yaw, pitch
        lastSent['onGround'] = onGround
        lastSent['flags'] = {
            'onGround': onGround,
            'hasHorizontalCollision': bool(bot.entity.isCollidedHorizontally),
        }
        bot._client.write('look', lastSent)
        bot.emit('move', oldPos)

    def sendPacketPositionAndLook(position, yaw, pitch, onGround):
        if not (math.isfinite(position.x) and math.isfinite(position.y) and math.isfinite(position.z)):
            return
        oldPos = Vec3(lastSent['x'], lastSent['y'], lastSent['z'])
        lastSent['x'], lastSent['y'], lastSent['z'] = position.x, position.y, position.z
        lastSent['yaw'], lastSent['pitch'] = yaw, pitch
        lastSent['onGround'] = onGround
        lastSent['flags'] = {
            'onGround': onGround,
            'hasHorizontalCollision': bool(bot.entity.isCollidedHorizontally),
        }
        bot._client.write('position_look', lastSent)
        bot.emit('move', oldPos)

    def updatePosition(now):
        # A server can move the client back into CONFIGURATION state mid-game
        # (1.20.2+ seamless server/subserver switches, e.g. re-negotiating
        # resource packs before transferring worlds) - position/look/flying
        # are PLAY-only packets and fail to serialize while that's happening.
        # Just skip sending until PLAY resumes rather than spam write errors.
        if bot._client.state != _protocol_states.PLAY:
            return
        # Only send updates for 20 ticks after death
        if isEntityRemoved():
            return
        if not math.isfinite(bot.entity.position.x):
            return  # invalid coordinates (NaN after death)

        # Increment yaw in baby steps so notchian clients (not the server) can keep up.
        dYaw = deltaYaw(bot.entity.yaw, state['lastSentYaw'])
        dPitch = bot.entity.pitch - (state['lastSentPitch'] or 0)

        # Vanilla doesn't clamp yaw, so we don't want to do it either
        maxDeltaYaw = PHYSICS_TIMESTEP * physics['yawSpeed']
        maxDeltaPitch = PHYSICS_TIMESTEP * physics['pitchSpeed']
        state['lastSentYaw'] += pmath.clamp(-maxDeltaYaw, dYaw, maxDeltaYaw)
        state['lastSentPitch'] += pmath.clamp(-maxDeltaPitch, dPitch, maxDeltaPitch)

        yaw = _fround(conv.toNotchianYaw(state['lastSentYaw']))
        pitch = _fround(conv.toNotchianPitch(state['lastSentPitch']))
        position = bot.entity.position
        onGround = bot.entity.onGround

        positionUpdated = (lastSent['x'] != position.x or lastSent['y'] != position.y
                          or lastSent['z'] != position.z
                          # Send a position update every second even if nothing else changed.
                          # Round to the nearest 50ms (PHYSICS_INTERVAL_MS) and check if 1s passed.
                          or (round((now - lastSent['time']) / PHYSICS_INTERVAL_MS) * PHYSICS_INTERVAL_MS) >= 1000)
        lookUpdated = lastSent['yaw'] != yaw or lastSent['pitch'] != pitch

        if positionUpdated and lookUpdated:
            sendPacketPositionAndLook(position, yaw, pitch, onGround)
            lastSent['time'] = now
        elif positionUpdated:
            sendPacketPosition(position, onGround)
            lastSent['time'] = now
        elif lookUpdated:
            sendPacketLook(yaw, pitch, onGround)
        elif positionUpdateSentEveryTick or onGround != lastSent['onGround']:
            # For versions < 1.12, one player packet must be sent every tick for the
            # server to update health correctly. For >= 1.12, onGround !=
            # lastSent.onGround should be used, but it never triggers outside login.
            bot._client.write('flying', {
                'onGround': bot.entity.onGround,
                'flags': {
                    'onGround': bot.entity.onGround,
                    'hasHorizontalCollision': bool(bot.entity.isCollidedHorizontally),
                },
            })

        lastSent['onGround'] = bot.entity.onGround  # onGround is always set


    def tickPhysics(now):
        if not getattr(bot.entity, 'position', None) or not math.isfinite(bot.entity.position.x):
            return  # entity not ready
        if bot.blockAt(bot.entity.position) is None:
            return  # chunk unloaded
        if bot.physicsEnabled and state['shouldUsePhysics']:
            physics['simulatePlayer'](PlayerState(bot, controlState), world).apply(bot)
            bot.emit('physicsTick')
            bot.emit('physicTick')  # Deprecated, kept for old plugins
        if state['shouldUsePhysics']:
            updatePosition(now)
        if sendsTickEnd and bot._client.state == _protocol_states.PLAY:
            bot._client.write('tick_end', {})



    def doPhysics():
        now = _now_ms()
        deltaSeconds = (now - state['lastPhysicsFrameTime']) / 1000
        state['lastPhysicsFrameTime'] = now

        state['timeAccumulator'] += deltaSeconds
        # Keep enough accumulated time to smooth late callbacks, but cap both the
        # backlog and catch-up rate to avoid bursts after a stalled event loop.
        maxAccumulator = 0.25
        if state['timeAccumulator'] > maxAccumulator:
            state['timeAccumulator'] = maxAccumulator
        catchupTicks = 0
        maxCatchup = min(2, PHYSICS_CATCHUP_TICKS)
        while state['timeAccumulator'] >= PHYSICS_TIMESTEP:
            tickPhysics(now)
            state['timeAccumulator'] -= PHYSICS_TIMESTEP
            catchupTicks += 1
            if catchupTicks >= maxCatchup:
                break

    def _on_new_listener(name, *_):
        if name == 'physicTick':
            warnings.warn(
                'physicTick is deprecated; use physicsTick instead',
                DeprecationWarning,
                stacklevel=2,
            )
    bot.on('newListener', _on_new_listener)

    def cleanup():
        if state['doPhysicsTimer'] is not None:
            clearInterval(state['doPhysicsTimer'])
        state['doPhysicsTimer'] = None

    bot.physics = physics

    def _getEffectLevel(effectName, effects):
        effectDescriptor = (bot.registry.effectsByName or {}).get(effectName)
        if not effectDescriptor:
            return 0
        effectInfo = (effects or {}).get(effectDescriptor['id'])
        if not effectInfo:
            return 0
        return effectInfo['amplifier'] + 1

    async def elytraFly():
        if bot.entity.elytraFlying:
            raise Exception('Already elytra flying')
        elif bot.entity.onGround:
            raise Exception('Unable to fly from ground')
        elif bot.entity.isInWater:
            raise Exception('Unable to elytra fly while in water')

        if _getEffectLevel('Levitation', bot.entity.effects) > 0:
            raise Exception('Unable to elytra fly with levitation effect')

        torsoSlot = bot.getEquipmentDestSlot('torso')
        item = bot.inventory.slots[torsoSlot]
        if item is None or item.name != 'elytra':
            raise Exception('Elytra must be equip to start flying')
        bot._client.write('entity_action', {
            'entityId': bot.entity.id,
            'actionId': 'start_elytra_flying' if bot.supportFeature('entityActionUsesStringMapper') else 8,
            'jumpBoost': 0,
        })
    bot.elytraFly = elytraFly

    def _sendPlayerInput():
        # player_input is PLAY-only; a server can drop us back into
        # CONFIGURATION mid-session (lobby kick / subserver switch) and
        # writing it there fails to serialize
        if bot._client.state != _protocol_states.PLAY:
            return
        # Vanilla sends the FULL key state (protocol: "the flags correspond
        # directly to the states of their corresponding keys"). mineflayer
        # only sends the sneak bit because that is all it ever needed - it
        # does not implement the 1.21.2+ client packets at all.
        bot._client.write('player_input', {'inputs': {
            'forward': controlState['forward'],
            'backward': controlState['back'],
            'left': controlState['left'],
            'right': controlState['right'],
            'jump': controlState['jump'],
            'shift': controlState['sneak'],
            'sprint': controlState['sprint'],
        }})

    def setControlState(control, val):
        assert control in controlState, f'invalid control: {control}'
        assert isinstance(val, bool), f'invalid state: {val}'
        if controlState[control] == val:
            return
        controlState[control] = val
        if bot.supportFeature('newPlayerInputPacket'):
            _sendPlayerInput()
        if control == 'jump' and val:
            bot.jumpQueued = True
        elif control == 'sprint':
            bot._client.write('entity_action', {
                'entityId': bot.entity.id,
                'actionId': (('start_sprinting' if val else 'stop_sprinting')
                            if bot.supportFeature('entityActionUsesStringMapper') else (3 if val else 4)),
                'jumpBoost': 0,
            })
        elif control == 'sneak' and not bot.supportFeature('newPlayerInputPacket'):
            bot._client.write('entity_action', {
                'entityId': bot.entity.id, 'actionId': 0 if val else 1, 'jumpBoost': 0,
            })
    bot.setControlState = setControlState

    def getControlState(control):
        assert control in controlState, f'invalid control: {control}'
        return controlState[control]
    bot.getControlState = getControlState

    def clearControlStates():
        for control in controlState:
            bot.setControlState(control, False)
    bot.clearControlStates = clearControlStates

    class _ControlStateProxy:
        def __getattr__(self, control):
            if control in controlState:
                return controlState[control]
            raise AttributeError(control)

        def __setattr__(self, control, val):
            if control in controlState:
                bot.setControlState(control, val)
            else:
                super().__setattr__(control, val)
    bot.controlState = _ControlStateProxy()

    lookingTaskBox = {'task': createDoneTask()}

    def _on_move(*_):
        task = lookingTaskBox['task']
        if not task.done and abs(deltaYaw(bot.entity.yaw, state['lastSentYaw'])) < 0.001:
            task.finish(None)
    bot.on('move', _on_move)

    def _on_explosion(explosion, *_):
        # TODO: emit an explosion event with more info
        if bot.physicsEnabled and bot.game.get('gameMode') != 'creative':
            knockback = explosion.get('playerKnockback')
            if knockback:  # 1.21.3+ -- fixes issue #3635
                bot.entity.velocity.x += knockback['x']
                bot.entity.velocity.y += knockback['y']
                bot.entity.velocity.z += knockback['z']
            if 'playerMotionX' in explosion:
                bot.entity.velocity.x += explosion['playerMotionX']
                bot.entity.velocity.y += explosion['playerMotionY']
                bot.entity.velocity.z += explosion['playerMotionZ']
    bot._client.on('explosion', _on_explosion)

    async def look(yaw, pitch, force=False):
        task = lookingTaskBox['task']
        if not task.done:
            task.finish(None)  # finish the previous one
        task = createTask()
        lookingTaskBox['task'] = task

        # bypass certain anticheat checks that detect sensitivity by calculating the gcd
        # of how much the mouse moves each tick
        sensitivity = conv.fromNotchianPitch(0.15)  # equal to 100% sensitivity in vanilla
        yawChange = round((yaw - bot.entity.yaw) / sensitivity) * sensitivity
        pitchChange = round((pitch - bot.entity.pitch) / sensitivity) * sensitivity

        if yawChange == 0 and pitchChange == 0:
            return

        bot.entity.yaw += yawChange
        bot.entity.pitch += pitchChange

        if force:
            state['lastSentYaw'] = yaw
            state['lastSentPitch'] = pitch
            return

        await task.promise
    bot.look = look

    async def lookAt(point, force=False):
        delta = point.minus(bot.entity.position.offset(0, bot.entity.eyeHeight, 0))
        yaw = math.atan2(-delta.x, -delta.z)
        groundDistance = math.sqrt(delta.x * delta.x + delta.z * delta.z)
        pitch = math.atan2(delta.y, groundDistance)
        await bot.look(yaw, pitch, force)
    bot.lookAt = lookAt

    # 1.21.3+
    def _on_player_rotation(packet, *_):
        bot.entity.yaw = conv.fromNotchianYaw(packet['yaw'])
        bot.entity.pitch = conv.fromNotchianPitch(packet['pitch'])
    bot._client.on('player_rotation', _on_player_rotation)

    # player position and look (clientbound)
    def _on_position(packet, *_):
        vel = bot.entity.velocity
        pos = bot.entity.position
        flags = packet['flags']

        # Note: 1.20.5+ uses a bitflags object, older versions use a bitmask number
        if isinstance(flags, dict):
            vel.set(vel.x if flags.get('x') else 0, vel.y if flags.get('y') else 0, vel.z if flags.get('z') else 0)
            pos.set(pos.x + packet['x'] if flags.get('x') else packet['x'],
                   pos.y + packet['y'] if flags.get('y') else packet['y'],
                   pos.z + packet['z'] if flags.get('z') else packet['z'])
            newYaw = (conv.toNotchianYaw(bot.entity.yaw) if flags.get('yaw') else 0) + packet['yaw']
            newPitch = (conv.toNotchianPitch(bot.entity.pitch) if flags.get('pitch') else 0) + packet['pitch']
        else:
            vel.set(vel.x if flags & 1 else 0, vel.y if flags & 2 else 0, vel.z if flags & 4 else 0)
            pos.set(pos.x + packet['x'] if flags & 1 else packet['x'],
                   pos.y + packet['y'] if flags & 2 else packet['y'],
                   pos.z + packet['z'] if flags & 4 else packet['z'])
            newYaw = (conv.toNotchianYaw(bot.entity.yaw) if flags & 8 else 0) + packet['yaw']
            newPitch = (conv.toNotchianPitch(bot.entity.pitch) if flags & 16 else 0) + packet['pitch']

        bot.entity.yaw = conv.fromNotchianYaw(newYaw)
        bot.entity.pitch = conv.fromNotchianPitch(newPitch)
        bot.entity.onGround = False

        if bot.supportFeature('teleportUsesOwnPacket'):
            bot._client.write('teleport_confirm', {'teleportId': packet['teleportId']})

        # After death/respawn, delay the forced position_look response. Sending it
        # immediately causes "Invalid move player packet" kicks on older servers, but the
        # server needs it to complete the respawn.
        if state['respawnTimer'] > 0 and time.time() * 1000 - state['respawnTimer'] < 2000:
            state['respawnTimer'] = 0  # only delay once
            delayedPos = pos.clone()
            delayedYaw = newYaw
            delayedPitch = newPitch
            delayedOnGround = bot.entity.onGround

            def _delayed():
                sendPacketPositionAndLook(delayedPos, delayedYaw, delayedPitch, delayedOnGround)
                state['shouldUsePhysics'] = True
                bot.jumpTicks = 0
                state['lastSentYaw'] = bot.entity.yaw
                state['lastSentPitch'] = bot.entity.pitch
                bot.emit('forcedMove')
            setTimeout(_delayed, 1500)
            return

        sendPacketPositionAndLook(pos, newYaw, newPitch, bot.entity.onGround)

        state['shouldUsePhysics'] = True
        bot.jumpTicks = 0
        state['lastSentYaw'] = bot.entity.yaw
        state['lastSentPitch'] = bot.entity.pitch

        if sendsTickEnd and not playerLoadedSent[0]:
            # we know where we are and are about to start ticking: tell the
            # server to begin simulating us
            playerLoadedSent[0] = True
            bot._client.write('player_loaded', {})

        bot.emit('forcedMove')
    bot._client.on('position', _on_position)

    async def waitForTicks(ticks):
        import asyncio
        if ticks <= 0:
            return
        future = asyncio.get_event_loop().create_future()
        remaining = [ticks]

        def on_timeout():
            bot.removeListener('physicsTick', tickListener)
            if not future.done():
                future.set_exception(Exception(f'Timeout waiting for {ticks} ticks after {ticks * 50 + 5000}ms'))
        # 50ms per tick + 5s buffer
        timeout = setTimeout(on_timeout, ticks * 50 + 5000)

        def tickListener(*_):
            remaining[0] -= 1
            if remaining[0] == 0:
                clearTimeout(timeout)
                bot.removeListener('physicsTick', tickListener)
                if not future.done():
                    future.set_result(None)
        bot.on('physicsTick', tickListener)
        await future
    bot.waitForTicks = waitForTicks

    def _on_mount(*_):
        state['shouldUsePhysics'] = False
    bot.on('mount', _on_mount)

    def _on_death(*_):
        state['shouldUsePhysics'] = False
        state['respawnTimer'] = time.time() * 1000
    bot.on('death', _on_death)

    def _on_respawn(*_):
        state['shouldUsePhysics'] = False
        playerLoadedSent[0] = False   # the new world must be announced again
    bot.on('respawn', _on_respawn)

    def _on_login(*_):
        state['shouldUsePhysics'] = False
        if state['doPhysicsTimer'] is None:
            state['lastPhysicsFrameTime'] = _now_ms()
            state['doPhysicsTimer'] = setInterval(doPhysics, PHYSICS_INTERVAL_MS)
    bot.on('login', _on_login)

    bot.on('end', lambda *_: cleanup())
