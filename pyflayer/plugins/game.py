# Ported from mineflayer/lib/plugins/game.js
from pyflayer.prismarine import nbt

difficultyNames = ['peaceful', 'easy', 'normal', 'hard']
gameModes = ['survival', 'creative', 'adventure', 'spectator']

dimensionNames = {-1: 'the_nether', 0: 'overworld', 1: 'the_end'}


def parseGameMode(gameModeBits):
    if gameModeBits < 0 or gameModeBits > 0b11:
        return 'survival'
    return gameModes[gameModeBits & 0b11]  # lower two bits


def inject(bot, options=None):
    options = options or {}

    def getBrandCustomChannelName():
        if bot.supportFeature('customChannelMCPrefixed'):
            return 'MC|Brand'
        elif bot.supportFeature('customChannelIdentifier'):
            return 'minecraft:brand'
        raise Exception('Unsupported brand channel name')

    def handleRespawnPacketData(packet):
        bot.game['levelType'] = packet['levelType'] if packet.get('levelType') is not None else (
            'flat' if packet.get('isFlat') else 'default')
        bot.game['hardcore'] = (packet['isHardcore'] if packet.get('isHardcore') is not None
                               else bool(packet.get('gameMode', 0) & 0b100))
        # Either a respawn packet or a login packet. Depending on the packet it can be
        # "gamemode" or "gameMode".
        if bot.supportFeature('spawnRespawnWorldDataField'):  # 1.20.5
            bot.game['gameMode'] = packet['gamemode']
        else:
            gm = packet['gamemode'] if packet.get('gamemode') is not None else packet.get('gameMode')
            bot.game['gameMode'] = parseGameMode(gm)

        if bot.supportFeature('segmentedRegistryCodecData'):  # 1.20.5
            dimension = packet.get('dimension')
            if isinstance(dimension, int):
                dimData = (bot.registry.dimensionsArray or [None] * (dimension + 1))
                entry = dimData[dimension] if dimension < len(dimData) else None
                bot.game['dimension'] = entry['name'].replace('minecraft:', '') if entry else None
            elif isinstance(dimension, str):  # iirc, in 1.21 it's back to a string
                bot.game['dimension'] = dimension.replace('minecraft:', '')
        elif bot.supportFeature('dimensionIsAnInt'):
            bot.game['dimension'] = dimensionNames.get(packet['dimension'])
        elif bot.supportFeature('dimensionIsAString'):
            bot.game['dimension'] = packet['dimension'].replace('minecraft:', '')
        elif bot.supportFeature('dimensionIsAWorld'):
            if bot.supportFeature('dimensionDataInCodec'):
                # For 1.19+, we need the dimension TYPE name (not the world/level name) so
                # the codec lookup succeeds. In login packets the type is "worldType"; in
                # respawn packets it is "dimension". worldName is the level name which may
                # differ from the type on proxy/modded servers.
                dimType = packet.get('worldType') if packet.get('worldType') is not None else packet.get('dimension')
                bot.game['dimension'] = (dimType.replace('minecraft:', '') if isinstance(dimType, str)
                                        else packet['worldName'].replace('minecraft:', ''))
            else:
                bot.game['dimension'] = packet['worldName'].replace('minecraft:', '')
        else:
            raise Exception('Unsupported dimension type in login packet')

        if packet.get('dimensionCodec'):
            bot.registry.loadDimensionCodec(packet['dimensionCodec'])

        bot.game['minY'] = 0
        bot.game['height'] = 256

        if bot.supportFeature('dimensionDataInCodec'):  # 1.19+
            dimData = (bot.registry.dimensionsByName or {}).get(bot.game['dimension'])
            if dimData:
                bot.game['minY'] = dimData['minY']
                bot.game['height'] = dimData['height']
        elif bot.supportFeature('dimensionDataIsAvailable'):  # 1.16.2+
            dimensionData = nbt.simplify(packet['dimension'])
            bot.game['minY'] = dimensionData['min_y']
            bot.game['height'] = dimensionData['height']

        if packet.get('difficulty'):
            bot.game['difficulty'] = difficultyNames[packet['difficulty']]

    bot.game = {}

    brandChannel = getBrandCustomChannelName()
    bot._client.registerChannel(brandChannel, ['string', []])

    # 1.20.2
    def _on_registry_data(packet, *_):
        bot.registry.loadDimensionCodec(packet.get('codec') or packet)
    bot._client.on('registry_data', _on_registry_data)

    def _on_login(packet, *_):
        handleRespawnPacketData(packet.get('worldState') or packet)

        bot.game['maxPlayers'] = packet.get('maxPlayers')
        if packet.get('enableRespawnScreen'):
            bot.game['enableRespawnScreen'] = packet['enableRespawnScreen']
        if packet.get('viewDistance'):
            bot.game['serverViewDistance'] = packet['viewDistance']

        bot.emit('login')
        bot.emit('game')

        # varint length-prefixed string as data
        bot._client.writeChannel(brandChannel, options.get('brand'))
    bot._client.on('login', _on_login)

    def _on_respawn(packet, *_):
        # in 1.20.5+ protocol the shared spawn data moves into one SpawnInfo type under
        # .worldState
        handleRespawnPacketData(packet.get('worldState') or packet)
        bot.emit('game')
    bot._client.on('respawn', _on_respawn)

    def _on_game_state_change(packet, *_):
        if packet['reason'] in (4, 'win_game') and packet['gameMode'] == 1:
            bot._client.write('client_command', {'action': 0})
        if packet['reason'] in (3, 'change_game_mode'):
            bot.game['gameMode'] = parseGameMode(packet['gameMode'])
            bot.emit('game')
    bot._client.on('game_state_change', _on_game_state_change)

    def _on_difficulty(packet, *_):
        # Newer protocol.json versions type this field as a mapper, so
        # packet['difficulty'] already arrives as the resolved name string;
        # older versions still send a raw int needing the lookup below.
        difficulty = packet['difficulty']
        bot.game['difficulty'] = difficulty if isinstance(difficulty, str) else difficultyNames[difficulty]
    bot._client.on('difficulty', _on_difficulty)

    def _on_brand_channel(serverBrand, *_):
        bot.game['serverBrand'] = serverBrand
    bot._client.on(brandChannel, _on_brand_channel)

    # mimic the vanilla 1.17 client to prevent anticheat kicks
    def _on_ping(data, *_):
        bot._client.write('pong', {'id': data['id']})
    bot._client.on('ping', _on_ping)
