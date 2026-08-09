# Ported from minecraft-data and prismarine-registry@1:
#   node-minecraft-data/index.js + lib/{loader,indexer,indexes,supportsFeature}.js
#   prismarine-registry/lib/{index,loader}.js + lib/pc/{index,transforms}.js
import json
import os
import re

import minecraft_data as _mcd_pkg

from pyflayer.prismarine import nbt

# Raw data location (minecraft-data PyPI package bundles data/data/...)
_DATA_DIR = os.path.join(os.path.dirname(_mcd_pkg.__file__), 'data', 'data')

# The common/ datasets (protocolVersions, features, versions, legacy) are global
# version metadata, not per-version game data, so a registry pinned to 1.8 still
# compares against 1.21 strings through them. The PyPI package's copies stop at
# 1.19.2 and those comparisons raise, hence this newer snapshot from upstream
# PrismarineJS/minecraft-data. Game data itself still comes from the PyPI package.
_VENDOR_COMMON_DIR = os.path.join(os.path.dirname(__file__), '_vendor', 'mcdata_common')


def _load_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


_dataPaths = _load_json(os.path.join(_DATA_DIR, 'dataPaths.json'))

# Per-version game data from PyPI stops at bedrock 1.19.50 / pc 1.19.2. These
# directories hold enough upstream data to speak the wire protocol for newer
# releases -- usually just protocol.json and version.json, plus items.json where a
# bot needs real item ids -- laid out the way dataPaths.json expects, with a
# dataPaths_overlay.json supplying the missing majorVersion entry. _grab_mcdata()
# falls back to them in order. Categories nobody vendored stay missing, which the
# registry contract already allows.
_VENDOR_DATA_DIRS = [
    os.path.join(os.path.dirname(__file__), '_vendor', 'bedrock_data'),
    os.path.join(os.path.dirname(__file__), '_vendor', 'mcdata_pc'),
]
for _vendorDir in _VENDOR_DATA_DIRS:
    _vendorOverlayPath = os.path.join(_vendorDir, 'dataPaths_overlay.json')
    if os.path.isfile(_vendorOverlayPath):
        for _edition, _majors in _load_json(_vendorOverlayPath).items():
            _editionPaths = _dataPaths.setdefault(_edition, {})
            for _major, _paths in _majors.items():
                _editionPaths.setdefault(_major, {}).update(_paths)


def _load_common(edition, name):
    vendored = os.path.join(_VENDOR_COMMON_DIR, edition, name)
    if os.path.isfile(vendored):
        return _load_json(vendored)
    path = os.path.join(_DATA_DIR, edition, 'common', name)
    if not os.path.isfile(path):
        return None
    return _load_json(path)


# common datasets, per edition
_protocolVersions = {
    'pc': _load_common('pc', 'protocolVersions.json'),
    'bedrock': _load_common('bedrock', 'protocolVersions.json'),
}
_features = {
    'pc': _load_common('pc', 'features.json'),
    'bedrock': _load_common('bedrock', 'features.json'),
}
supportedVersions = {
    'pc': _load_common('pc', 'versions.json'),
    'bedrock': _load_common('bedrock', 'versions.json'),
}
legacy = {
    'pc': _load_common('pc', 'legacy.json'),
    'bedrock': _load_common('bedrock', 'legacy.json'),
}


# indexer.js
def _buildIndexFromArray(array, field):
    if array is None:
        return None
    index = {}
    for element in array:
        index[element[field]] = element
    return index


def _buildIndexFromArrayNonUnique(array, field, stringifyKeys=False):
    if array is None:
        return None
    index = {}
    for element in array:
        key = element[field]
        if stringifyKeys:
            key = str(key)
        index.setdefault(key, []).append(element)
    return index


def _buildIndexFromArrayWithRanges(array, field_min, field_max):
    if array is None:
        return None
    index = {}
    for element in array:
        i = element[field_min]
        while i <= element[field_max]:
            index[i] = element
            i += 1
    return index


# protocolVersions indexing (index.js top-level)
_versionsByMinecraftVersion = {}
_versionsByMajorVersion = {}
_preNettyVersionsByProtocolVersion = {}
_postNettyVersionsByProtocolVersion = {}

