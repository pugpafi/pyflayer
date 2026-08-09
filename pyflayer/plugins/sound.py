# Ported from mineflayer/lib/plugins/sound.js

from pyflayer.vec3 import Vec3


def inject(bot, options=None):
    def _on_named_sound_effect(packet, *_):
        soundName = packet['soundName']
        pt = Vec3(packet['x'] / 8, packet['y'] / 8, packet['z'] / 8)
        volume = packet['volume']
        pitch = packet['pitch']

        # In 1.8.8, sound names are like "note.harp" or "random.click"; normalize to the
        # modern resource-location format.
        normalizedSoundName = (f"minecraft:{soundName.replace('.', '_')}"
                              if bot.supportFeature('playsoundUsesResourceLocation') else soundName)

        bot.emit('soundEffectHeard', normalizedSoundName, pt, volume, pitch)
        # dummy values (0, 'master') for compatibility with hardcodedSoundEffectHeard consumers
        bot.emit('hardcodedSoundEffectHeard', 0, 'master', pt, volume, pitch)
    bot._client.on('named_sound_effect', _on_named_sound_effect)

    def _on_sound_effect(packet, *_):
        soundCategory = packet.get('soundCategory')
        pt = Vec3(packet['x'] / 8, packet['y'] / 8, packet['z'] / 8)
        volume = packet['volume']
        pitch = packet['pitch']

        soundId = None
        soundName = None

        if packet.get('sound'):  # ItemSoundHolder
            if packet['sound'].get('data'):
                soundName = packet['sound']['data'].get('soundName')
            else:
                soundId = packet['sound'].get('soundId')  # Sound by ID (registry reference)
        else:  # Legacy packet
            soundId = packet.get('soundId')

        # If we have an ID but no name yet, try to look it up in the registry
        if soundName is None:
            sounds = getattr(bot.registry, 'sounds', None) or {}
            entry = sounds.get(soundId)
            soundName = entry['name'] if entry else None

        if soundName:
            bot.emit('soundEffectHeard', soundName, pt, volume, pitch)
        elif soundId is not None:
            bot.emit('hardcodedSoundEffectHeard', soundId, soundCategory, pt, volume, pitch)
    bot._client.on('sound_effect', _on_sound_effect)
