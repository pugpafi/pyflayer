# Ported from mineflayer/lib/plugins/scoreboard.js
from pyflayer.scoreboard import loader as scoreboard_loader


def inject(bot, options=None):
    ScoreBoard = scoreboard_loader(bot)
    scoreboards = {}

    def _on_scoreboard_objective(packet, *_):
        if packet['action'] == 0:
            name = packet['name']
            scoreboard = ScoreBoard(packet)
            scoreboards[name] = scoreboard
            bot.emit('scoreboardCreated', scoreboard)

        if packet['action'] == 1:
            bot.emit('scoreboardDeleted', scoreboards.get(packet['name']))
            scoreboards.pop(packet['name'], None)

            for position, sb in list(ScoreBoard.positions.items()):
                if not sb:
                    continue
                if sb and sb.name == packet['name']:
                    del ScoreBoard.positions[position]
                    break

        if packet['action'] == 2:
            if packet['name'] not in scoreboards:
                bot.emit('error', Exception(f"Received update for unknown objective {packet['name']}"))
                return
            scoreboards[packet['name']].setTitle(packet['displayText'])
            bot.emit('scoreboardTitleChanged', scoreboards[packet['name']])
    bot._client.on('scoreboard_objective', _on_scoreboard_objective)

    def _on_scoreboard_score(packet, *_):
        # 1.20.3+ dropped the 'action' field from this packet - it's always
        # an add/update now, removal moved to the separate 'reset_score'
        # packet below. Pre-1.20.3 servers still send 'action' (0=update,
        # 1=remove), so both branches stay supported via .get() defaults.
        scoreboard = scoreboards.get(packet['scoreName'])
        if scoreboard is not None and packet.get('action', 0) == 0:
            updated = scoreboard.add(packet['itemName'], packet['value'])
            bot.emit('scoreUpdated', scoreboard, updated)

        if packet.get('action') == 1:
            if scoreboard is not None:
                removed = scoreboard.remove(packet['itemName'])
                bot.emit('scoreRemoved', scoreboard, removed)
                return
            for sb in scoreboards.values():
                if packet['itemName'] in sb.itemsMap:
                    removed = sb.remove(packet['itemName'])
                    bot.emit('scoreRemoved', sb, removed)
                    return
    bot._client.on('scoreboard_score', _on_scoreboard_score)

    def _on_reset_score(packet, *_):
        # 1.20.3+: dedicated score-removal packet. objective_name absent
        # means "remove this entity's score from every objective".
        itemName = packet['entity_name']
        objectiveName = packet.get('objective_name')
        if objectiveName is not None:
            scoreboard = scoreboards.get(objectiveName)
            if scoreboard is not None:
                removed = scoreboard.remove(itemName)
                bot.emit('scoreRemoved', scoreboard, removed)
            return
        for sb in scoreboards.values():
            if itemName in sb.itemsMap:
                removed = sb.remove(itemName)
                bot.emit('scoreRemoved', sb, removed)
    bot._client.on('reset_score', _on_reset_score)

    def _on_scoreboard_display_objective(packet, *_):
        name, position = packet['name'], packet['position']
        scoreboard = scoreboards.get(name)
        if scoreboard is not None:
            bot.emit('scoreboardPosition', position, scoreboard, ScoreBoard.positions.get(position))
            ScoreBoard.positions[position] = scoreboard
    bot._client.on('scoreboard_display_objective', _on_scoreboard_display_objective)

    bot.scoreboards = scoreboards
    bot.scoreboard = ScoreBoard.positions