for _type in ('pc', 'bedrock'):
    _pv = _protocolVersions[_type]
    for _i in range(len(_pv)):
        if not _pv[_i].get('dataVersion'):
            # top to bottom; the ones at the bottom should be lower
            _pv[_i]['dataVersion'] = -_i
    _versionsByMinecraftVersion[_type] = _buildIndexFromArray(_pv, 'minecraftVersion')
    _versionsByMajorVersion[_type] = _buildIndexFromArray(list(reversed(_pv)), 'majorVersion')
    # JS object keys are strings; the 'version' field is a protocol number, so key by str()
    _preNettyVersionsByProtocolVersion[_type] = _buildIndexFromArrayNonUnique(
        [e for e in _pv if not e.get('usesNetty')], 'version', stringifyKeys=True)
    _postNettyVersionsByProtocolVersion[_type] = _buildIndexFromArrayNonUnique(
        [e for e in _pv if e.get('usesNetty')], 'version', stringifyKeys=True)


class Version:
    """Port of node-minecraft-data's Version. Supports JS-style ``version['>=']('1.13')``
    calls, Python rich comparisons (``version >= '1.13'``), and ``isNewerOrEqualTo`` /
    ``isOlderThan`` helpers."""

    def __init__(self, type, version, majorVersion):
        self.type = type
        self.majorVersion = majorVersion
        versions = _versionsByMinecraftVersion[type]
        # Allows comparisons against majorVersion even if not present in versions.json
        # (e.g. 1.17.0 exists but not 1.17): 1.17.0 === 1.17
        for versionObj in list(versions.values()):
            if versionObj['minecraftVersion'].endswith('.0'):
                versions[versionObj['majorVersion']] = versionObj
        self._versions = versions
        self.dataVersion = versions.get(version, {}).get('dataVersion') if versions.get(version) else None

    def _v1(self):
        return self.dataVersion if self.dataVersion is not None else 0

    def _raise(self, other):
        keys = ' ; '.join(str(k) for k in self._versions.keys())
        raise ValueError(f"Version '{other}' not found in [{keys}] for {self.type}")

    def _cmp(self, op, other):
        target = self._versions.get(other)
        if not target:
            self._raise(other)
        v1, v2 = self._v1(), target['dataVersion']
        if op == '>=':
            return v1 >= v2
        if op == '>':
            return v1 > v2
        if op == '<':
            return v1 < v2
        if op == '<=':
            return v1 <= v2
        if op == '==':
            return v1 == v2
        raise ValueError(f'unknown op {op}')

    # JS-style: version['>=']('1.13')
    def __getitem__(self, op):
        if op in ('>=', '>', '<', '<=', '=='):
            return lambda other: self._cmp(op, other)
        raise KeyError(op)

    # Python rich comparisons: version >= '1.13'
    def __ge__(self, other):
        return self._cmp('>=', other)

    def __gt__(self, other):
        return self._cmp('>', other)

    def __lt__(self, other):
        return self._cmp('<', other)

    def __le__(self, other):
        return self._cmp('<=', other)

    def __eq__(self, other):
        if isinstance(other, Version):
            return self.dataVersion == other.dataVersion and self.type == other.type
        try:
            return self._cmp('==', other)
        except ValueError:
            return NotImplemented

    def __ne__(self, other):
        result = self.__eq__(other)
        if result is NotImplemented:
            return result
        return not result

    def __hash__(self):
        return hash((self.type, self.dataVersion))

    def isNewerOrEqualTo(self, other):
        return self._cmp('>=', other)

    def isOlderThan(self, other):
        return self._cmp('<', other)

    def __repr__(self):
        return f'Version({self.type}, {getattr(self, "minecraftVersion", None)!r}, major={self.majorVersion!r})'


