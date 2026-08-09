# Ported from prismarine-block@1.
import math
from weakref import WeakKeyDictionary

from pyflayer import registry as _registry_mod
from pyflayer.prismarine import biome as _biome_mod
from pyflayer.prismarine import nbt

__all__ = ['loader']

_cache = WeakKeyDictionary()


def _legacy_pc_blocks_by_name():
    legacy = _registry_mod.legacy['pc']['blocks']
    obj = {}
    for idmeta, name in legacy.items():
        n = name.replace('minecraft:', '').split('[')[0]
        bracket = name.split('[')
        s = bracket[1].replace(']', '') if len(bracket) > 1 else ''
        obj.setdefault(n, {})[s] = idmeta
    return obj


def _legacy_pc_blocks_by_idmeta():
    legacy = _registry_mod.legacy['pc']['blocks']
    obj = {}
    for idmeta, name in legacy.items():
        bracket = name.split('[')
        s = bracket[1].replace(']', '') if len(bracket) > 1 else None
        if s:
            props = {}
            for part in s.split(','):
                k, v = part.split('=')
                if v.lstrip('-').isdigit():
                    v = int(v)
                props[k] = v
            obj[idmeta] = props
        else:
            obj[idmeta] = {}
    return obj


_legacyPcBlocksByName = None
_legacyPcBlocksByIdmeta = None


def _ensure_legacy_tables():
    global _legacyPcBlocksByName, _legacyPcBlocksByIdmeta
    if _legacyPcBlocksByName is None:
        _legacyPcBlocksByName = _legacy_pc_blocks_by_name()
        _legacyPcBlocksByIdmeta = _legacy_pc_blocks_by_idmeta()


def loader(registryOrVersion):
    """Return the Block class for a registry or Minecraft version."""
    if isinstance(registryOrVersion, str):
        registry = _registry_mod.load_registry(registryOrVersion)
    else:
        registry = registryOrVersion
    try:
        cached = _cache.get(registry)
    except TypeError:
        cached = None
    if cached is not None:
        return cached
    Biome = _biome_mod.loader(registry)
    Block = _provider(registry, Biome, registry.version)
    try:
        _cache[registry] = Block
    except TypeError:
        pass
    return Block


