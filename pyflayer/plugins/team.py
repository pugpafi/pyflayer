# Ported from mineflayer/lib/plugins/team.js
from pyflayer.team import loader as team_loader

# TODO: apply this to all versions and rename scoreboard_team -> teams in minecraft-data
TEAM_MODES = ['add', 'remove', 'change', 'join', 'leave']


def _friendlyFire(packet):
    # 1.21.11's vendored schema packs friendly_fire/see_friendly_invisible
    # into a single 'flags' bitflags byte instead of a flat 'friendlyFire'
    # boolean field; support both shapes.
    flags = packet.get('flags')
    if isinstance(flags, dict):
        return flags.get('friendly_fire', False)
    return packet.get('friendlyFire', False)


def inject(bot, options=None):
    Team = team_loader(bot.registry)
    teams = {}
    bot.teams = teams
    bot.teamMap = {}

    def teamHandler(packet, *_):
        teamName = packet['team']
        players = packet.get('players') or []
        mode = TEAM_MODES[packet['mode']] if isinstance(packet['mode'], int) else packet['mode']

        team = teams.get(teamName)

        if mode == 'add':
            team = Team(teamName, packet['name'], _friendlyFire(packet), packet['nameTagVisibility'],
                       packet['collisionRule'], packet['formatting'], packet['prefix'], packet['suffix'])
            for player in players:
                team.add(player)
                bot.teamMap[player] = team
            teams[teamName] = team
            bot.emit('teamCreated', teams[teamName])

        elif mode == 'remove':
            if not team:
                return
            for member in team.members:
                bot.teamMap.pop(member, None)
            removed = teams.pop(teamName, None)
            bot.emit('teamRemoved', removed)

        elif mode == 'change':
            if not team:
                return
            team.update(packet['name'], _friendlyFire(packet), packet['nameTagVisibility'],
                       packet['collisionRule'], packet['formatting'], packet['prefix'], packet['suffix'])
            bot.emit('teamUpdated', teams[teamName])

        elif mode == 'join':
            if not team:
                return
            for player in players:
                team.add(player)
                bot.teamMap[player] = team
            bot.emit('teamMemberAdded', teams[teamName])

        elif mode == 'leave':
            if not team:
                return
            for player in players:
                team.remove(player)
                bot.teamMap.pop(player, None)
            bot.emit('teamMemberRemoved', teams[teamName])

        else:
            bot._warn(f'Unknown team mode handling team update: {mode}')

    if bot.supportFeature('teamUsesScoreboard'):
        bot._client.on('scoreboard_team', teamHandler)
    else:
        bot._client.on('teams', teamHandler)