def _toMajor(mcVersion, preNetty=False, typeArg=None):
    parts = str(mcVersion).split('_')
    type = typeArg or (parts[0] if len(parts) == 2 else 'pc')
    version = parts[1] if len(parts) == 2 else str(mcVersion)
    majorVersion = None
    if version in _dataPaths.get(type, {}):
        majorVersion = version
    elif version in _versionsByMinecraftVersion[type]:
        majorVersion = _versionsByMinecraftVersion[type][version]['majorVersion']
    elif preNetty and version in _preNettyVersionsByProtocolVersion[type]:
        return _toMajor(_preNettyVersionsByProtocolVersion[type][version][0]['minecraftVersion'], preNetty, type)
    elif not preNetty and version in _postNettyVersionsByProtocolVersion[type]:
        versions = _postNettyVersionsByProtocolVersion[type][version]
        noSnaps = [el for el in versions if not re.search(r'[a-zA-Z]', el['minecraftVersion'])]
        chosen = noSnaps[0] if noSnaps else versions[0]
        return _toMajor(chosen['minecraftVersion'], preNetty, type)
    elif version in _versionsByMajorVersion[type]:
        majorVersion = _versionsByMajorVersion[type][version]['minecraftVersion']
    return Version(type, version, majorVersion)


# raw mcData loading (replicates node-minecraft-data's data.js / _grabdata)
def _grab_mcdata(edition, majorVersion):
    """Load every dataset referenced by dataPaths[edition][majorVersion]."""
    paths = _dataPaths.get(edition, {}).get(majorVersion)
    if paths is None:
        return None
    data = {}
    for category, folder in paths.items():
        candidates = [os.path.join(_DATA_DIR, folder, f'{category}.json')]
        candidates += [os.path.join(d, folder, f'{category}.json') for d in _VENDOR_DATA_DIRS]
        path = next((p for p in candidates if os.path.isfile(p)), None)
        if path is not None:
            data[category] = _load_json(path)
    return data


# indexes.js
def _build_indexes(mcData):
    blocks = mcData.get('blocks')
    if blocks:
        first = blocks[0]
        if 'minStateId' not in first or 'defaultState' not in first:
            for block in blocks:
                block['minStateId'] = block['id'] << 4
                block['maxStateId'] = block['minStateId'] + 15
                block['defaultState'] = block['minStateId']

    entities = mcData.get('entities')
    return {
        'biomesById': _buildIndexFromArray(mcData.get('biomes'), 'id'),
        'biomesByName': _buildIndexFromArray(mcData.get('biomes'), 'name'),

        'blocksById': _buildIndexFromArray(blocks, 'id'),
        'blocksByName': _buildIndexFromArray(blocks, 'name'),
        'blocksByStateId': _buildIndexFromArrayWithRanges(blocks, 'minStateId', 'maxStateId'),

        'enchantmentsById': _buildIndexFromArray(mcData.get('enchantments'), 'id'),
        'enchantmentsByName': _buildIndexFromArray(mcData.get('enchantments'), 'name'),

        'entitiesByName': _buildIndexFromArray(entities, 'name'),
        'entitiesById': _buildIndexFromArray(entities, 'id'),
        'mobsById': None if entities is None else _buildIndexFromArray(
            [e for e in entities if e.get('type') == 'mob'], 'id'),
        'objectsById': None if entities is None else _buildIndexFromArray(
            [e for e in entities if e.get('type') == 'object'], 'id'),

        'instrumentsById': _buildIndexFromArray(mcData.get('instruments'), 'id'),

        'itemsById': _buildIndexFromArray(mcData.get('items'), 'id'),
        'itemsByName': _buildIndexFromArray(mcData.get('items'), 'name'),

        'foodsById': _buildIndexFromArray(mcData.get('foods'), 'id'),
        'foodsByName': _buildIndexFromArray(mcData.get('foods'), 'name'),

        'windowsById': _buildIndexFromArray(mcData.get('windows'), 'id'),
        'windowsByName': _buildIndexFromArray(mcData.get('windows'), 'name'),

        'effectsById': _buildIndexFromArray(mcData.get('effects'), 'id'),
        'effectsByName': _buildIndexFromArray(mcData.get('effects'), 'name'),

        'particlesById': _buildIndexFromArray(mcData.get('particles'), 'id'),
        'particlesByName': _buildIndexFromArray(mcData.get('particles'), 'name'),

        'blockLootByName': _buildIndexFromArray(mcData.get('blockLoot'), 'block'),
        'entityLootByName': _buildIndexFromArray(mcData.get('entityLoot'), 'entity'),

        'mapIconsById': _buildIndexFromArray(mcData.get('mapIcons'), 'id'),
        'mapIconsByName': _buildIndexFromArray(mcData.get('mapIcons'), 'name'),

        'attributesByName': _buildIndexFromArray(mcData.get('attributes'), 'name'),
        'attributesByResource': _buildIndexFromArray(mcData.get('attributes'), 'resource'),

        'soundsById': None if mcData.get('sounds') is None else _buildIndexFromArray(mcData.get('sounds'), 'id'),
        'soundsByName': None if mcData.get('sounds') is None else _buildIndexFromArray(mcData.get('sounds'), 'name'),
    }


