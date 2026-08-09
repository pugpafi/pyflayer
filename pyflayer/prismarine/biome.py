# Ported from prismarine-biome@1.

from weakref import WeakKeyDictionary

__all__ = ['loader']

_cache = WeakKeyDictionary()

# const emptyBiome = { color: 0, height: null, name: '', rainfall: 0, temperature: 0 }
_emptyBiome = {
    'color': 0,
    'height': None,
    'name': '',
    'rainfall': 0,
    'temperature': 0,
}


def loader(registry):
    """Return the Biome class for a registry."""
    try:
        cached = _cache.get(registry)
    except TypeError:
        cached = getattr(registry, '_prismarineBiomeClass', None)
    if cached is not None:
        return cached

    Biome = _provider(registry)

    try:
        _cache[registry] = Biome
    except TypeError:
        try:
            registry._prismarineBiomeClass = Biome
        except Exception:
            pass
    return Biome


def _provider(registry):
    biomes = getattr(registry, 'biomes', None) or {}

    class Biome:
        def __init__(self, id):
            # Defaults mirror the JS emptyBiome fallback
            for key, value in _emptyBiome.items():
                setattr(self, key, value)
            self.id = id

            entry = None
            if id is not None:
                entry = biomes.get(id)
                if entry is None:
                    entry = biomes.get(str(id))
            if entry is not None:
                # Copy every field of the minecraft-data biome entry onto the
                # instance (JS returns the entry object itself): id, name,
                # category, temperature, precipitation/rainfall, depth,
                # dimension, displayName, color, ...
                items = entry.items() if isinstance(entry, dict) else vars(entry).items()
                for key, value in items:
                    setattr(self, key, value)

        def __getattr__(self, name):
            # JS: accessing a field absent from the data yields `undefined`
            if name.startswith('_'):
                raise AttributeError(name)
            return None

        def __repr__(self):
            return f'Biome(id={self.id!r}, name={self.name!r})'

    return Biome