def _provider(registry, Biome, version):
    _ensure_legacy_tables()
    blockMethods = _blockEntity_loader(registry)
    usesBlockStates = ((version.type == 'pc' and registry.supportFeature('blockStateId'))
                       or version.type == 'bedrock')
    shapes = registry.blockCollisionShapes
    if shapes:
        for id, block in registry.blocks.items():
            shapesId = shapes['blocks'].get(block['name'])
            block['shapes'] = (shapes['shapes'].get(str(shapesId[0])) if isinstance(shapesId, list)
                               else shapes['shapes'].get(str(shapesId)))
            if block.get('states') or version.type == 'bedrock':
                if isinstance(shapesId, list):
                    block['stateShapes'] = [shapes['shapes'].get(str(sid)) for sid in shapesId]
            else:
                if 'variations' in block:
                    for variation in block['variations']:
                        metadata = variation['metadata']
                        if isinstance(shapesId, list):
                            variation['shapes'] = shapes['shapes'].get(str(shapesId[metadata]))
                        else:
                            variation['shapes'] = shapes['shapes'].get(str(shapesId))

            if not block.get('shapes') and version.type == 'bedrock':
                stone_shapes_id = shapes['blocks']['stone'][0]
                block['shapes'] = shapes['shapes'].get(str(stone_shapes_id))
                block['stateShapes'] = block['shapes']

    def getEffectLevel(effectName, effects):
        effectDescriptor = (registry.effectsByName or {}).get(effectName)
        if not effectDescriptor:
            return 0
        effectInfo = effects.get(effectDescriptor['id']) if effects else None
        if not effectInfo:
            return 0
        return effectInfo['amplifier'] + 1

    def getEnchantmentLevel(enchantmentName, enchantments):
        enchantmentDescriptor = (registry.enchantmentsByName or {}).get(enchantmentName)
        if not enchantmentDescriptor:
            return 0
        for enchInfo in enchantments:
            name = enchInfo.get('name') if isinstance(enchInfo, dict) else getattr(enchInfo, 'name', None)
            if isinstance(name, str):
                if enchantmentName in name:
                    return enchInfo['lvl'] if isinstance(enchInfo, dict) else enchInfo.lvl
            elif name == enchantmentDescriptor['name']:
                return enchInfo['lvl'] if isinstance(enchInfo, dict) else enchInfo.lvl
        return 0

    def getMiningFatigueMultiplier(effectLevel):
        return {0: 1.0, 1: 0.3, 2: 0.09, 3: 0.0027}.get(effectLevel, 8.1e-4)

    def parseValue(value, state):
        if state.get('type') == 'enum' or state.get('values'):
            try:
                return state['values'].index(str(value))
            except ValueError:
                return 0
        if state.get('type') == 'bool':
            if value is True or value == 'true':
                return 0
            if value is False or value == 'false':
                return 1
        if state.get('type') == 'int':
            return value
        values = state.get('values')
        if values:
            try:
                return values.index(str(value))
            except ValueError:
                return 0
        return 0

    def getStateValue(states, name, value):
        offset = 1
        for i in range(len(states) - 1, -1, -1):
            state = states[i]
            if state['name'] == name:
                return offset * parseValue(value, state)
            offset *= state['num_values']
        return 0

    def propValue(state, value):
        if state.get('type') == 'enum' or state.get('values'):
            return state['values'][value]
        if state.get('type') == 'bool':
            return not value
        return value

    class Block:
        def __init__(self, type=None, biomeId=None, metadata=None, stateId=None):
            self.type = type
            self.metadata = 0 if metadata is None else metadata
            self.light = 0
            self.skyLight = 0
            self.biome = Biome(biomeId)
            self.position = None
            self.stateId = stateId
            self.computedStates = {}

            if stateId is None and type is not None:
                b = registry.blocks.get(type)
                self.stateId = None if b is None else min(b['minStateId'] + self.metadata, b['maxStateId'])

            blockEnum = (registry.blocksByStateId or {}).get(self.stateId)
            if blockEnum:
                self.metadata = self.stateId - blockEnum['minStateId']
                self.type = blockEnum['id']
                self.name = blockEnum['name']
                self.hardness = blockEnum.get('hardness')
                self.displayName = blockEnum.get('displayName')
                self.shapes = blockEnum.get('shapes')
                if blockEnum.get('stateShapes'):
                    stateShapes = blockEnum['stateShapes']
                    if self.metadata < len(stateShapes) and stateShapes[self.metadata] is not None:
                        self.shapes = stateShapes[self.metadata]
                    else:
                        self.shapes = stateShapes[0] if stateShapes else None
                        self.missingStateShape = True
                elif blockEnum.get('variations'):
                    for variation in blockEnum['variations']:
                        if variation['metadata'] == self.metadata:
                            self.displayName = variation.get('displayName')
                            self.shapes = variation.get('shapes')
                self.boundingBox = blockEnum.get('boundingBox')
                self.transparent = blockEnum.get('transparent')
                self.diggable = blockEnum.get('diggable')
                self.material = blockEnum.get('material')
                self.harvestTools = blockEnum.get('harvestTools')
                self.drops = blockEnum.get('drops')
            else:
                self.name = ''
                self.displayName = ''
                self.shapes = []
                self.hardness = 0
                self.boundingBox = 'empty'
                self.transparent = True
                self.diggable = False

            # Properties -- set for all versions even those with metadata
            self._properties = {}
            if version.type == 'pc':
                if usesBlockStates:
                    blockEnum2 = (registry.blocksByStateId or {}).get(self.stateId)
                    if blockEnum2 and blockEnum2.get('states'):
                        data = self.metadata
                        for i in range(len(blockEnum2['states']) - 1, -1, -1):
                            prop = blockEnum2['states'][i]
                            self._properties[prop['name']] = propValue(prop, data % prop['num_values'])
                            data = math.floor(data / prop['num_values'])
                else:
                    key = f'{self.type}:{self.metadata}'
                    self._properties = _legacyPcBlocksByIdmeta.get(key) or \
                        _legacyPcBlocksByIdmeta.get(f'{self.type}:0')
                    if not self._properties:
                        for i in range(15):
                            self._properties = _legacyPcBlocksByIdmeta.get(f'{self.type}:{i}')
                            if self._properties:
                                break
                    self._properties = self._properties or {}
            elif version.type == 'bedrock':
                blockStates = registry.blockStates or {}
                states = (blockStates.get(self.stateId) or {}).get('states', {})
                for state in states:
                    self._properties[state] = states[state]['value']
            else:
                raise Exception('Unknown registry type: ' + version.type)
            self.isWaterlogged = self._properties.get('waterlogged')

            # Extras -- inject helper methods based on the specific block type.
            if 'sign' in self.name:
                _merge_object(self, blockMethods['sign'])

            if blockEnum and registry.supportFeature('blockHashes'):
                self.hash = Block.getHash(self.name, self._properties)

        @staticmethod
        def fromStateId(stateId, biomeId=None):
            # 1.13+: metadata is completely removed and only block state IDs are used
            if usesBlockStates:
                return Block(None, biomeId, 0, stateId)
            else:
                return Block(stateId >> 4, biomeId, stateId & 15, stateId)

        @staticmethod
        def fromProperties(typeId, properties, biomeId=None):
            block = registry.blocksByName.get(typeId) if isinstance(typeId, str) else registry.blocks.get(typeId)
            if not block:
                raise Exception(f'No matching block id found for {typeId} with properties {properties}')

            if version.type == 'pc':
                if block.get('states'):
                    data = 0
                    for key, value in properties.items():
                        data += getStateValue(block['states'], key, value)
                    return Block(None, biomeId, 0, block['minStateId'] + data)
                else:
                    states = _legacyPcBlocksByName.get(block['name'], {})
                    for state, idmeta in states.items():
                        broke = False
                        for key, value in properties.items():
                            s = f'{key}={value}'
                            if s not in state:
                                broke = True
                                break
                        if not broke:
                            id_, meta = (int(x) for x in idmeta.split(':'))
                            return Block(id_, biomeId, meta)
                    raise Exception(f"No matching block state found for {block['name']} with properties {properties}")
            elif version.type == 'bedrock':
                blockStates = registry.blockStates or {}
                for stateId in range(block['minStateId'], block['maxStateId'] + 1):
                    state = (blockStates.get(stateId) or {}).get('states', {})
                    mismatch = any(state.get(prop, {}).get('value') != val for prop, val in properties.items())
                    if mismatch:
                        continue
                    return Block(None, biomeId, 0, stateId)
                return block

        @staticmethod
        def fromString(str_, biomeId=None):
            if str_.startswith('minecraft:'):
                str_ = str_[10:]
            name = str_.split('[', 1)[0]
            propertiesStr = str_[len(name) + 1:-1].split(',')
            if '["' not in str_:
                # Example state: `minecraft:candle[lit=true]` -> candle, {lit: "true"}
                props = dict(p.split('=') for p in propertiesStr if '=' in p)
                return Block.fromProperties(name, props, biomeId)
            else:
                # Kept for backwards compatibility
                # Example state: `minecraft:candle["lit":true]` -> candle, {lit: 1}
                props = {}
                for p in propertiesStr:
                    key, value = p.split(':', 1)
                    key = key.strip()[1:-1]
                    if value.startswith('"'):
                        v = value[1:-1]
                    elif value == 'true':
                        v = 1
                    elif value == 'false':
                        v = 0
                    else:
                        v = int(value)
                    props[key] = v
                return Block.fromProperties(name, props, biomeId)

        @property
        def blockEntity(self):
            entity = getattr(self, 'entity', None)
            return nbt.simplify(entity) if entity else None

        def getProperties(self):
            merged = dict(self._properties)
            merged.update(self.computedStates)
            return merged

        @staticmethod
        def getHash(name, states):
            if not registry.supportFeature('blockHashes'):
                return None
            sortedStates = {k: states[k] for k in sorted(states.keys())}
            tag = nbt.comp({
                'name': {'type': 'string', 'value': name if ':' in name else f'minecraft:{name}'},
                'states': nbt.comp(sortedStates),
            })
            buf = nbt.writeUncompressed(tag, 'little')
            return _computeFnv1a32Hash(buf)

        def canHarvest(self, heldItemType):
            if not self.harvestTools:
                return True  # for blocks harvestable by hand
            return bool(heldItemType and self.harvestTools and self.harvestTools.get(str(heldItemType)))

        # http://minecraft.gamepedia.com/Breaking#Calculation
        def digTime(self, heldItemType, creative=False, inWater=False, notOnGround=False,
                   enchantments=None, effects=None):
            enchantments = enchantments or []
            effects = effects or {}
            if creative:
                return 0

            materialToolMultipliers = (registry.materials or {}).get(self.material)
            isBestTool = heldItemType and materialToolMultipliers and materialToolMultipliers.get(str(heldItemType))

            blockBreakingSpeed = 1
            if isBestTool:
                blockBreakingSpeed = materialToolMultipliers[str(heldItemType)]

            efficiencyLevel = getEnchantmentLevel('efficiency', enchantments)
            if efficiencyLevel > 0 and blockBreakingSpeed > 1.0:
                blockBreakingSpeed += efficiencyLevel * efficiencyLevel + 1

            hasteLevel = max(
                getEffectLevel('Haste', effects),
                getEffectLevel('ConduitPower', effects))
            if hasteLevel > 0:
                blockBreakingSpeed *= 1 + (0.2 * hasteLevel)

            miningFatigueLevel = getEffectLevel('MiningFatigue', effects)
            if miningFatigueLevel > 0:
                blockBreakingSpeed *= getMiningFatigueMultiplier(miningFatigueLevel)

            aquaAffinityLevel = getEnchantmentLevel('aqua_affinity', enchantments)
            if inWater and aquaAffinityLevel == 0:
                blockBreakingSpeed /= 5.0

            if notOnGround:
                blockBreakingSpeed /= 5.0

            blockHardness = self.hardness
            matchingToolMultiplier = 30.0 if self.canHarvest(heldItemType) else 100.0

            blockBreakingDelta = blockBreakingSpeed / blockHardness / matchingToolMultiplier

            if blockHardness == -1.0:
                blockBreakingDelta = 0.0

            if blockBreakingDelta == 0.0:
                return math.inf

            if blockBreakingDelta >= 1.0:
                return 0

            ticksToBreakBlock = math.ceil(1.0 / blockBreakingDelta)
            return ticksToBreakBlock * 50

    return Block