# supportsFeature.js
def _make_support_feature(versionObj, allVersions):
    # majorVersion => oldest / newest release (relies on descending order)
    newestMajor = {}
    oldestMajor = {}
    for cur in allVersions:
        mv = cur['majorVersion']
        if mv not in newestMajor:
            newestMajor[mv] = cur
        oldestMajor[mv] = cur

    def removeMajorSuffix(verStr):
        if not re.match(r'^\d\.\d+_major$', verStr):
            raise ValueError(f'Not a correct major version value: "{verStr}"')
        return verStr.replace('_major', '')

    def isVersionInRange(minVer, maxVer):
        if minVer.endswith('_major'):
            minVer = oldestMajor[removeMajorSuffix(minVer)]['minecraftVersion']
        if maxVer.endswith('_major'):
            maxVer = newestMajor[removeMajorSuffix(maxVer)]['minecraftVersion']
        elif maxVer == 'latest':
            return versionObj['>='](minVer)
        return versionObj['>='](minVer) and versionObj['<='](maxVer)

    map_ = {}
    for feature in _features[versionObj.type]:
        featureName = feature['name']
        if feature.get('values'):
            for entry in feature['values']:
                value = entry['value']
                if entry.get('version'):
                    if isVersionInRange(entry['version'], entry['version']):
                        map_[featureName] = value
                else:
                    if isVersionInRange(*entry['versions']):
                        map_[featureName] = value
        elif feature.get('version'):
            map_[featureName] = isVersionInRange(feature['version'], feature['version'])
        else:
            minVer, maxVer = feature['versions']
            map_[featureName] = isVersionInRange(minVer, maxVer)

    def supportFeature(featureName):
        return map_.get(featureName, False)

    return supportFeature


# Registry object
class Registry:
    """Namespace object exposing minecraft-data collections + prismarine-registry helpers.

    Attribute access mirrors node minecraft-data (``registry.blocksByName``); missing
    datasets are ``None``. ``registry.version`` is a :class:`Version`.
    """

    # Collections that should never raise AttributeError even if absent.
    _KNOWN = (
        'blocks', 'blocksByName', 'blocksArray', 'blocksByStateId', 'blockMappings',
        'blockStates', 'blockCollisionShapes', 'biomes', 'biomesByName', 'biomesArray',
        'items', 'itemsByName', 'itemsArray', 'foods', 'foodsByName', 'foodsArray',
        'recipes', 'instruments', 'instrumentsArray', 'materials', 'enchantments',
        'enchantmentsByName', 'enchantmentsArray', 'mobs', 'objects', 'entities',
        'entitiesByName', 'entitiesArray', 'windows', 'windowsByName', 'windowsArray',
        'protocol', 'protocolComments', 'defaultSkin', 'effects', 'effectsByName',
        'effectsArray', 'attributes', 'attributesByName', 'attributesArray', 'particles',
        'particlesByName', 'particlesArray', 'language', 'blockLoot', 'blockLootArray',
        'entityLoot', 'entityLootArray', 'commands', 'loginPacket', 'mapIcons',
        'mapIconsByName', 'mapIconsArray', 'tints', 'sounds', 'soundsByName', 'soundsArray',
    )

    def __getattr__(self, name):
        # Only reached when the attribute wasn't set on the instance.
        if name in self._KNOWN:
            return None
        raise AttributeError(name)

    def isNewerOrEqualTo(self, version):
        return self.version['>='](version)

    def isOlderThan(self, version):
        return self.version['<'](version)


