# Ported from mineflayer/lib/plugins/time.js
#
# JS represents a 64-bit protocol field as a [hi32, lo32] pair to avoid
# precision loss (BigInt.asIntN(64, BigInt(arr[0]) << 32n) | BigInt(arr[1])).
# Python has no such limitation - the 'i64' protodef type here already
# decodes straight to a correctly-signed, arbitrary-precision Python int, so
# there is nothing left to reassemble.


def inject(bot, options=None):
    bot.time = {
        'doDaylightCycle': None, 'bigTime': None, 'time': None, 'timeOfDay': None,
        'day': None, 'isDay': None, 'moonPhase': None, 'bigAge': None, 'age': None,
    }

    def _on_update_time(packet, *_):
        t = packet['time']
        age = packet['age']
        doDaylightCycle = bool(packet['tickDayTime']) if packet.get('tickDayTime') is not None else t >= 0
        # When doDaylightCycle is False, take the absolute value of time
        finalTime = t if doDaylightCycle else (-t if t < 0 else t)

        bot.time['doDaylightCycle'] = doDaylightCycle
        bot.time['bigTime'] = finalTime
        bot.time['time'] = int(finalTime)
        bot.time['timeOfDay'] = bot.time['time'] % 24000
        bot.time['day'] = bot.time['time'] // 24000
        bot.time['isDay'] = 0 <= bot.time['timeOfDay'] < 13000
        bot.time['moonPhase'] = bot.time['day'] % 8
        bot.time['bigAge'] = age
        bot.time['age'] = int(age)

        bot.emit('time')
    bot._client.on('update_time', _on_update_time)
