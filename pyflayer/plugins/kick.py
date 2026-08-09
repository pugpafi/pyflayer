# Ported from mineflayer/lib/plugins/kick.js
def inject(bot, options=None):
    def _on_kick_disconnect(packet, *_):
        bot.emit('kicked', packet['reason'], True)
    bot._client.on('kick_disconnect', _on_kick_disconnect)

    def _on_disconnect(packet, *_):
        bot.emit('kicked', packet['reason'], False)
    bot._client.on('disconnect', _on_disconnect)

    def quit(reason=None):
        bot.end(reason if reason is not None else 'disconnect.quitting')
    bot.quit = quit