def _mcDataToNode(mcData, registry):
    idx = _build_indexes(mcData)
    r = registry
    r.blocks = idx['blocksById']
    r.blocksByName = idx['blocksByName']
    r.blocksArray = mcData.get('blocks')
    r.blocksByStateId = idx['blocksByStateId']
    r.blockMappings = mcData.get('blockMappings')
    r.blockStates = mcData.get('blockStates')
    r.blockCollisionShapes = mcData.get('blockCollisionShapes')

    r.biomes = idx['biomesById']
    r.biomesByName = idx['biomesByName']
    r.biomesArray = mcData.get('biomes')

    r.items = idx['itemsById']
    r.itemsByName = idx['itemsByName']
    r.itemsArray = mcData.get('items')

    r.foods = idx['foodsById']
    r.foodsByName = idx['foodsByName']
    r.foodsArray = mcData.get('foods')

    r.recipes = mcData.get('recipes')

    r.instruments = idx['instrumentsById']
    r.instrumentsArray = mcData.get('instruments')

    r.materials = mcData.get('materials')

    r.enchantments = idx['enchantmentsById']
    r.enchantmentsByName = idx['enchantmentsByName']
    r.enchantmentsArray = mcData.get('enchantments')

    r.mobs = idx['mobsById']
    r.objects = idx['objectsById']
    r.entities = idx['entitiesById']
    r.entitiesByName = idx['entitiesByName']
    r.entitiesArray = mcData.get('entities')

    r.windows = idx['windowsById']
    r.windowsByName = idx['windowsByName']
    r.windowsArray = mcData.get('windows')

    r.protocol = mcData.get('protocol')
    r.protocolComments = mcData.get('protocolComments')

    r.defaultSkin = mcData.get('steve')

    r.effects = idx['effectsById']
    r.effectsByName = idx['effectsByName']
    r.effectsArray = mcData.get('effects')

    r.attributes = idx['attributesByResource']
    r.attributesByName = idx['attributesByName']
    r.attributesArray = mcData.get('attributes')

    r.particles = idx['particlesById']
    r.particlesByName = idx['particlesByName']
    r.particlesArray = mcData.get('particles')

    r.language = mcData.get('language')

    r.blockLoot = idx['blockLootByName']
    r.blockLootArray = mcData.get('blockLoot')

    r.entityLoot = idx['entityLootByName']
    r.entityLootArray = mcData.get('entityLoot')

    r.commands = mcData.get('commands')

    r.loginPacket = mcData.get('loginPacket')

    r.mapIcons = idx['mapIconsById']
    r.mapIconsByName = idx['mapIconsByName']
    r.mapIconsArray = mcData.get('mapIcons')

    r.tints = mcData.get('tints')

    r.sounds = idx['soundsById']
    r.soundsByName = idx['soundsByName']
    r.soundsArray = mcData.get('sounds')


# prismarine-registry pc/transforms.js
def _networkBiomesToMcDataSchema(biome, registry):
    name = biome['name'].replace('minecraft:', '')
    equivalent = (registry.biomesByName or {}).get(name, {})
    element = biome['element']
    element.update(equivalent)
    element.update({
        'id': biome['id'],
        'name': name,
        'category': element.get('category'),
        'temperature': element.get('temperature'),
        'depth': element.get('depth'),
        'scale': element.get('scale'),
        'precipitation': element.get('precipitation'),
        'rainfall': element.get('downfall'),
    })
    return element


def _mcDataSchemaToNetworkBiomes(dynBiomeData, registry):
    ret = []
    if not dynBiomeData:
        for biome in (registry.biomesArray or []):
            ret.append({
                'name': nbt.string('minecraft:' + biome['name']),
                'id': nbt.int(biome['id']),
                'element': nbt.comp({
                    'depth': nbt.float(biome.get('depth')),
                    'scale': nbt.float(biome.get('scale')),
                    'category': nbt.string(biome.get('category')),
                    'temperature': nbt.float(biome.get('temperature')),
                    'precipitation': nbt.string(biome.get('precipitation')),
                    'downfall': nbt.float(biome.get('rainfall')),
                    'effects': {
                        'sky_color': nbt.int(biome.get('color')),
                    },
                }),
            })
    else:
        for biome in dynBiomeData:
            oldEffects = {}
            for k, v in biome['effects'].items():
                oldEffects[k] = nbt.int(v)
            element = {
                'depth': nbt.float(biome.get('depth')),
                'scale': nbt.float(biome.get('scale')),
                'category': nbt.string(biome.get('category')),
                'temperature': nbt.float(biome.get('temperature')),
                'precipitation': nbt.string(biome.get('precipitation')),
                'downfall': nbt.float(biome.get('rainfall')),
            }
            effects = dict(oldEffects)
            mood = biome.get('effects', {}).get('mood_sound')
            if mood:
                effects['mood_sound'] = nbt.comp({
                    'tick_delay': nbt.int(mood['tick_delay']),
                    'offset': nbt.double(mood['offset']),
                    'sound': nbt.string(mood['sound']),
                    'block_search_extent': nbt.int(mood['block_search_extent']),
                })
            element['effects'] = nbt.comp(effects)
            ret.append({
                'name': nbt.string('minecraft:' + biome['name']),
                'id': nbt.int(biome['id']),
                'element': nbt.comp(element),
            })
    return ret


