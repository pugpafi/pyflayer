# Ported from mineflayer/lib/team.js
import weakref

from pyflayer.prismarine import chat

_cache = weakref.WeakKeyDictionary()


def colorString(color):
    formatting = [
        'black',
        'dark_blue',
        'dark_green',
        'dark_aqua',
        'dark_red',
        'dark_purple',
        'gold',
        'gray',
        'dark_gray',
        'blue',
        'green',
        'aqua',
        'red',
        'light_purple',
        'yellow',
        'white',
        'obfuscated',
        'bold',
        'strikethrough',
        'underlined',
        'italic',
        'reset'
    ]
    if color is None or color > 21 or color == -1:
        return 'reset'
    return formatting[color]


def loader(registry):
    cached = _cache.get(registry)
    if cached is not None:
        return cached

    ChatMessage = chat.loader(registry)
    MessageBuilder = ChatMessage.MessageBuilder

    class Team:
        def __init__(self, team, name, friendlyFire, nameTagVisibility, collisionRule, formatting, prefix, suffix):
            self.team = team
            self.update(name, friendlyFire, nameTagVisibility, collisionRule, formatting, prefix, suffix)
            self.membersMap = {}

        def parseMessage(self, value):
            if registry.supportFeature('teamUsesChatComponents'):  # 1.13+
                return ChatMessage.fromNotch(value)
            else:
                result = MessageBuilder.fromString(value, colorSeparator='§')
                if result is None:
                    return ChatMessage('')
                return ChatMessage(result.toJSON())

        def add(self, name):
            self.membersMap[name] = ''
            return self.membersMap[name]

        def remove(self, name):
            removed = self.membersMap.get(name)
            self.membersMap.pop(name, None)
            return removed

        def update(self, name, friendlyFire, nameTagVisibility, collisionRule, formatting, prefix, suffix):
            self.name = self.parseMessage(name)
            self.friendlyFire = friendlyFire
            self.nameTagVisibility = nameTagVisibility
            self.collisionRule = collisionRule
            self.color = colorString(formatting)
            self.prefix = self.parseMessage(prefix)
            self.suffix = self.parseMessage(suffix)

        # Return a chat component with prefix + color + name + suffix
        def displayName(self, member):
            name = self.prefix.clone()
            name.append(ChatMessage({'text': member, 'color': self.color}), self.suffix)
            return name

        @property
        def members(self):
            return list(self.membersMap.keys())

    _cache[registry] = Team
    return Team
