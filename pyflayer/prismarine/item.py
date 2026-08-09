# Ported from prismarine-item@1.17.
#
# - Network item ("notch") forms mirror node-minecraft-protocol field names:
#     pre-1.13:  {blockId, itemCount, itemDamage, nbtData?}
#     1.13.2+:   {present, itemId, itemCount, nbtData?}
#     1.20.5+:   {itemCount, itemId, addedComponentCount, removedComponentCount,
#                 components: [{type, data}], removeComponents: [{type}]}
# - nbt values use the prismarine-nbt shape: {'type': ..., 'name'?: ..., 'value': ...}
# - Bedrock serialization is not supported here.

import copy
import json
import math
from weakref import WeakKeyDictionary

__all__ = ['loader']

_loader_cache = WeakKeyDictionary()


# prismarine-nbt tag helpers (JS: nbt.comp / nbt.string / nbt.int / nbt.short /
# nbt.list). Local so this module does not depend on import order of the
# sibling nbt port.

def _nbt_comp(value, name=None):
    out = {'type': 'compound', 'value': value}
    if name is not None:
        out['name'] = name
    return out


def _nbt_string(value):
    return {'type': 'string', 'value': value}


def _nbt_int(value):
    return {'type': 'int', 'value': value}


def _nbt_short(value):
    return {'type': 'short', 'value': value}


def _nbt_list(value):
    return {'type': 'list', 'value': value}


def _nbt_simplify(node):
    """prismarine-nbt simplify(). Uses pyflayer.prismarine.nbt when available."""
    try:
        from pyflayer.prismarine.nbt import simplify
    except ImportError:
        simplify = None
    if simplify is not None:
        return simplify(node)

    def transform(value, type_):
        if type_ == 'compound':
            return {k: transform(v['value'], v['type']) for k, v in value.items()}
        if type_ == 'list':
            return [transform(v, value['type']) for v in value['value']]
        return value

    return transform(node['value'], node['type'])


def loader(registry):
    """Return the Item class bound to this registry (cached per registry)."""
    try:
        cached = _loader_cache.get(registry)
    except TypeError:
        cached = getattr(registry, '_prismarineItemClass', None)
    if cached is not None:
        return cached

    Item = _make_item_class(registry)

    try:
        _loader_cache[registry] = Item
    except TypeError:
        try:
            registry._prismarineItemClass = Item
        except Exception:
            pass
    return Item


def _registry_type(registry):
    rtype = getattr(registry, 'type', None)
    if rtype is None:
        version = getattr(registry, 'version', None)
        rtype = getattr(version, 'type', None)
    return rtype or 'pc'


