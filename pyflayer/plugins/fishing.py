# Ported from mineflayer/lib/plugins/fishing.js
from pyflayer.promise_utils import createDoneTask, createTask
from pyflayer.vec3 import Vec3


def inject(bot, options=None):
    bobberId = 90
    # Before 1.14 the bobber entity kept changing name at each version (but the id stayed
    # 90). 1.14 changes the id, but hopefully we can stick with the name: fishing_bobber
    # (the alternative would be to rename it in every version of mcData).
    if bot.supportFeature('fishingBobberCorrectlyNamed'):
        bobberId = bot.registry.entitiesByName['fishing_bobber']['id']

    state = {'fishingTask': createDoneTask(), 'lastBobber': None}

    def _on_spawn_entity(packet, *_):
        if packet['type'] == bobberId and not state['fishingTask'].done and not state['lastBobber']:
            state['lastBobber'] = bot.entities.get(packet['entityId'])
    bot._client.on('spawn_entity', _on_spawn_entity)

    def _on_world_particles(packet, *_):
        if not state['lastBobber'] or state['fishingTask'].done:
            return

        pos = state['lastBobber'].position

        if bot.registry.supportFeature('updatedParticlesPacket'):
            particle = packet['particle']
            bobberCondition = (particle['type'] in ('fishing', 'bubble') and packet['amount'] == 6
                              and pos.distanceTo(Vec3(packet['x'], pos.y, packet['z'])) <= 1.23)
        else:
            # This "(particles.fishing ?? particles.bubble).id" condition doesn't make sense
            # (these are both valid types) -- kept as-is to match upstream.
            fishingOrBubble = bot.registry.particlesByName.get('fishing') or bot.registry.particlesByName.get('bubble')
            bobberCondition = (packet['particleId'] == fishingOrBubble['id'] and packet['particles'] == 6
                              and pos.distanceTo(Vec3(packet['x'], pos.y, packet['z'])) <= 1.23)

        if bobberCondition:
            bot.activateItem()
            state['lastBobber'] = None
            state['fishingTask'].finish(None)
    bot._client.on('world_particles', _on_world_particles)

    def _on_entity_destroy(packet, *_):
        if not state['lastBobber']:
            return
        if any(id == state['lastBobber'].id for id in packet['entityIds']):
            state['lastBobber'] = None
            state['fishingTask'].cancel(Exception('Fishing cancelled'))
    bot._client.on('entity_destroy', _on_entity_destroy)

    async def fish():
        if not state['fishingTask'].done:
            state['fishingTask'].cancel(Exception('Fishing cancelled due to calling bot.fish() again'))

        state['fishingTask'] = createTask()
        bot.activateItem()
        await state['fishingTask'].promise
    bot.fish = fish
