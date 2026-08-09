# Ported from mineflayer/lib/plugins/entities.js
import base64
import json as _json
import random
import re

from pyflayer import conversions as conv
from pyflayer.prismarine import mojangson
from pyflayer.vec3 import Vec3

# These values are only accurate for versions 1.14 and above (crouch hitbox changes)
# Todo: hitbox sizes for sleeping, swimming/crawling, and flying with elytra
PLAYER_HEIGHT = 1.8
CROUCH_HEIGHT = 1.5
PLAYER_WIDTH = 0.6
PLAYER_EYEHEIGHT = 1.62
CROUCH_EYEHEIGHT = 1.27

_animationEvents = {
    0: 'entitySwingArm',
    1: 'entityHurt',
    2: 'entityWake',
    3: 'entityEat',
    4: 'entityCriticalEffect',
    5: 'entityMagicCriticalEffect',
}

_entityStatusEvents = {
    2: 'entityHurt',
    3: 'entityDead',
    6: 'entityTaming',
    7: 'entityTamed',
    8: 'entityShakingOffWater',
    10: 'entityEatingGrass',
    55: 'entityHandSwap',
}


def inject(bot, options=None):
    from pyflayer.prismarine import chat as chat_mod
    from pyflayer.prismarine import entity as entity_mod
    from pyflayer.prismarine import item as item_mod

    mobs = bot.registry.mobs
    Entity = entity_mod.loader(bot.version)
    Item = item_mod.loader(bot.registry)
    ChatMessage = chat_mod.loader(bot.registry)

    # ONLY 1.17 has this destroy_entity packet which is the same thing as entity_destroy
    # packet except the entity is singular. 1.17.1 reverted this change so this is just a
    # simpler fix.
    def _on_destroy_entity(packet, *_):
        bot._client.emit('entity_destroy', {'entityIds': [packet['entityId']]})
    bot._client.on('destroy_entity', _on_destroy_entity)

    def findPlayer(filter=None):
        def filterFn(entity):
            if entity.type != 'player':
                return False
            if filter is None:
                return True
            if isinstance(filter, re.Pattern):
                return filter.search(entity.username) is not None
            elif callable(filter):
                return filter(entity)
            elif isinstance(filter, str):
                return entity.username.lower() == filter.lower()
            return False

        resultSet = [e for e in bot.entities.values() if filterFn(e)]

        if isinstance(filter, str):
            if len(resultSet) == 0:
                return None
            elif len(resultSet) == 1:
                return resultSet[0]
            return resultSet
        return resultSet
    bot.findPlayer = bot.findPlayers = findPlayer

    bot.players = {}
    bot.uuidToUsername = {}
    bot.entities = {}

    def _playerFromUUID(uuid):
        return next((p for p in bot.players.values() if p.get('uuid') == uuid), None)
    bot._playerFromUUID = _playerFromUUID

    def nearestEntity(match=None):
        if match is None:
            def match(entity):
                return True
        best = None
        bestDistance = float('inf')
        for entity in list(bot.entities.values()):
            if entity is bot.entity or not match(entity):
                continue
            dist = bot.entity.position.distanceSquared(entity.position)
            if dist < bestDistance:
                best = entity
                bestDistance = dist
        return best
    bot.nearestEntity = nearestEntity

    def fetchEntity(id):
        if id not in bot.entities:
            bot.entities[id] = Entity(id)
        return bot.entities[id]

    # Reset list of players and entities on login
    def _on_login(packet, *_):
        bot.players = {}
        bot.uuidToUsername = {}
        bot.entities = {}
        bot.entity = fetchEntity(packet['entityId'])
        bot.username = bot._client.username
        bot.entity.username = bot._client.username
        bot.entity.type = 'player'
        bot.entity.name = 'player'
        bot.entity.height = PLAYER_HEIGHT
        bot.entity.width = PLAYER_WIDTH
        bot.entity.eyeHeight = PLAYER_EYEHEIGHT
    bot._client.on('login', _on_login)

    def _on_entity_equipment(packet, *_):
        entity = fetchEntity(packet['entityId'])
        if packet.get('equipments') is not None:
            for equipment in packet['equipments']:
                entity.setEquipment(equipment['slot'],
                                    Item.fromNotch(equipment['item']) if equipment.get('item') else None)
        else:
            entity.setEquipment(packet['slot'], Item.fromNotch(packet['item']) if packet.get('item') else None)
        bot.emit('entityEquip', entity)
    bot._client.on('entity_equipment', _on_entity_equipment)

    def _on_bed(packet, *_):
        entity = fetchEntity(packet['entityId'])
        loc = packet['location']
        entity.position.set(loc['x'], loc['y'], loc['z'])
        bot.emit('entitySleep', entity)
    bot._client.on('bed', _on_bed)

    def _on_animation(packet, *_):
        entity = fetchEntity(packet['entityId'])
        eventName = _animationEvents.get(packet['animation'])
        if eventName:
            bot.emit(eventName, entity)
    bot._client.on('animation', _on_animation)

    def _on_crouch(entity, *_):
        entity.eyeHeight = CROUCH_EYEHEIGHT
        entity.height = CROUCH_HEIGHT
    bot.on('entityCrouch', _on_crouch)

    def _on_uncrouch(entity, *_):
        entity.eyeHeight = PLAYER_EYEHEIGHT
        entity.height = PLAYER_HEIGHT
    bot.on('entityUncrouch', _on_uncrouch)

    def _on_collect(packet, *_):
        collector = fetchEntity(packet['collectorEntityId'])
        collected = fetchEntity(packet['collectedEntityId'])
        bot.emit('playerCollect', collector, collected)
    bot._client.on('collect', _on_collect)

    # What is internalId?
    entityDataByInternalId = {e['internalId']: e for e in (bot.registry.entitiesArray or [])}

    def setEntityData(entity, type, entityData=None):
        entityData = entityData if entityData is not None else entityDataByInternalId.get(type)
        if entityData:
            entity.type = entityData.get('type') or 'object'
            entity.displayName = entityData.get('displayName')
            entity.entityType = entityData.get('id')
            entity.name = entityData.get('name')
            entity.kind = entityData.get('category')
            entity.height = entityData.get('height')
            entity.width = entityData.get('width')
        else:
            entity.type = 'other'
            entity.entityType = type
            entity.displayName = 'unknown'
            entity.name = 'unknown'
            entity.kind = 'unknown'

    def updateEntityPos(entity, pos):
        if bot.supportFeature('fixedPointPosition'):
            entity.position.set(pos['x'] / 32, pos['y'] / 32, pos['z'] / 32)
        elif bot.supportFeature('doublePosition'):
            entity.position.set(pos['x'], pos['y'], pos['z'])
        entity.yaw = conv.fromNotchianYawByte(pos['yaw'])
        entity.pitch = conv.fromNotchianPitchByte(pos['pitch'])

    def addNewPlayer(entityId, uuid, pos):
        entity = fetchEntity(entityId)
        entity.type = 'player'
        entity.name = 'player'
        entity.username = bot.uuidToUsername.get(uuid)
        entity.uuid = uuid
        updateEntityPos(entity, pos)
        entity.eyeHeight = PLAYER_EYEHEIGHT
        entity.height = PLAYER_HEIGHT
        entity.width = PLAYER_WIDTH
        player = bot.players.get(entity.username)
        if player is not None and not player.get('entity'):
            player['entity'] = entity
        return entity

    def addNewNonPlayer(entityId, uuid, entityType, pos):
        entity = fetchEntity(entityId)
        entityData = bot.registry.entities.get(entityType)
        setEntityData(entity, entityType, entityData)
        updateEntityPos(entity, pos)
        entity.uuid = uuid
        return entity

    def _on_named_entity_spawn(packet, *_):
        # in case player_info packet was not sent before named_entity_spawn: ignore (see #213)
        if packet.get('playerUUID') in bot.uuidToUsername:
            entity = addNewPlayer(packet['entityId'], packet['playerUUID'], packet)
            entity.dataBlobs = packet.get('data')  # not listed on any version
            entity.metadata = _parseMetadata(packet.get('metadata'), entity.metadata)  # 1.8
            bot.emit('entitySpawn', entity)
    bot._client.on('named_entity_spawn', _on_named_entity_spawn)

    # spawn object/vehicle on versions < 1.19, on versions > 1.19 handles all non-player
    # entities; on versions >= 1.20.2, this also handles player entities
    def _on_spawn_entity(packet, *_):
        entityData = entityDataByInternalId.get(packet['type'])
        if entityData and entityData.get('type') == 'player':
            entity = addNewPlayer(packet['entityId'], packet['objectUUID'], packet)
        else:
            entity = addNewNonPlayer(packet['entityId'], packet['objectUUID'], packet['type'], packet)
        bot.emit('entitySpawn', entity)
    bot._client.on('spawn_entity', _on_spawn_entity)

    # spawn_entity_experience_orb packet was removed in 1.21.5+; XP orbs are now handled
    # through the general spawn_entity packet
    def _on_spawn_xp_orb(packet, *_):
        entity = fetchEntity(packet['entityId'])
        entity.type = 'orb'
        entity.name = 'experience_orb'
        entity.width = 0.5
        entity.height = 0.5

        if bot.supportFeature('fixedPointPosition'):
            entity.position.set(packet['x'] / 32, packet['y'] / 32, packet['z'] / 32)
        elif bot.supportFeature('doublePosition'):
            entity.position.set(packet['x'], packet['y'], packet['z'])

        entity.count = packet.get('count')
        bot.emit('entitySpawn', entity)
    bot._client.on('spawn_entity_experience_orb', _on_spawn_xp_orb)

    # This packet is removed since 1.19 and merged into spawn_entity
    def _on_spawn_entity_living(packet, *_):
        entity = fetchEntity(packet['entityId'])
        entity.type = 'mob'
        entity.uuid = packet['entityUUID']
        entityData = mobs.get(packet['type']) if mobs else None
        setEntityData(entity, packet['type'], entityData)

        if bot.supportFeature('fixedPointPosition'):
            entity.position.set(packet['x'] / 32, packet['y'] / 32, packet['z'] / 32)
        elif bot.supportFeature('doublePosition'):
            entity.position.set(packet['x'], packet['y'], packet['z'])

        entity.yaw = conv.fromNotchianYawByte(packet['yaw'])
        entity.pitch = conv.fromNotchianPitchByte(packet['pitch'])
        entity.headPitch = conv.fromNotchianPitchByte(packet['headPitch'])
        v = packet['velocity']
        notchVel = Vec3(v['x'], v['y'], v['z'])
        entity.velocity.update(conv.fromNotchVelocity(notchVel))
        entity.metadata = _parseMetadata(packet.get('metadata'), entity.metadata)

        bot.emit('entitySpawn', entity)
    bot._client.on('spawn_entity_living', _on_spawn_entity_living)

    def _on_entity_velocity(packet, *_):
        entity = fetchEntity(packet['entityId'])
        v = packet['velocity']
        notchVel = Vec3(v['x'], v['y'], v['z'])
        entity.velocity.update(conv.fromNotchVelocity(notchVel))
    bot._client.on('entity_velocity', _on_entity_velocity)

    def _on_entity_destroy(packet, *_):
        for id in packet['entityIds']:
            entity = fetchEntity(id)
            bot.emit('entityGone', entity)
            entity.isValid = False
            if getattr(entity, 'username', None) and entity.username in bot.players:
                bot.players[entity.username]['entity'] = None
            bot.entities.pop(id, None)
    bot._client.on('entity_destroy', _on_entity_destroy)

    def _on_rel_entity_move(packet, *_):
        entity = fetchEntity(packet['entityId'])
        if bot.supportFeature('fixedPointDelta'):
            entity.position.translate(packet['dX'] / 32, packet['dY'] / 32, packet['dZ'] / 32)
        elif bot.supportFeature('fixedPointDelta128'):
            entity.position.translate(packet['dX'] / (128 * 32), packet['dY'] / (128 * 32),
                                      packet['dZ'] / (128 * 32))
        bot.emit('entityMoved', entity)
    bot._client.on('rel_entity_move', _on_rel_entity_move)

    def _on_entity_look(packet, *_):
        entity = fetchEntity(packet['entityId'])
        entity.yaw = conv.fromNotchianYawByte(packet['yaw'])
        entity.pitch = conv.fromNotchianPitchByte(packet['pitch'])
        bot.emit('entityMoved', entity)
    bot._client.on('entity_look', _on_entity_look)

    def _on_entity_move_look(packet, *_):
        entity = fetchEntity(packet['entityId'])
        if bot.supportFeature('fixedPointDelta'):
            entity.position.translate(packet['dX'] / 32, packet['dY'] / 32, packet['dZ'] / 32)
        elif bot.supportFeature('fixedPointDelta128'):
            entity.position.translate(packet['dX'] / (128 * 32), packet['dY'] / (128 * 32),
                                      packet['dZ'] / (128 * 32))
        entity.yaw = conv.fromNotchianYawByte(packet['yaw'])
        entity.pitch = conv.fromNotchianPitchByte(packet['pitch'])
        bot.emit('entityMoved', entity)
    bot._client.on('entity_move_look', _on_entity_move_look)

    def _on_entity_teleport(packet, *_):
        entity = fetchEntity(packet['entityId'])
        if bot.supportFeature('fixedPointPosition'):
            entity.position.set(packet['x'] / 32, packet['y'] / 32, packet['z'] / 32)
        if bot.supportFeature('doublePosition'):
            entity.position.set(packet['x'], packet['y'], packet['z'])
        entity.yaw = conv.fromNotchianYawByte(packet['yaw'])
        entity.pitch = conv.fromNotchianPitchByte(packet['pitch'])
        bot.emit('entityMoved', entity)
    bot._client.on('entity_teleport', _on_entity_teleport)

    # 1.21.3 - merges the packets above
    def _on_sync_entity_position(packet, *_):
        entity = fetchEntity(packet['entityId'])
        entity.position.set(packet['x'], packet['y'], packet['z'])
        entity.velocity.set(packet['dx'], packet['dy'], packet['dz'])
        entity.yaw = conv.fromNotchianYaw(packet['yaw'])
        entity.pitch = conv.fromNotchianPitch(packet['pitch'])
        bot.emit('entityMoved', entity)
    bot._client.on('sync_entity_position', _on_sync_entity_position)

    def _on_entity_head_rotation(packet, *_):
        entity = fetchEntity(packet['entityId'])
        entity.headYaw = conv.fromNotchianYawByte(packet['headYaw'])
        bot.emit('entityMoved', entity)
    bot._client.on('entity_head_rotation', _on_entity_head_rotation)

    def _on_entity_status(packet, *_):
        entity = fetchEntity(packet['entityId'])
        eventName = _entityStatusEvents.get(packet['entityStatus'])

        if eventName == 'entityHandSwap' and getattr(entity, 'equipment', None):
            entity.equipment[0], entity.equipment[1] = entity.equipment[1], entity.equipment[0]
            entity.heldItem = entity.equipment[0]

        if eventName:
            bot.emit(eventName, entity)
    bot._client.on('entity_status', _on_entity_status)

    def _on_damage_event(packet, *_):  # 1.20+
        entity = bot.entities.get(packet['entityId'])
        source = bot.entities.get(packet['sourceCauseId'] - 1)
        bot.emit('entityHurt', entity, source)
    bot._client.on('damage_event', _on_damage_event)

    def _on_attach_entity_1(packet, *_):
        entity = fetchEntity(packet['entityId'])
        if packet['vehicleId'] == -1:
            vehicle = getattr(entity, 'vehicle', None)
            entity.vehicle = None
            bot.emit('entityDetach', entity, vehicle)
        else:
            entity.vehicle = fetchEntity(packet['vehicleId'])
            bot.emit('entityAttach', entity, entity.vehicle)
    bot._client.on('attach_entity', _on_attach_entity_1)

    bot.fireworkRocketDuration = 0
    knownFireworks = set()

    def setElytraFlyingState(entity, elytraFlying):
        startedFlying = False
        if elytraFlying:
            startedFlying = not entity.elytraFlying
            entity.elytraFlying = True
        elif entity.elytraFlying:
            entity.elytraFlying = False
        if (bot.fireworkRocketDuration != 0 and bot.entity is not None
                and entity.id == bot.entity.id and not elytraFlying):
            bot.fireworkRocketDuration = 0
            knownFireworks.clear()

        if startedFlying:
            bot.emit('entityElytraFlew', entity)

    def handleBotUsedFireworkRocket(fireworkEntityId, fireworkInfo):
        if fireworkEntityId in knownFireworks:
            return
        knownFireworks.add(fireworkEntityId)
        flightDur = 1
        if fireworkInfo:
            try:
                flightDur = fireworkInfo['nbtData']['value']['Fireworks']['value']['Flight']['value']
            except (KeyError, TypeError):
                flightDur = 1
        if not isinstance(flightDur, (int, float)):
            flightDur = 1
        baseDuration = 10 * (flightDur + 1)
        randomDuration = random.randint(0, 5) + random.randint(0, 6)
        bot.fireworkRocketDuration = baseDuration + randomDuration

        bot.emit('usedFirework', fireworkEntityId)

    fireworkEntityName = None
    if bot.supportFeature('fireworkNamePlural'):
        fireworkEntityName = 'fireworks_rocket'
    elif bot.supportFeature('fireworkNameSingular'):
        fireworkEntityName = 'firework_rocket'

    fireworkMetadataIdx = None
    fireworkMetadataIsOpt = None
    if bot.supportFeature('fireworkMetadataVarInt7'):
        fireworkMetadataIdx = 7
        fireworkMetadataIsOpt = False
    elif bot.supportFeature('fireworkMetadataOptVarInt8'):
        fireworkMetadataIdx = 8
        fireworkMetadataIsOpt = True
    elif bot.supportFeature('fireworkMetadataOptVarInt9'):
        fireworkMetadataIdx = 9
        fireworkMetadataIsOpt = True
    hasFireworkSupport = (fireworkEntityName is not None and fireworkMetadataIdx is not None
                          and fireworkMetadataIsOpt is not None)

    def _on_entity_metadata(packet, *_):
        entity = fetchEntity(packet['entityId'])
        metadata = _parseMetadata(packet.get('metadata'), entity.metadata)
        entity.metadata = metadata
        bot.emit('entityUpdate', entity)

        if bot.supportFeature('mcDataHasEntityMetadata'):
            entityInfo = (bot.registry.entitiesByName or {}).get(entity.name)
            metadataKeys = entityInfo.get('metadataKeys') if entityInfo else None
            metas = {}
            if metadataKeys:
                for e in packet['metadata']:
                    key_name = metadataKeys[e['key']] if e['key'] < len(metadataKeys) else None
                    if key_name is not None:
                        metas[key_name] = e['value']
            if any(m.get('type') == 'item_stack' for m in packet['metadata']):
                bot.emit('itemDrop', entity)
            if metas.get('sleeping_pos') is not None or metas.get('pose') == 2:
                bot.emit('entitySleep', entity)

            if (hasFireworkSupport and fireworkEntityName == entity.name
                    and metas.get('attached_to_target') is not None):
                if metas['attached_to_target'] != 0:
                    entityId = metas['attached_to_target'] - 1
                    if bot.entity is not None and entityId == bot.entity.id:
                        handleBotUsedFireworkRocket(entity.id, metas.get('fireworks_item'))

            if metas.get('shared_flags') is not None:
                if bot.supportFeature('hasElytraFlying'):
                    elytraFlying = metas['shared_flags'] & 0x80
                    setElytraFlyingState(entity, bool(elytraFlying))

                if metas['shared_flags'] & 2:
                    entity.crouching = True
                    bot.emit('entityCrouch', entity)
                elif getattr(entity, 'crouching', False):
                    entity.crouching = False
                    bot.emit('entityUncrouch', entity)

            # Breathing (formerly in breath.js)
            if metas.get('air_supply') is not None:
                bot.oxygenLevel = round(metas['air_supply'] / 15)
                bot.emit('breath')
        else:
            typeSlot = (5 if bot.supportFeature('itemsAreAlsoBlocks') else 6) + \
                      (1 if bot.supportFeature('entityMetadataHasLong') else 0)
            slot = next((e for e in packet['metadata'] if e.get('type') == typeSlot), None)
            if entity.name and (entity.name.lower() == 'item' or entity.name == 'item_stack') and slot:
                bot.emit('itemDrop', entity)

            typePose = 19 if bot.supportFeature('entityMetadataHasLong') else 18
            pose = next((e for e in packet['metadata'] if e.get('type') == typePose), None)
            if pose and pose.get('value') == 2:
                bot.emit('entitySleep', entity)

            if hasFireworkSupport and fireworkEntityName == entity.name:
                attachedToTarget = next((e for e in packet['metadata'] if e.get('key') == fireworkMetadataIdx), None)
                if attachedToTarget is not None:
                    entityId = None
                    if fireworkMetadataIsOpt:
                        if attachedToTarget['value'] != 0:
                            entityId = attachedToTarget['value'] - 1
                    else:
                        entityId = attachedToTarget['value']
                    if entityId is not None and bot.entity is not None and entityId == bot.entity.id:
                        fireworksItem = next(
                            (e for e in packet['metadata'] if e.get('key') == fireworkMetadataIdx - 1), None)
                        handleBotUsedFireworkRocket(entity.id, fireworksItem.get('value') if fireworksItem else None)

            bitField = next((p for p in packet['metadata'] if p.get('key') == 0), None)
            if bitField is not None:
                if bot.supportFeature('hasElytraFlying'):
                    elytraFlying = bitField['value'] & 0x80
                    setElytraFlyingState(entity, bool(elytraFlying))

                if (bitField['value'] & 2) != 0:
                    entity.crouching = True
                    bot.emit('entityCrouch', entity)
                elif getattr(entity, 'crouching', False):
                    entity.crouching = False
                    bot.emit('entityUncrouch', entity)
    bot._client.on('entity_metadata', _on_entity_metadata)

    def _on_entity_effect(packet, *_):
        entity = fetchEntity(packet['entityId'])
        effect = {'id': packet['effectId'], 'amplifier': packet['amplifier'], 'duration': packet['duration']}
        entity.effects[effect['id']] = effect
        bot.emit('entityEffect', entity, effect)
    bot._client.on('entity_effect', _on_entity_effect)

    def _on_remove_entity_effect(packet, *_):
        entity = fetchEntity(packet['entityId'])
        effect = entity.effects.get(packet['effectId'])
        if effect:
            del entity.effects[effect['id']]
        else:
            effect = {'id': packet['effectId'], 'amplifier': -1, 'duration': -1}
        bot.emit('entityEffectEnd', entity, effect)
    bot._client.on('remove_entity_effect', _on_remove_entity_effect)

    def updateAttributes(packet, *_):
        entity = fetchEntity(packet['entityId'])
        if not getattr(entity, 'attributes', None):
            entity.attributes = {}
        for prop in packet['properties']:
            entity.attributes[prop['key']] = {'value': prop['value'], 'modifiers': prop['modifiers']}
        bot.emit('entityAttributes', entity)
    bot._client.on('update_attributes', updateAttributes)  # 1.8
    bot._client.on('entity_update_attributes', updateAttributes)  # others

    def _on_spawn_entity_weather(packet, *_):
        entity = fetchEntity(packet['entityId'])
        entity.type = 'global'
        entity.globalType = 'thunderbolt'
        entity.uuid = packet['entityUUID']
        entity.position.set(packet['x'] / 32, packet['y'] / 32, packet['z'] / 32)
        bot.emit('entitySpawn', entity)
    bot._client.on('spawn_entity_weather', _on_spawn_entity_weather)

    def _on_spawn(*_):
        bot.emit('entitySpawn', bot.entity)
    bot.on('spawn', _on_spawn)

    def extractSkinInformation(properties):
        if not properties:
            return None
        props = {e['name']: e for e in properties}
        textures = props.get('textures')
        if not textures or not textures.get('value'):
            return None

        raw = base64.b64decode(textures['value'])
        try:
            skinTexture = _json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            skinTexture = mojangson.simplify(mojangson.parse(raw.decode('utf-8')))

        textures_field = (skinTexture or {}).get('textures') or {}
        skin_field = textures_field.get('SKIN') or {}
        skinTextureUrl = skin_field.get('url')
        skinTextureModel = (skin_field.get('metadata') or {}).get('model')

        if not skinTextureUrl:
            return None
        return {'url': skinTextureUrl, 'model': skinTextureModel}

    def handlePlayerInfoBitfield(packet, *_):
        for item in packet['data']:
            player = bot._playerFromUUID(item['uuid'])
            newPlayer = player is None
            if newPlayer:
                player = {'uuid': item['uuid']}

            action = packet['action']
            if action.get('add_player'):
                player['username'] = item['player']['name']
                player['displayName'] = ChatMessage({'text': '', 'extra': [{'text': item['player']['name']}]})
                player['skinData'] = extractSkinInformation(item['player'].get('properties'))
            if action.get('initialize_chat') and item.get('chatSession'):
                player['chatSession'] = {
                    'publicKey': item['chatSession']['publicKey'],
                    'sessionUuid': item['chatSession']['uuid'],
                }
            if action.get('update_game_mode'):
                player['gamemode'] = item.get('gamemode')
            if action.get('update_listed'):
                player['listed'] = item.get('listed')
            if action.get('update_latency'):
                player['ping'] = item.get('latency')
            if action.get('update_display_name'):
                player['displayName'] = (ChatMessage.fromNotch(item['displayName']) if item.get('displayName')
                                        else ChatMessage({'text': '', 'extra': [{'text': player.get('username')}]}))

            if newPlayer:
                if not player.get('username'):
                    continue  # Should be unreachable if add_player is always sent for new players
                bot.players[player['username']] = player
                bot.uuidToUsername[player['uuid']] = player['username']

            playerEntity = next((e for e in bot.entities.values()
                                if e.type == 'player' and e.username == player.get('username')), None)
            player['entity'] = playerEntity

            if playerEntity is bot.entity:
                bot.player = player

            if newPlayer:
                bot.emit('playerJoined', player)
            else:
                bot.emit('playerUpdated', player)
    if bot.supportFeature('playerInfoActionIsBitfield'):
        bot._client.on('player_info', handlePlayerInfoBitfield)

    def handlePlayerInfoLegacy(packet, *_):
        for item in packet['data']:
            player = bot._playerFromUUID(item['uuid'])
            action = packet['action']

            if action == 'add_player':
                newPlayer = player is None
                if newPlayer:
                    player = {'username': item['name'], 'uuid': item['uuid']}
                    bot.players[item['name']] = player
                    bot.uuidToUsername[item['uuid']] = item['name']

                player['ping'] = item.get('ping')
                player['gamemode'] = item.get('gamemode')
                player['displayName'] = (ChatMessage.fromNotch(item['displayName']) if item.get('displayName')
                                        else ChatMessage({'text': '', 'extra': [{'text': item['name']}]}))
                if item.get('properties'):
                    player['skinData'] = extractSkinInformation(item['properties'])
                if item.get('crypto'):
                    player['profileKeys'] = {
                        'publicKey': item['crypto']['publicKey'], 'signature': item['crypto']['signature'],
                    }

                playerEntity = next((e for e in bot.entities.values()
                                    if e.type == 'player' and e.username == item['name']), None)
                player['entity'] = playerEntity
                if playerEntity is bot.entity:
                    bot.player = player

                bot.emit('playerJoined' if newPlayer else 'playerUpdated', player)

            elif action == 'update_gamemode':
                if player:
                    player['gamemode'] = item.get('gamemode')
                    bot.emit('playerUpdated', player)
            elif action == 'update_latency':
                if player:
                    player['ping'] = item.get('ping')
                    bot.emit('playerUpdated', player)
            elif action == 'update_display_name':
                if player:
                    player['displayName'] = (ChatMessage.fromNotch(item['displayName']) if item.get('displayName')
                                            else ChatMessage({'text': '', 'extra': [{'text': player.get('username')}]}))
                    bot.emit('playerUpdated', player)
            elif action == 'remove_player':
                if player:
                    if player.get('entity') is bot.entity:
                        continue
                    player['entity'] = None
                    bot.players.pop(player['username'], None)
                    bot.uuidToUsername.pop(item['uuid'], None)
                    bot.emit('playerLeft', player)
    if not bot.supportFeature('playerInfoActionIsBitfield'):
        bot._client.on('player_info', handlePlayerInfoLegacy)

    # 1.19.3+ - player(s) leave the game
    def _on_player_remove(packet, *_):
        for uuid in packet['players']:
            player = bot._playerFromUUID(uuid)
            if not player or player.get('entity') is bot.entity:
                continue
            player['entity'] = None
            bot.players.pop(player['username'], None)
            bot.uuidToUsername.pop(uuid, None)
            bot.emit('playerLeft', player)
    bot._client.on('player_remove', _on_player_remove)

    # attaching to a vehicle
    def _on_attach_entity_2(packet, *_):
        passenger = fetchEntity(packet['entityId'])
        vehicle = None if packet['vehicleId'] == -1 else fetchEntity(packet['vehicleId'])

        originalVehicle = getattr(passenger, 'vehicle', None)
        if originalVehicle:
            try:
                originalVehicle.passengers.remove(passenger)
            except ValueError:
                pass
        passenger.vehicle = vehicle
        if vehicle:
            vehicle.passengers.append(passenger)

        if packet['entityId'] == bot.entity.id:
            oldVehicle = bot.vehicle
            if packet['vehicleId'] == -1:
                bot.vehicle = None
                bot.emit('dismount', oldVehicle)
            else:
                bot.vehicle = bot.entities.get(packet['vehicleId'])
                bot.emit('mount')
    bot._client.on('attach_entity', _on_attach_entity_2)

    def _on_set_passengers(packet, *_):
        entityId = packet['entityId']
        passengers = packet['passengers']
        passengerEntities = [fetchEntity(pid) for pid in passengers]
        vehicle = None if entityId == -1 else bot.entities.get(entityId)

        for passengerEntity in passengerEntities:
            originalVehicle = getattr(passengerEntity, 'vehicle', None)
            if originalVehicle:
                try:
                    originalVehicle.passengers.remove(passengerEntity)
                except ValueError:
                    pass
            passengerEntity.vehicle = vehicle
            if vehicle:
                vehicle.passengers.append(passengerEntity)

        if bot.entity.id in passengers:
            originalVehicle = bot.vehicle
            if entityId == -1:
                bot.vehicle = None
                bot.emit('dismount', originalVehicle)
            else:
                bot.vehicle = bot.entities.get(entityId)
                bot.emit('mount')
    bot._client.on('set_passengers', _on_set_passengers)

    # dismounting when the vehicle is gone
    def _on_entity_gone(entity, *_):
        if bot.vehicle is entity:
            bot.vehicle = None
            bot.emit('dismount', entity)
        if getattr(entity, 'passengers', None):
            for passenger in entity.passengers:
                passenger.vehicle = None
        if getattr(entity, 'vehicle', None):
            try:
                entity.vehicle.passengers.remove(entity)
            except ValueError:
                pass
    bot._client.on('entityGone', _on_entity_gone)

    def swingArm(arm='right', showHand=True):
        hand = 0 if arm == 'right' else 1
        packet = {}
        if showHand:
            packet['hand'] = hand
        bot._client.write('arm_animation', packet)
    bot.swingArm = swingArm

    def useEntity(target, leftClick, x=None, y=None, z=None):
        sneaking = bot.getControlState('sneak')
        if x and y and z:
            bot._client.write('use_entity', {
                'target': target.id, 'mouse': leftClick, 'x': x, 'y': y, 'z': z, 'sneaking': sneaking,
            })
        else:
            bot._client.write('use_entity', {'target': target.id, 'mouse': leftClick, 'sneaking': sneaking})

    def useOn(target):
        # TODO: check if not crouching will make this action always use the item
        useEntity(target, 0)
    bot.useOn = useOn

    def attack(target, swing=True):
        # arm animation comes before the use_entity packet on 1.8
        if bot.supportFeature('armAnimationBeforeUse'):
            if swing:
                swingArm()
            useEntity(target, 1)
        else:
            useEntity(target, 1)
            if swing:
                swingArm()
    bot.attack = attack

    def mount(target):
        # TODO: check if crouching will make this action always mount
        useEntity(target, 0)
    bot.mount = mount

    def moveVehicle(left, forward):
        if bot.supportFeature('newPlayerInputPacket'):
            bot._client.write('player_input', {
                'inputs': {
                    'forward': forward > 0, 'backward': forward < 0,
                    'left': left > 0, 'right': left < 0,
                },
            })
        else:
            bot._client.write('steer_vehicle', {'sideways': left, 'forward': forward, 'jump': 0x01})
    bot.moveVehicle = moveVehicle

    def dismount():
        if bot.vehicle:
            if bot.supportFeature('newPlayerInputPacket'):
                bot._client.write('player_input', {'inputs': {'jump': True}})
            else:
                bot._client.write('steer_vehicle', {'sideways': 0.0, 'forward': 0.0, 'jump': 0x02})
        else:
            bot.emit('error', Exception('dismount: not mounted'))
    bot.dismount = dismount


def _parseMetadata(metadata, entityMetadata=None):
    # JS arrays are sparse objects: `arr[key] = value` auto-grows past the end. A plain
    # Python list doesn't, so normalize to a dict the first time this is called (entity.py
    # already reads entity.metadata as either shape via _metadataAt).
    if entityMetadata is None or isinstance(entityMetadata, list):
        entityMetadata = {i: v for i, v in enumerate(entityMetadata)} if entityMetadata else {}
    if metadata is not None:
        for entry in metadata:
            entityMetadata[entry['key']] = entry['value']
    return entityMetadata
