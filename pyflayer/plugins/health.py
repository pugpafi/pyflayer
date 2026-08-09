# Ported from mineflayer/lib/plugins/health.js
def inject(bot, options=None):
    options = options or {}
    bot.isAlive = True

    def _on_respawn(packet, *_):
        bot.isAlive = False
        bot.emit('respawn')
    bot._client.on('respawn', _on_respawn)

    def _once_update_health(packet, *_):
        if packet['health'] > 0:
            bot.emit('spawn')
    bot._client.once('update_health', _once_update_health)

    def _on_update_health(packet, *_):
        bot.health = packet['health']
        bot.food = packet['food']
        bot.foodSaturation = packet['foodSaturation']
        bot.emit('health')
        if bot.health <= 0:
            if bot.isAlive:
                bot.isAlive = False
                bot.emit('death')
            if not options.get('respawn'):
                return
            bot.respawn()
        elif bot.health > 0 and not bot.isAlive:
            bot.isAlive = True
            bot.emit('spawn')
    bot._client.on('update_health', _on_update_health)

    def respawn():
        if bot.isAlive:
            return
        bot._client.write('client_command',
                          {'payload': 0} if bot.supportFeature('respawnIsPayload') else {'actionId': 0})
    bot.respawn = respawn