def _make_item_class(registry):
    registry_type = _registry_type(registry)

    def support_feature(name):
        return registry.supportFeature(name)

    def has_components_feature():
        # 1.20.5+ ('itemsWithComponents' in minecraft-data features.json).
        # Guarded: registries built from older data files may not know the name.
        try:
            return bool(registry.supportFeature('itemsWithComponents'))
        except Exception:
            return False

    class Item:
        def __init__(self, type, count=None, metadata=None, nbt=None,
                     stackId=None, sentByServer=None):
            # JS: if (type == null) return
            if type is None:
                return

            # JS: if (metadata instanceof Object) { shift args right }
            # (constructor overload: new Item(type, count, nbt))
            if isinstance(metadata, dict):
                sentByServer = stackId
                stackId = nbt
                nbt = metadata
                metadata = 0

            self.type = type
            self.count = count
            self.metadata = 0 if metadata is None else metadata
            self.nbt = nbt if nbt else None

            if has_components_feature():
                self.components = []
                self.removedComponents = []
                self.componentMap = {}

            if registry_type == 'bedrock':
                if stackId is None and not sentByServer:
                    stackId = Item.nextStackId()
                self.stackId = stackId
            else:
                self.stackId = None

            itemEnum = registry.items.get(type) if registry.items else None
            if itemEnum:
                self.name = itemEnum['name']
                self.displayName = itemEnum['displayName']
                self.stackSize = itemEnum['stackSize']
                self.maxDurability = itemEnum.get('maxDurability')

                if 'variations' in itemEnum:
                    variation = next(
                        (v for v in itemEnum['variations'] if v['metadata'] == metadata),
                        None)
                    if variation:
                        self.displayName = variation['displayName']

                if not sentByServer:
                    if (support_feature('explicitMaxDurability') and
                            self.maxDurability and not self.durabilityUsed):
                        self.durabilityUsed = 0
            else:
                self.name = 'unknown'
                self.displayName = 'unknown'
                self.stackSize = 1
                self.maxDurability = None

        # stack ids (bedrock server-authoritative inventories)
        currentStackId = 0

        @staticmethod
        def nextStackId():
            stackId = Item.currentStackId
            Item.currentStackId += 1
            return stackId

        # static helpers
        @staticmethod
        def equal(item1, item2, matchStackSize=True, matchNbt=True):
            if item1 is None and item2 is None:
                return True
            elif item1 is None:
                return False
            elif item2 is None:
                return False
            else:
                return (item1.type == item2.type and
                        item1.metadata == item2.metadata and
                        (item1.count == item2.count if matchStackSize else True) and
                        (json.dumps(getattr(item1, 'nbt', None)) ==
                         json.dumps(getattr(item2, 'nbt', None)) if matchNbt else True))

        @staticmethod
        def toNotch(item, serverAuthoritative=True):
            hasNBT = bool(item is not None and getattr(item, 'nbt', None) and
                          len(item.nbt.get('value') or {}) > 0)

            if registry_type == 'pc':
                if has_components_feature():
                    # 1.20.5+ component-based Slot
                    if not item:
                        # HashedSlot always expects itemId, even for an empty slot.
                        return {'itemCount': 0, 'itemId': 0, 'components': [], 'removeComponents': []}
                    components = getattr(item, 'components', None) or []
                    removedComponents = getattr(item, 'removedComponents', None) or []
                    return {
                        'present': True,
                        'itemCount': item.count,
                        'itemId': item.type,
                        'addedComponentCount': len(components),
                        'removedComponentCount': len(removedComponents),
                        'components': components,
                        'removeComponents': removedComponents
                    }
                elif support_feature('itemSerializationAllowsPresent'):
                    # 1.13.2+
                    if item is None:
                        return {'present': False}
                    notchItem = {
                        'present': True,
                        'itemId': item.type,
                        'itemCount': item.count
                    }
                    if hasNBT:
                        notchItem['nbtData'] = item.nbt
                    return notchItem
                elif support_feature('itemSerializationUsesBlockId'):
                    # pre-1.13
                    if item is None:
                        return {'blockId': -1}
                    notchItem = {
                        'blockId': item.type,
                        'itemCount': item.count,
                        'itemDamage': item.metadata
                    }
                    if hasNBT:
                        notchItem['nbtData'] = item.nbt
                    return notchItem
            elif registry_type == 'bedrock':
                raise NotImplementedError('bedrock item serialization is not ported')
            raise Exception("Don't know how to serialize for this mc version ")

        @staticmethod
        def fromNotch(networkItem, stackId=None):
            if registry_type == 'pc':
                if networkItem.get('present') is False:
                    return None
                if has_components_feature():
                    # 1.20.5+ component-based Slot
                    if networkItem.get('itemCount') == 0:
                        return None
                    item = Item(networkItem['itemId'], networkItem['itemCount'],
                                None, None, None, True)
                    item.components = networkItem.get('components') or []
                    item.removedComponents = networkItem.get('removeComponents') or []
                    item.componentMap = {}
                    for component in item.components:
                        item.componentMap[component['type']] = component
                    # registry-data overrides carried by components
                    if 'max_stack_size' in item.componentMap:
                        item.stackSize = item.componentMap['max_stack_size'].get('data')
                    if 'max_damage' in item.componentMap:
                        item.maxDurability = item.componentMap['max_damage'].get('data')
                    return item
                elif support_feature('itemSerializationWillOnlyUsePresent'):
                    # 1.14+
                    return Item(networkItem['itemId'], networkItem['itemCount'],
                                networkItem.get('nbtData'), None, True)
                elif support_feature('itemSerializationAllowsPresent'):
                    # 1.13.2
                    if networkItem.get('itemId') == -1 or networkItem.get('present') is False:
                        return None
                    return Item(networkItem['itemId'], networkItem['itemCount'],
                                networkItem.get('nbtData'), None, True)
                elif support_feature('itemSerializationUsesBlockId'):
                    # pre-1.13
                    if networkItem.get('blockId') == -1:
                        return None
                    return Item(networkItem['blockId'], networkItem['itemCount'],
                                networkItem.get('itemDamage'),
                                networkItem.get('nbtData'), None, True)
                else:
                    raise Exception('Unknown Minecraft item version')
            elif registry_type == 'bedrock':
                raise NotImplementedError('bedrock item deserialization is not ported')
            raise Exception("Don't know how to deserialize for this mc version")

        # 1.20.5+ component plumbing (internal helper, no JS counterpart)
        def _setComponent(self, componentType, data):
            component = self.componentMap.get(componentType)
            if component is None:
                component = {'type': componentType, 'data': data}
                self.components.append(component)
                self.componentMap[componentType] = component
            else:
                component['data'] = data
            self.removedComponents = [
                c for c in self.removedComponents if c.get('type') != componentType]

        def _getComponentData(self, componentType):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None and componentType in componentMap:
                return componentMap[componentType].get('data')
            return None

        # customName
        @property
        def customName(self):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None and 'custom_name' in componentMap:
                return componentMap['custom_name'].get('data')
            nbt = getattr(self, 'nbt', None)
            if not nbt:
                return None
            display = (nbt.get('value') or {}).get('display')
            if not display:
                return None
            name = (display.get('value') or {}).get('Name')
            return name.get('value') if name else None

        @customName.setter
        def customName(self, newName):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None:
                self._setComponent('custom_name', newName)
                return
            if not getattr(self, 'nbt', None):
                self.nbt = _nbt_comp({}, '')
            if not self.nbt['value'].get('display'):
                self.nbt['value']['display'] = {'type': 'compound', 'value': {}}
            self.nbt['value']['display']['value']['Name'] = _nbt_string(newName)

        # customLore
        @property
        def customLore(self):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None and 'lore' in componentMap:
                return componentMap['lore'].get('data')
            nbt = getattr(self, 'nbt', None)
            if not nbt or not (nbt.get('value') or {}).get('display'):
                return None
            return _nbt_simplify(nbt)['display'].get('Lore')

        @customLore.setter
        def customLore(self, newLore):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None:
                self._setComponent('lore', newLore)
                return
            if not getattr(self, 'nbt', None):
                self.nbt = _nbt_comp({}, '')
            if not self.nbt['value'].get('display'):
                self.nbt['value']['display'] = {'type': 'compound', 'value': {}}
            if support_feature('itemLoreIsAString'):
                lore = _nbt_string(newLore)
            else:
                lore = _nbt_list(_nbt_string(newLore))
            self.nbt['value']['display']['value']['Lore'] = lore

        # repairCost
        @property
        def repairCost(self):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None and 'repair_cost' in componentMap:
                data = componentMap['repair_cost'].get('data')
                return 0 if data is None else data
            nbt = getattr(self, 'nbt', None)
            if not nbt:
                return 0
            repairCost = (nbt.get('value') or {}).get('RepairCost')
            return repairCost.get('value') if repairCost else 0

        @repairCost.setter
        def repairCost(self, newRepairCost):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None:
                self._setComponent('repair_cost', newRepairCost)
                return
            if not getattr(self, 'nbt', None):
                self.nbt = _nbt_comp({}, '')
            self.nbt['value']['RepairCost'] = _nbt_int(newRepairCost)

        # enchants
        @property
        def enchants(self):
            if not self.__dict__:
                return []

            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None:
                # 1.20.5+ : enchantments / stored_enchantments components carry
                # {enchantments: [{id, level}], showInTooltip} (id = registry id)
                component = None
                if self.name == 'enchanted_book' and 'stored_enchantments' in componentMap:
                    component = componentMap['stored_enchantments']
                elif 'enchantments' in componentMap:
                    component = componentMap['enchantments']
                elif 'stored_enchantments' in componentMap:
                    component = componentMap['stored_enchantments']
                if component is None:
                    return []
                data = component.get('data')
                enchList = data.get('enchantments', []) if isinstance(data, dict) else (data or [])
                out = []
                for ench in enchList:
                    enchData = (registry.enchantments or {}).get(ench.get('id'))
                    out.append({
                        'name': enchData['name'] if enchData else None,
                        'lvl': ench.get('level', ench.get('lvl'))
                    })
                return out

            enchantNbtKey = support_feature('nbtNameForEnchant')
            typeOfEnchantLevelValue = support_feature('typeOfValueForEnchantLevel')
            useStoredEnchantments = (support_feature('booksUseStoredEnchantments') and
                                     self.name == 'enchanted_book')
            nbt = getattr(self, 'nbt', None)
            nbtValue = (nbt.get('value') or {}) if nbt else {}

            if typeOfEnchantLevelValue == 'short' and enchantNbtKey == 'ench':
                # pre-1.13: [{id: <short>, lvl: <short>}]
                if useStoredEnchantments and nbtValue.get('StoredEnchantments'):
                    itemEnch = _nbt_simplify(nbt)['StoredEnchantments']
                elif nbtValue.get('ench'):
                    itemEnch = _nbt_simplify(nbt)['ench']
                else:
                    itemEnch = []
                return [{
                    'lvl': ench['lvl'],
                    'name': ((registry.enchantments or {}).get(ench['id']) or {}).get('name') or None
                } for ench in itemEnch]
            elif typeOfEnchantLevelValue == 'string' and enchantNbtKey == 'Enchantments':
                # 1.13+: [{id: 'minecraft:name', lvl: <short>}]
                if useStoredEnchantments and nbtValue.get('StoredEnchantments'):
                    itemEnch = _nbt_simplify(nbt)['StoredEnchantments']
                elif nbtValue.get('Enchantments'):
                    itemEnch = _nbt_simplify(nbt)['Enchantments']
                else:
                    itemEnch = []
                return [{
                    'lvl': ench['lvl'],
                    'name': ench['id'].replace('minecraft:', '', 1)
                            if isinstance(ench['id'], str) else None
                } for ench in itemEnch]
            raise Exception("Don't know how to get the enchants from an item on this mc version")

        @enchants.setter
        def enchants(self, normalizedEnchArray):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None:
                useStored = self.name == 'enchanted_book'
                componentType = 'stored_enchantments' if useStored else 'enchantments'
                data = {
                    'enchantments': [{
                        'id': registry.enchantmentsByName[ench['name']]['id'],
                        'level': ench['lvl']
                    } for ench in normalizedEnchArray],
                    'showInTooltip': True
                }
                self._setComponent(componentType, data)
                return

            enchListName = support_feature('nbtNameForEnchant')
            type_ = support_feature('typeOfValueForEnchantLevel')
            if not type_:
                raise Exception("Don't know the serialized type for enchant level")

            useStoredEnchants = (getattr(self, 'name', None) == 'enchanted_book' and
                                 support_feature('booksUseStoredEnchantments'))
            key = 'StoredEnchantments' if useStoredEnchants else enchListName

            enchs = []
            for ench in normalizedEnchArray:
                if type_ == 'short':
                    value = registry.enchantmentsByName[ench['name']]['id']
                else:
                    value = 'minecraft:' + registry.enchantmentsByName[ench['name']]['name']
                enchs.append({'id': {'type': type_, 'value': value},
                              'lvl': _nbt_short(ench['lvl'])})

            if len(enchs) != 0:
                if not getattr(self, 'nbt', None):
                    self.nbt = _nbt_comp({}, '')
                self.nbt['value'][key] = _nbt_list(_nbt_comp(enchs))
            elif len(self.enchants) != 0:
                # JS quirk preserved: `delete this.nbt?.[key]` deletes from the
                # nbt root (not nbt.value), so this is effectively a no-op.
                if getattr(self, 'nbt', None) is not None:
                    self.nbt.pop(key, None)

        # adventure mode block lists
        @property
        def blocksCanPlaceOn(self):
            nbt = getattr(self, 'nbt', None)
            canPlaceOn = ((nbt.get('value') or {}).get('CanPlaceOn') or {}) if nbt else {}
            blockNames = (canPlaceOn.get('value') or {}).get('value') or []
            return [[name] for name in blockNames]

        @blocksCanPlaceOn.setter
        def blocksCanPlaceOn(self, newBlocks):
            if len(newBlocks) == 0:
                if len(self.blocksCanPlaceOn) != 0:
                    del self.nbt['value']['CanPlaceOn']
                return
            if not getattr(self, 'nbt', None):
                self.nbt = _nbt_comp({}, '')
            blockNames = []
            for block in newBlocks:
                ns, _, name = block.partition(':')
                if not name:
                    name = ns
                    ns = 'minecraft'
                blockNames.append(f'{ns}:{name}')
            self.nbt['value']['CanPlaceOn'] = _nbt_list(_nbt_string(blockNames))

        @property
        def blocksCanDestroy(self):
            nbt = getattr(self, 'nbt', None)
            canDestroy = ((nbt.get('value') or {}).get('CanDestroy') or {}) if nbt else {}
            blockNames = (canDestroy.get('value') or {}).get('value') or []
            return [[name] for name in blockNames]

        @blocksCanDestroy.setter
        def blocksCanDestroy(self, newBlocks):
            if len(newBlocks) == 0:
                if len(self.blocksCanDestroy) != 0:
                    del self.nbt['value']['CanDestroy']
                return
            if not getattr(self, 'nbt', None):
                self.nbt = _nbt_comp({}, '')
            blockNames = []
            for block in newBlocks:
                ns, _, name = block.partition(':')
                if not name:
                    name = ns
                    ns = 'minecraft'
                blockNames.append(f'{ns}:{name}')
            self.nbt['value']['CanDestroy'] = _nbt_list(_nbt_string(blockNames))

        # durability
        @property
        def durabilityUsed(self):
            ret = None

            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None and 'damage' in componentMap:
                ret = componentMap['damage'].get('data')

            if ret is None:
                where = support_feature('whereDurabilityIsSerialized')
                if where == 'Damage':
                    nbt = getattr(self, 'nbt', None)
                    damage = (nbt.get('value') or {}).get('Damage') if nbt else None
                    ret = damage.get('value') if damage else None
                elif where == 'metadata':
                    ret = getattr(self, 'metadata', None)
                elif componentMap is None:
                    raise Exception('unknown durability location')

            if ret is None:
                return 0 if getattr(self, 'maxDurability', None) else None
            return ret

        @durabilityUsed.setter
        def durabilityUsed(self, value):
            componentMap = getattr(self, 'componentMap', None)
            if componentMap is not None:
                self._setComponent('damage', value)
                return
            where = support_feature('whereDurabilityIsSerialized')
            if where == 'Damage':
                if not getattr(self, 'nbt', None):
                    self.nbt = _nbt_comp({}, '')
                self.nbt['value']['Damage'] = _nbt_int(value)
            elif where == 'metadata':
                self.metadata = value
            else:
                raise Exception("Don't know how to set item durability for this mc version")

        # spawn eggs
        @property
        def spawnEggMobName(self):
            if support_feature('spawnEggsHaveSpawnedEntityInName'):
                # 1.13+: the item name is e.g. 'zombie_spawn_egg'
                return self.name.replace('_spawn_egg', '')
            if support_feature('spawnEggsUseInternalIdInNbt'):
                # 1.8: metadata is the entity internal id
                entity = next((o for o in registry.entitiesArray
                               if o.get('internalId') == self.metadata), None)
                return entity['name']
            if support_feature('spawnEggsUseEntityTagInNbt'):
                # 1.9 - 1.12.2: nbt EntityTag.id
                data = _nbt_simplify(self.nbt)
                entityName = data['EntityTag']['id']
                return entityName.replace('minecraft:', '', 1)
            raise Exception("Don't know how to get spawn egg mob name for this mc version")

    # Ported from prismarine-item/lib/anvil.js
    anvil = _make_anvil(registry, Item, registry_type)
    Item.anvil = staticmethod(anvil) if anvil is not None else None

    return Item


