# Ported from mineflayer/lib/plugins/experience.js
def inject(bot, options=None):
    bot.experience = {'level': None, 'points': None, 'progress': None}

    def _on_experience(packet, *_):
        bot.experience['level'] = packet['level']
        bot.experience['points'] = packet['totalExperience']
        bot.experience['progress'] = packet['experienceBar']
        bot.emit('experience')
    bot._client.on('experience', _on_experience)
