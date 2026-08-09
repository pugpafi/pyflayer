# Ported from prismarine-entity@2.

import warnings
from weakref import WeakKeyDictionary

from pyflayer.events import EventEmitter
from pyflayer.vec3 import Vec3

# loader(registry) results cached per registry so repeated calls are cheap
# and `is`-comparable (see CONVENTIONS.md "The loader pattern").
_cache = WeakKeyDictionary()


def loader(registryOrVersion):
    """Return the Entity class for a registry or Minecraft version."""
    if isinstance(registryOrVersion, str):
        # JS: require('prismarine-registry')(registryOrVersion)
        from pyflayer.registry import load_registry
        registry = load_registry(registryOrVersion)
    else:
        registry = registryOrVersion

    try:
        return _cache[registry]
    except (KeyError, TypeError):
        pass

    Entity = _make_entity_class(registry)

    try:
        _cache[registry] = Entity
    except TypeError:
        pass  # registry not weak-referenceable; skip caching
    return Entity


def _make_entity_class(registry):
    # JS loads ChatMessage and Item eagerly at loader time. We resolve them
    # lazily (first use inside getCustomName / getDroppedItem) so this module
    # is usable while the chat/item ports land independently; behaviour is
    # otherwise identical.
    bound = {'ChatMessage': None, 'Item': None}

    def _ChatMessage():
        if bound['ChatMessage'] is None:
            from pyflayer.prismarine import chat
            bound['ChatMessage'] = chat.loader(registry)
        return bound['ChatMessage']

    def _Item():
        if bound['Item'] is None:
            from pyflayer.prismarine import item
            bound['Item'] = item.loader(registry)
        return bound['Item']

    class Entity(EventEmitter):
        # JS leaves these undefined until mineflayer or the physics engine
        # assigns them. They sit at class level rather than in __init__ so a
        # ported `del entity.vehicle` (entities.js attach_entity does exactly
        # that) reads back as None instead of raising AttributeError.
        #
        # Set by mineflayer lib/plugins/entities.js:
        type = None          # 'player'|'mob'|'object'|'global'|'orb'|'other'
        username = None      # players only
        uuid = None
        displayName = None
        entityType = None    # numeric entity type id
        name = None          # e.g. 'zombie', 'player', 'experience_orb'
        kind = None          # category from minecraft-data, e.g. 'Hostile mobs'
        count = None         # experience orb count
        eyeHeight = None
        headYaw = None       # entity_head_rotation
        headPitch = None     # spawn_entity_living
        crouching = None
        elytraFlying = None
        globalType = None    # 'thunderbolt' (spawn_entity_weather)
        dataBlobs = None     # named_entity_spawn packet.data
        vehicle = None       # also set per-instance; class fallback lets a
                             # ported `delete entity.vehicle` read as None
        attributes = None    # update_attributes -> {key: {value, modifiers}}
        # Attached by mineflayer physics plugin / prismarine-physics:
        health = None
        food = None
        noClip = None
        isInWater = None
        isInLava = None
        isInWeb = None
        isCollidedHorizontally = None
        isCollidedVertically = None

        def __init__(self, id):
            super().__init__()
            self.id = id
            self.position = Vec3(0, 0, 0)
            self.velocity = Vec3(0, 0, 0)
            self.yaw = 0
            self.pitch = 0
            self.onGround = True
            self.height = 0
            self.width = 0
            self.effects = {}
            # 0 = held item, 1-4 = armor slot
            # (JS `new Array(5)`; JS arrays auto-grow, so modern versions
            # freely use index 5 too -- 0 main hand, 1 off-hand, 2 boots,
            # 3 leggings, 4 chestplate, 5 helmet. setEquipment() grows the
            # list on demand to match.)
            self.equipment = [None] * 5
            self.isValid = True
            self.metadata = []
            self.passengers = []
            self.vehicle = None

        # deprecated aliases (JS get/set mobType, objectType)
        @property
        def mobType(self):
            _printMobTypeWarning()
            return self.displayName

        @mobType.setter
        def mobType(self, name):
            _printMobTypeWarning()
            self.displayName = name

        @property
        def objectType(self):
            _printObjectTypeWarning()
            return self.displayName

        @objectType.setter
        def objectType(self, name):
            _printObjectTypeWarning()
            self.displayName = name

        # held item
        @property
        def heldItem(self):
            return self.equipment[0] if len(self.equipment) > 0 else None

        @heldItem.setter
        def heldItem(self, value):
            # JS defines only a getter. mineflayer (entities.js entity_status
            # handler) still assigns `entity.heldItem = ...`; in sloppy-mode
            # JS that assignment is silently ignored. Mirror that: no-op.
            pass

        def setEquipment(self, index, item):
            # JS: this.equipment[index] = item  (array grows automatically)
            if index >= len(self.equipment):
                self.equipment.extend([None] * (index + 1 - len(self.equipment)))
            self.equipment[index] = item

        # metadata helpers
        def _metadataAt(self, key):
            # entity.metadata starts as a list, but mineflayer's
            # parseMetadata may replace it with a dict keyed by metadata
            # index (JS uses one sparse array for both). Read either shape;
            # missing entry -> None (JS undefined).
            metadata = self.metadata
            if metadata is None or key is None:
                return None
            if isinstance(metadata, dict):
                return metadata.get(key)
            if isinstance(key, int) and 0 <= key < len(metadata):
                return metadata[key]
            return None

        def getCustomName(self):
            name = self._metadataAt(2)
            if name is None:  # JS: name === undefined -> null
                return None
            return _ChatMessage().fromNotch(name)

        def getDroppedItem(self):
            if self.name != 'item' and self.name != 'Item' and self.name != 'item_stack':
                return None  # not a dropped item
            return _Item().fromNotch(
                self._metadataAt(registry.supportFeature('metadataIxOfItem')))

    return Entity


def _printMobTypeWarning():
    warnings.warn(
        'entity.mobType is deprecated; use entity.displayName instead',
        DeprecationWarning,
        stacklevel=3,
    )


def _printObjectTypeWarning():
    warnings.warn(
        'entity.objectType is deprecated; use entity.displayName instead',
        DeprecationWarning,
        stacklevel=3,
    )