def _merge_object(to, from_):
    """JS mergeObject: Object.defineProperties(to, getOwnPropertyDescriptors(from)).
    `from_` is a plain dict of {name: value_or_property_or_bound_method}."""
    for key, value in from_.items():
        if isinstance(value, property):
            setattr(to.__class__, key, value)
        elif callable(value):
            setattr(to, key, value.__get__(to, to.__class__))
        else:
            setattr(to, key, value)


def _computeFnv1a32Hash(buf):
    FNV1_OFFSET_32 = 0x811c9dc5
    h = FNV1_OFFSET_32
    for byte in buf:
        h ^= byte & 0xFF
        h += (h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24)
        h &= 0xFFFFFFFF
    return h & 0xFFFFFFFF


# blockEntity.js (sign helper mixin)
def _blockEntity_loader(registry):
    if registry.version.type == 'pc':
        return {'sign': _sign_pc(registry)}
    elif registry.version.type == 'bedrock':
        return {'sign': _sign_bedrock(registry)}
    return {}


def _sign_pc(registry):
    from pyflayer.prismarine import chat as _chat_mod
    ChatMessage = _chat_mod.loader(registry.version.minecraftVersion) if isinstance(registry.version.minecraftVersion, str) else None
    noMoreJson = registry.version['>=']('1.21.5')

    def toJsonArray(text):
        import json as _json
        if isinstance(text, str):
            if noMoreJson:
                return text.split('\n')
            return [_json.dumps({'text': line}) for line in text.split('\n')]
        if isinstance(text, list):
            if noMoreJson:
                return text
            out = []
            for t in text:
                if hasattr(t, 'toJSON'):
                    out.append(_json.dumps(t.toJSON()))
                elif isinstance(t, dict):
                    out.append(_json.dumps(t))
                else:
                    out.append(_json.dumps({'text': t}))
            return out
        return []

    def deepMerge(target, source):
        for key, value in source.items():
            if key not in target:
                target[key] = value
            elif isinstance(value, dict):
                deepMerge(target[key], value)

    def initSignEntity(block):
        if not getattr(block, 'entity', None):
            block.entity = nbt.comp({
                'id': nbt.string('minecraft:sign' if registry.version['>=']('1.11') else 'Sign'),
            })

    def defaultSignNbt():
        empty_messages = '' if noMoreJson else ['{"text":""}']
        return nbt.comp({
            'isWaxed': nbt.byte(0),
            'back_text': nbt.comp({
                'has_glowing_text': nbt.byte(0),
                'color': nbt.string('black'),
                'messages': nbt.list(nbt.string(empty_messages)),
            }),
            'front_text': nbt.comp({
                'has_glowing_text': nbt.byte(0),
                'color': nbt.string('black'),
                'messages': nbt.list(nbt.string(empty_messages)),
            }),
        })

    def setMultiSideSignText(block, side, text):
        messages = toJsonArray(text)
        initSignEntity(block)
        deepMerge(block.entity['value'], defaultSignNbt()['value'])
        block.entity['value'][side]['value']['messages']['value']['value'] = messages

    def getMultiSideSignText(block, side):
        import json as _json
        if not getattr(block, 'entity', None):
            return ''
        try:
            messages = block.entity['value'][side]['value']['messages']['value']['value']
        except (KeyError, TypeError):
            return ''
        if not messages:
            return ''
        if noMoreJson:
            return '\n'.join(messages)
        lines = []
        for text in messages:
            parsed = _json.loads(text)
            if isinstance(parsed, str):
                lines.append(parsed)
            else:
                lines.append(str(ChatMessage(parsed)) if ChatMessage else str(parsed))
        return '\n'.join(lines)

    def setLegacySignText(block, text):
        messages = toJsonArray(text)
        initSignEntity(block)
        block.entity['value'].update({
            'Text1': nbt.string(messages[0] if len(messages) > 0 else '""'),
            'Text2': nbt.string(messages[1] if len(messages) > 1 else '""'),
            'Text3': nbt.string(messages[2] if len(messages) > 2 else '""'),
            'Text4': nbt.string(messages[3] if len(messages) > 3 else '""'),
        })

    def getLegacySignText(block):
        import json as _json
        if not getattr(block, 'entity', None):
            return ''
        values = [block.entity['value'].get(k, {}).get('value') or '""'
                 for k in ('Text1', 'Text2', 'Text3', 'Text4')]
        lines = []
        for text in values:
            parsed = _json.loads(text)
            lines.append(parsed if isinstance(parsed, str) else (str(ChatMessage(parsed)) if ChatMessage else str(parsed)))
        return '\n'.join(lines).rstrip()

    def setSignText(self, front=None, back=None):
        if registry.supportFeature('multiSidedSigns'):
            if front is not None:
                setMultiSideSignText(self, 'front_text', front)
            if back is not None:
                setMultiSideSignText(self, 'back_text', back)
        else:
            if front is not None:
                setLegacySignText(self, front)
            if back is not None:
                raise Exception(
                    f'Cannot set the back text of a sign on a version before 1.20 : {registry.version.minecraftVersion}')

    def getSignText(self):
        if registry.supportFeature('multiSidedSigns'):
            return [getMultiSideSignText(self, 'front_text'), getMultiSideSignText(self, 'back_text')]
        return [getLegacySignText(self)]

    def _get_signText(self):
        return getSignText(self)[0]

    def _set_signText(self, text):
        setSignText(self, text)

    return {
        'setSignText': setSignText,
        'getSignText': getSignText,
        'signText': property(_get_signText, _set_signText),
    }


def _sign_bedrock(registry):
    def getSignText(self):
        entity = getattr(self, 'entity', None)
        if not entity:
            return ['']
        return [entity['Text']['value']]

    def setSignText(self, text):
        if not getattr(self, 'entity', None):
            self.entity = nbt.comp({'id': nbt.string('Sign')})
        self.entity['value']['Text'] = nbt.string('\n'.join(text) if isinstance(text, list) else text)

    def _get_signText(self):
        return getSignText(self)[0]

    def _set_signText(self, text):
        setSignText(self, text)

    return {
        'setSignText': setSignText,
        'getSignText': getSignText,
        'signText': property(_get_signText, _set_signText),
    }