# prismarine-registry pc/index.js  (loadDimensionCodec / writeDimensionCodec)
def _attach_pc(registry):
    state = {'hasDynamicDimensionData': False}

    def _handle_chat_type(chat):
        registry.chatFormattingById = {}
        registry.chatFormattingByName = {}
        for chatType in chat:
            element = chatType.get('element', {})
            chat_el = element.get('chat', {}) if element else {}
            d = chat_el.get('decoration', chat_el) if isinstance(chat_el, dict) else None
            if not d:
                continue
            language = registry.language or {}
            n = {
                'id': chatType['id'],
                'name': chatType['name'],
                'formatString': language.get(d['translation_key'], d['translation_key']),
                'parameters': d.get('parameters'),
            }
            if registry.supportFeature('incrementedChatType'):
                registry.chatFormattingById[chatType['id'] + 1] = n
            else:
                registry.chatFormattingById[chatType['id']] = n
            registry.chatFormattingByName[chatType['name']] = n

    def _handle_dimension_type(dimensions):
        registry.dimensionsById = {}
        registry.dimensionsByName = {}
        registry.dimensionsArray = []
        for entry in dimensions:
            name = entry['name']
            id = entry['id']
            element = entry['element']
            n = name.replace('minecraft:', '')
            d = {'name': n, 'minY': element.get('min_y'), 'height': element.get('height')}
            registry.dimensionsById[id] = d
            registry.dimensionsByName[n] = d
            registry.dimensionsArray.append(d)

    def _handle_worldgen_biome(biomes):
        # JS: data.biomes = [] then sparse `data.biomes[id] = element` (auto-growing
        # array). registry.biomes is a dict everywhere else in this port (see
        # _mcDataToNode), and a dict tolerates sparse/non-contiguous ids the same way.
        registry.biomes = {}
        registry.biomesByName = {}
        registry.biomesArray = []
        for e in biomes:
            _networkBiomesToMcDataSchema(e, registry)
        allBiomes = []
        for entry in biomes:
            name = entry['name']
            id = entry['id']
            element = entry['element']
            registry.biomes[id] = element
            registry.biomesByName[name] = element
            allBiomes.append(element)
        registry.biomesArray = allBiomes
        state['hasDynamicDimensionData'] = True

    def loadDimensionCodec(codec):
        handlers = {
            'chat_type': _handle_chat_type,
            'dimension_type': _handle_dimension_type,
            'worldgen/biome': _handle_worldgen_biome,
        }
        if registry.supportFeature('segmentedRegistryCodecData'):
            # 1.20.5+ - dimension data separated outside NBT, sent through multiple
            # registry_data { id: registryName, entries: [key, registryData] } packets
            entries = [{'id': ix, 'name': e['key'], 'element': nbt.simplify(e['value'])}
                       for ix, e in enumerate(codec['entries'])]
            key = codec['id'].replace('minecraft:', '')
            handler = handlers.get(key)
            if handler:
                handler(entries)
        else:
            dimensionCodec = nbt.simplify(codec)
            for codecName in dimensionCodec:
                handler = handlers.get(codecName.replace('minecraft:', ''))
                if handler:
                    handler(dimensionCodec[codecName]['value'])

    def writeDimensionCodec():
        codec = {}
        loginPacket = registry.loginPacket or {}
        if registry.version['<']('1.16'):
            return codec  # no dimension codec in 1.15
        elif registry.version['<']('1.16.2'):
            return loginPacket.get('dimensionCodec')
        elif registry.version['<']('1.20.5'):
            if getattr(registry, 'dimensionsArray', None):
                codec['minecraft:dimension_type'] = nbt.comp({
                    'type': nbt.string('minecraft:dimension_type'),
                    'value': nbt.list(nbt.comp([
                        {
                            'name': dimension['name'],
                            'id': dimension.get('id'),
                            'element': {'min_y': dimension['minY']},
                        }
                        for dimension in registry.dimensionsArray
                    ])),
                })
            else:
                codec['minecraft:dimension_type'] = \
                    loginPacket.get('dimensionCodec', {}).get('value', {}).get('minecraft:dimension_type')

            dyn = registry.biomesArray if state['hasDynamicDimensionData'] else None
            codec['minecraft:worldgen/biome'] = nbt.comp({
                'type': nbt.string('minecraft:worldgen/biome'),
                'value': nbt.list(nbt.comp(_mcDataSchemaToNetworkBiomes(dyn, registry))),
            })
            dimCodec = loginPacket.get('dimensionCodec') or {}
            codec['minecraft:chat_type'] = (dimCodec.get('value') or {}).get('minecraft:chat_type')
            return nbt.comp(codec)
        else:
            if getattr(registry, 'dimensionsArray', None):
                codec['minecraft:dimension_type'] = {
                    'id': 'minecraft:dimension_type',
                    'entries': [
                        {'key': dimension['name'], 'value': nbt.comp({'min_y': dimension['minY']})}
                        for dimension in registry.dimensionsArray
                    ],
                }
            else:
                codec['minecraft:dimension_type'] = \
                    (loginPacket.get('dimensionCodec') or {}).get('minecraft:dimension_type')

            dyn = registry.biomesArray if state['hasDynamicDimensionData'] else None
            codec['minecraft:worldgen/biome'] = {
                'id': 'minecraft:worldgen/biome',
                'entries': nbt.comp(_mcDataSchemaToNetworkBiomes(dyn, registry)),
            }
            codec['minecraft:chat_type'] = (loginPacket.get('dimensionCodec') or {}).get('minecraft:chat_type')
            return codec

    registry.loadDimensionCodec = loadDimensionCodec
    registry.writeDimensionCodec = writeDimensionCodec


