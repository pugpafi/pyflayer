# Ported from mineflayer/lib/plugins/command_block.js
from pyflayer.protocol.protodef import ProtoDef


def inject(bot, options=None):
    def setCommandBlock(pos, command, cbOptions=None):
        cbOptions = dict(cbOptions or {})
        assert bot.player['gamemode'] == 1, 'The bot has to be in creative mode to open the command block window'
        assert pos is not None
        assert command is not None
        assert 'command_block' in bot.blockAt(pos).name, "The block isn't a command block"

        # Default values when a command block is placed in vanilla minecraft
        cbOptions.setdefault('trackOutput', False)
        cbOptions.setdefault('conditional', False)
        cbOptions.setdefault('alwaysActive', False)
        cbOptions.setdefault('mode', 2)  # 0: SEQUENCE, 1: AUTO, 2: REDSTONE

        flags = 0
        flags |= int(bool(cbOptions['trackOutput'])) << 0  # 0x01
        flags |= int(bool(cbOptions['conditional'])) << 1  # 0x02
        flags |= int(bool(cbOptions['alwaysActive'])) << 2  # 0x04

        if bot.supportFeature('usesAdvCmd') or bot.supportFeature('usesAdvCdm'):
            pluginChannelName = 'MC|AdvCdm' if bot.supportFeature('usesAdvCdm') else 'MC|AdvCmd'

            proto = ProtoDef()
            proto.addType('string', ['pstring', {'countType': 'varint'}])
            proto.addType(pluginChannelName, ['container', [
                {'name': 'mode', 'type': 'i8'},
                {'name': 'x', 'type': ['switch', {'compareTo': 'mode', 'fields': {0: 'i32'}, 'default': 'void'}]},
                {'name': 'y', 'type': ['switch', {'compareTo': 'mode', 'fields': {0: 'i32'}, 'default': 'void'}]},
                {'name': 'z', 'type': ['switch', {'compareTo': 'mode', 'fields': {0: 'i32'}, 'default': 'void'}]},
                {'name': 'eid', 'type': ['switch', {'compareTo': 'mode', 'fields': {1: 'i32'}, 'default': 'void'}]},
                {'name': 'command', 'type': 'string'},
                {'name': 'trackOutput', 'type': 'bool'},
            ]])

            buffer = proto.createPacketBuffer(pluginChannelName, {
                'mode': 0, 'x': pos.x, 'y': pos.y, 'z': pos.z,
                'command': command, 'trackOutput': cbOptions['trackOutput'],
            })
            bot._client.write('custom_payload', {'channel': pluginChannelName, 'data': buffer})
        else:
            bot._client.write('update_command_block', {
                'location': pos, 'command': command, 'mode': cbOptions['mode'], 'flags': flags,
            })
    bot.setCommandBlock = setCommandBlock