# Anvil combine logic (prismarine-item/lib/anvil.js), used by the mineflayer
# anvil plugin: Item.anvil(itemOne, itemTwo, creative, renameText)
#   -> {'xpCost': int, 'item': Item|None, 'usedMats': int|None}

def _make_anvil(registry, Item, registry_type):
    # TODO (upstream): anvil support for bedrock
    if registry_type == 'bedrock':
        return None

    def combine(itemOne, itemTwo, creative, renamedName=None):
        rename = isinstance(renamedName, str)
        data = {'finalEnchs': [], 'fixedDurability': 0, 'usedMats': None}
        onlyRename = False  # to tell if it's just a rename
        if not combinePossible(itemOne, itemTwo) and itemTwo is not None:
            return {'xpCost': 0, 'item': None, 'usedMats': None}
        cost = 0
        if rename:
            onlyRename = True
            renameCost = getRenameCost(itemOne)
            if renameCost == -1:
                return {'xpCost': 0, 'item': None, 'usedMats': None}
            cost += renameCost
        if itemOne.durabilityUsed != 0:
            onlyRename = False
            repair = getRepairCost(itemOne, itemTwo)
            data['fixedDurability'] = repair['fixedDurability']
            data['usedMats'] = repair['usedMats']
            cost += repair['xpLevelCost']
        if itemTwo and (itemTwo.name == itemOne.name or itemTwo.name == 'enchanted_book'):
            onlyRename = False
            combined = combineEnchants(itemOne, itemTwo, creative)
            data['finalEnchs'] = combined['finalEnchs']
            if combined['xpLevelCost'] == 0 and not rename and itemOne.metadata == 0:
                return {'xpCost': 0, 'item': None, 'usedMats': None}  # no change
            cost += combined['xpLevelCost']
        if itemTwo is None and itemOne.customName == renamedName:
            return {'xpCost': 0, 'item': None, 'usedMats': None}  # no change
        cost += itemOne.repairCost + (itemTwo.repairCost if itemTwo is not None else 0)

        if cost > 39 and onlyRename:
            cost = 39
        elif cost >= 40:
            return {'xpCost': 0, 'item': None, 'usedMats': None}  # too expensive

        finalItem = None
        if itemOne:
            finalItem = Item(itemOne.type, itemOne.count, 0,
                             copy.deepcopy(itemOne.nbt), None, True)
            resultDurability = (itemOne.durabilityUsed or 0) - data['fixedDurability']
            repairCost = max(itemOne.repairCost,
                             itemTwo.repairCost if itemTwo is not None else 0) * 2 + 1
            if len(data['finalEnchs']) > 0:
                finalItem.enchants = data['finalEnchs']
            if rename:
                finalItem.customName = renamedName
            finalItem.repairCost = repairCost
            if resultDurability and itemOne.name != 'enchanted_book':
                finalItem.durabilityUsed = resultDurability
        return {'xpCost': cost, 'item': finalItem, 'usedMats': data['usedMats']}

    def combineEnchants(itemOne, itemTwo, creative):
        """xpLevelCost is strictly from combining enchants; finalEnchs is the
        enchant list on the final item."""
        rightIsBook = itemTwo.name == 'enchanted_book'
        finalEnchs = itemOne.enchants
        finalEnchsByName = [x['name'] for x in finalEnchs]
        itemTwoEnch = itemTwo.enchants
        xpLevelCost = 0
        for ench in itemTwoEnch:
            enchOnItemOne = next((x for x in finalEnchs if x['name'] == ench['name']), None)
            enchData = registry.enchantmentsByName[ench['name']]
            exclude = enchData.get('exclude') or []
            maxLevel = enchData['maxLevel']
            category = enchData.get('category')
            weight = enchData['weight']
            multiplier = getMultipliers(weight, rightIsBook)
            if (not (itemOne.name == 'enchanted_book' and rightIsBook) and
                    category not in (registry.itemsByName[itemOne.name].get('enchantCategories') or []) and
                    not creative):
                continue
            elif enchOnItemOne is None:  # first item doesn't have this ench
                exclude = [registry.enchantmentsByName[name]['name'] for name in exclude]
                if any(excludedEnch in finalEnchsByName for excludedEnch in exclude):
                    # has an excluded enchant
                    xpLevelCost += 1
                else:
                    finalLevel = ench['lvl']
                    xpLevelCost += finalLevel * multiplier
                    finalEnchs.append({'name': ench['name'], 'lvl': ench['lvl']})
            else:
                finalLevel = 0
                itemOneLevel = enchOnItemOne['lvl']
                itemTwoLevel = ench['lvl']
                if itemOneLevel == itemTwoLevel:
                    finalLevel = min(itemOneLevel + 1, maxLevel)
                    enchOnItemOne['lvl'] = finalLevel
                elif itemTwoLevel > itemOneLevel:
                    finalLevel = itemTwoLevel
                    enchOnItemOne['lvl'] = finalLevel
                elif itemOneLevel > itemTwoLevel:
                    finalLevel = itemOneLevel
                xpLevelCost += finalLevel * multiplier
        return {'xpLevelCost': xpLevelCost, 'finalEnchs': finalEnchs}

    def getMultipliers(weight, isBook):
        # converts enchant weight to enchant cost multiplier
        itemMultiplier = {10: 1, 5: 2, 2: 4, 1: 8}[weight]
        return max(1, itemMultiplier / 2) if isBook else itemMultiplier

    def getRepairCost(itemOne, itemTwo):
        """xpLevelCost: xp levels used for repair; fixedDurability: durability
        restored; usedMats: number of materials consumed."""
        if itemTwo is None:  # air
            return {'xpLevelCost': 0, 'fixedDurability': 0, 'usedMats': 0}
        elif itemTwo.name == 'enchanted_book':
            return {'xpLevelCost': 0, 'fixedDurability': 0, 'usedMats': 0}

        maxDurability = registry.itemsByName[itemOne.name].get('maxDurability')
        durabilityLost = itemOne.durabilityUsed
        fixMaterials = list(registry.itemsByName[itemOne.name].get('repairWith') or []) + [itemOne.name]
        if itemTwo.name not in fixMaterials and itemOne.name != itemTwo.name:
            # JS returns bare 0 here (destructures to undefined); normalized
            return {'xpLevelCost': 0, 'fixedDurability': 0, 'usedMats': 0}
        results = {'fixedDurability': 0, 'xpLevelCost': 0, 'usedMats': 0}
        if itemTwo.name == itemOne.name:
            possibleFixedDura = math.floor(0.12 * maxDurability) + itemTwo.metadata
            results = {
                'fixedDurability': itemOne.durabilityUsed
                                   if itemOne.metadata < possibleFixedDura else possibleFixedDura,
                'xpLevelCost': 2,
                'usedMats': 1
            }
        elif durabilityLost != 0:
            durabilityFixedPerMat = math.floor(maxDurability * 0.25)
            matsToFullyRepair = math.ceil(durabilityLost / durabilityFixedPerMat)
            if itemTwo.count > matsToFullyRepair:  # take all of itemTwo
                results = {
                    'fixedDurability': maxDurability - itemOne.durabilityUsed,
                    'xpLevelCost': matsToFullyRepair,  # 1 exp lvl per mat used
                    'usedMats': matsToFullyRepair
                }
            elif itemOne and itemTwo:
                results = {
                    'fixedDurability': min(itemOne.durabilityUsed,
                                           durabilityFixedPerMat * itemTwo.count),
                    'xpLevelCost': itemTwo.count,  # 1 exp lvl per mat used
                    'usedMats': itemTwo.count
                }
        return results

    def getRenameCost(item):
        nbt = getattr(item, 'nbt', None)
        repairCost = ((nbt.get('value') or {}).get('RepairCost') or {}) if nbt else {}
        if repairCost.get('value') == 0x7fffffff:
            return -1
        return 1

    def combinePossible(itemOne, itemTwo):
        if not getattr(itemOne, 'name', None) or not getattr(itemTwo, 'name', None):
            return False
        fixMaterials = list(registry.itemsByName[itemOne.name].get('repairWith') or []) + [itemOne.name]
        if itemOne.name != 'enchanted_book':
            fixMaterials = fixMaterials + ['enchanted_book']
        return itemTwo.name in fixMaterials

    return combine