# public entry point
_cache = {}


def load_registry(mcVersion, preNetty=False):
    """Return a :class:`Registry` for the given Minecraft version string
    (e.g. ``'1.18.2'``) or protocol number. Cached per resolved major version."""
    mcVersion = str(mcVersion).replace('pe_', 'bedrock_')
    majorVersion = _toMajor(mcVersion, preNetty)
    if majorVersion is None or majorVersion.majorVersion is None:
        raise ValueError('Do not have data for ' + str(mcVersion))

    cachedName = f'{majorVersion.type}_{majorVersion.majorVersion}_{majorVersion.dataVersion}'
    if cachedName in _cache:
        return _cache[cachedName]

    mcData = _grab_mcdata(majorVersion.type, majorVersion.majorVersion)
    if mcData is None:
        raise ValueError('Do not have data for ' + str(mcVersion))

    registry = Registry()
    _mcDataToNode(mcData, registry)
    registry.type = majorVersion.type
    # Merge version.json fields onto the Version object (Object.assign(majorVersion, version))
    versionData = mcData.get('version', {})
    for k, v in versionData.items():
        setattr(majorVersion, k, v)
    registry.version = majorVersion
    registry.supportFeature = _make_support_feature(majorVersion, _protocolVersions[majorVersion.type])

    _cache[cachedName] = registry

    # prismarine-registry pc extras (loadDimensionCodec / writeDimensionCodec)
    if not mcVersion.startswith('bedrock_'):
        _attach_pc(registry)

    return registry


# JS-style alias
loader = load_registry


# prismarine-registry exposes the version indexes as module attributes
versions = _protocolVersions
versionsByMinecraftVersion = _versionsByMinecraftVersion
preNettyVersionsByProtocolVersion = _preNettyVersionsByProtocolVersion
postNettyVersionsByProtocolVersion = _postNettyVersionsByProtocolVersion
