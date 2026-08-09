# Ported from mineflayer/lib/bossbar.js
import weakref

from pyflayer.prismarine import chat

colors = ['pink', 'blue', 'red', 'green', 'yellow', 'purple', 'white']
divisions = [0, 6, 10, 12, 20]

_cache = weakref.WeakKeyDictionary()


def loader(registry):
    cached = _cache.get(registry)
    if cached is not None:
        return cached

    ChatMessage = chat.loader(registry)

    class BossBar:
        def __init__(self, uuid, title, health, dividers, color, flags):
            self._entityUUID = uuid
            self.title = title  # invokes the title setter, like the JS constructor
            self._health = health
            self._dividers = divisions[dividers]
            self._color = colors[color]
            self._shouldDarkenSky = flags & 0x1
            self._isDragonBar = flags & 0x2
            self._createFog = flags & 0x4

        @property
        def entityUUID(self):
            return self._entityUUID

        @entityUUID.setter
        def entityUUID(self, uuid):
            self._entityUUID = uuid

        @property
        def title(self):
            return self._title

        @title.setter
        def title(self, title):
            # nbt-string shape: {'type': 'string', 'value': ...}
            if title and isinstance(title, dict) and title.get('type') == 'string' and 'value' in title:
                self._title = title['value']
            else:
                chatMsg = ChatMessage.fromNotch(title)
                if chatMsg is not None:
                    self._title = chatMsg
                elif isinstance(title, str):
                    self._title = title
                else:
                    self._title = ''

        @property
        def health(self):
            return self._health

        @health.setter
        def health(self, health):
            self._health = health

        @property
        def dividers(self):
            return self._dividers

        @dividers.setter
        def dividers(self, dividers):
            self._dividers = divisions[dividers]

        @property
        def color(self):
            return self._color

        @color.setter
        def color(self, color):
            self._color = colors[color]

        @property
        def flags(self):
            return (self._shouldDarkenSky) | (self._isDragonBar << 1) | (self._createFog << 2)

        @flags.setter
        def flags(self, flags):
            self._shouldDarkenSky = flags & 0x1
            self._isDragonBar = flags & 0x2
            self._createFog = flags & 0x4

        @property
        def shouldDarkenSky(self):
            return self._shouldDarkenSky

        @shouldDarkenSky.setter
        def shouldDarkenSky(self, darkenSky):
            self._shouldDarkenSky = darkenSky

        @property
        def isDragonBar(self):
            return self._isDragonBar

        @isDragonBar.setter
        def isDragonBar(self, dragonBar):
            self._isDragonBar = dragonBar

        @property
        def createFog(self):
            return self._createFog

        @createFog.setter
        def createFog(self, createFog):
            self._createFog = createFog

        @property
        def shouldCreateFog(self):
            return self._createFog

    _cache[registry] = BossBar
    return BossBar
