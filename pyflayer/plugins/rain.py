# Ported from mineflayer/lib/plugins/rain.js
_states = ['no_respawn_block_available', 'start_raining', 'stop_raining', 'change_game_mode',
          'win_game', 'demo_event', 'play_arrow_hit_sound', 'rain_level_change',
          'thunder_level_change', 'puffer_fish_sting', 'guardian_elder_effect',
          'immediate_respawn', 'limited_crafting', 'level_chunks_load_start']


def inject(bot, options=None):
    bot.isRaining = False
    bot.thunderState = 0
    bot.rainState = 0

    def _on_game_state_change(packet, *_):
        idx = packet['reason']
        reason = _states[idx] if isinstance(idx, int) and 0 <= idx < len(_states) else idx
        if reason == 'start_raining':
            bot.isRaining = True
            bot.emit('rain')
        elif reason == 'stop_raining':
            bot.isRaining = False
            bot.emit('rain')
        elif reason == 'rain_level_change':
            bot.rainState = packet['gameMode']
            bot.emit('weatherUpdate')
        elif reason == 'thunder_level_change':
            bot.thunderState = packet['gameMode']
            bot.emit('weatherUpdate')
    bot._client.on('game_state_change', _on_game_state_change)
