# Ported from mineflayer/lib/plugins/breath.js
def inject(bot, options=None):
    if bot.supportFeature('mcDataHasEntityMetadata'):
        # this is handled inside entities.py. We don't yet have entity metadataKeys for
        # all versions but once we do we can delete the numerical checks here and in
        # entities.py.
        return

    def _on_entity_metadata(packet, *_):
        if not bot.entity:
            return
        if bot.entity.id != packet['entityId']:
            return
        for metadata in packet['metadata']:
            if metadata['key'] == 1:
                bot.oxygenLevel = round(metadata['value'] / 15)
                bot.emit('breath')
    bot._client.on('entity_metadata', _on_entity_metadata)
