# Ported from mineflayer/lib/plugins/resource_pack.js
import warnings

from pyflayer.util.uuid_util import UUID

_TEXTURE_PACK_RESULTS = {'SUCCESSFULLY_LOADED': 0, 'DECLINED': 1, 'FAILED_DOWNLOAD': 2, 'ACCEPTED': 3}


def inject(bot, options=None):
    state = {'latestHash': None, 'latestUUID': None}
    activeResourcePacks = {}

    def _on_add_resource_pack(data, *_):
        # Emits the same as resource_pack_send but sends uuid rather than hash, since
        # that's how active packs are tracked.
        uuid = UUID(data['uuid'])
        state['latestUUID'] = uuid
        activeResourcePacks[str(uuid)] = data['url']
        bot.emit('resourcePack', data['url'], uuid)
    bot._client.on('add_resource_pack', _on_add_resource_pack)

    def _on_remove_resource_pack(data, *_):
        # Doesn't emit anything because it's removing rather than adding
        if data.get('uuid') is None:
            activeResourcePacks.clear()
        else:
            try:
                del activeResourcePacks[str(UUID(data['uuid']))]
            except KeyError:
                warnings.warn(
                    f"Resource pack {data['uuid']} was not active",
                    RuntimeWarning,
                    stacklevel=2,
                )
    bot._client.on('remove_resource_pack', _on_remove_resource_pack)

    def _on_resource_pack_send(data, *_):
        if bot.supportFeature('resourcePackUsesUUID'):
            uuid = UUID(data['uuid'])
            bot.emit('resourcePack', uuid, data['url'])
            state['latestUUID'] = uuid
        else:
            bot.emit('resourcePack', data['url'], data['hash'])
            state['latestHash'] = data['hash']
    bot._client.on('resource_pack_send', _on_resource_pack_send)

    def acceptResourcePack():
        if bot.supportFeature('resourcePackUsesHash'):
            bot._client.write('resource_pack_receive',
                             {'result': _TEXTURE_PACK_RESULTS['ACCEPTED'], 'hash': state['latestHash']})
            bot._client.write('resource_pack_receive',
                             {'result': _TEXTURE_PACK_RESULTS['SUCCESSFULLY_LOADED'], 'hash': state['latestHash']})
        elif bot.supportFeature('resourcePackUsesUUID'):
            bot._client.write('resource_pack_receive',
                             {'uuid': state['latestUUID'], 'result': _TEXTURE_PACK_RESULTS['ACCEPTED']})
            bot._client.write('resource_pack_receive',
                             {'uuid': state['latestUUID'], 'result': _TEXTURE_PACK_RESULTS['SUCCESSFULLY_LOADED']})
        else:
            bot._client.write('resource_pack_receive', {'result': _TEXTURE_PACK_RESULTS['ACCEPTED']})
            bot._client.write('resource_pack_receive', {'result': _TEXTURE_PACK_RESULTS['SUCCESSFULLY_LOADED']})
    bot.acceptResourcePack = acceptResourcePack

    def denyResourcePack():
        if bot.supportFeature('resourcePackUsesUUID'):
            bot._client.write('resource_pack_receive',
                             {'uuid': state['latestUUID'], 'result': _TEXTURE_PACK_RESULTS['DECLINED']})
        bot._client.write('resource_pack_receive', {'result': _TEXTURE_PACK_RESULTS['DECLINED']})
    bot.denyResourcePack = denyResourcePack
