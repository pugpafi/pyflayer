# Ported from mineflayer/lib/scoreboard.js
import functools
import json
import weakref

from pyflayer.prismarine import chat

_cache = weakref.WeakKeyDictionary()


# Upstream returns 1 for equal values as well.
def _sortItems(a, b):
    if a.value > b.value:
        return -1
    if a.value < b.value:
        return 1
    return 1


class _Positions(dict):
    """ScoreBoard.positions: numeric display-position keys (assigned by the
    scoreboard plugin) plus the JS getters over them."""

    @property
    def list(self):
        return self.get(0)

    @property
    def sidebar(self):
        return self.get(1)

    @property
    def belowName(self):
        return self.get(2)


def loader(bot):
    cached = _cache.get(bot)
    if cached is not None:
        return cached

    ChatMessage = chat.loader(bot.registry)

    class _ScoreBoardItem:
        # JS builds a plain object with a lazy `get displayName ()`;
        # here it is a small class with a property reading bot.teamMap.
        def __init__(self, name, value):
            self.name = name
            self.value = value

        @property
        def displayName(self):
            if self.name in bot.teamMap:
                return bot.teamMap[self.name].displayName(self.name)
            return ChatMessage(self.name)

    class ScoreBoard:
        def __init__(self, packet):
            self.name = packet['name']
            self.setTitle(packet['displayText'])
            self.itemsMap = {}

        def setTitle(self, title):
            try:
                self.title = json.loads(title)['text']  # version>1.13
            except Exception:
                self.title = title

        def add(self, name, value):
            self.itemsMap[name] = _ScoreBoardItem(name, value)
            return self.itemsMap[name]

        def remove(self, name):
            removed = self.itemsMap.get(name)
            self.itemsMap.pop(name, None)
            return removed

        @property
        def items(self):
            return sorted(self.itemsMap.values(), key=functools.cmp_to_key(_sortItems))

    ScoreBoard.positions = _Positions()

    _cache[bot] = ScoreBoard
    return ScoreBoard
