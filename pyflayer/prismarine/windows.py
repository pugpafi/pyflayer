# Ported from prismarine-windows@2.
import json
import math
import weakref
from types import SimpleNamespace

from pyflayer.events import EventEmitter

__all__ = ['loader']

_cache = weakref.WeakKeyDictionary()


def _prop(obj, key, default=None):
    """Read a field from a JS-style plain object (click objects): dict or attributes."""
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _nbt_equal(a, b):
    # JS: JSON.stringify(nbt) === JSON.stringify(item.nbt)
    try:
        return json.dumps(a, default=str) == json.dumps(b, default=str)
    except (TypeError, ValueError):
        return a == b


def _make_window_class(Item, registry):
    # JS: module.exports = (Item, registry) => class Window extends EventEmitter { ... }

    class Window(EventEmitter):
        def __init__(self, id, type, title, slotCount,
                     inventorySlotsRange=None,
                     craftingResultSlot=-1,
                     requiresConfirmation=True):
            super().__init__()
            if inventorySlotsRange is None:
                inventorySlotsRange = {'start': 27, 'end': 62}
            self.id = id
            self.type = type
            self.title = title
            self.slots = [None] * slotCount
            self.inventoryStart = inventorySlotsRange['start']
            self.inventoryEnd = inventorySlotsRange['end'] + 1
            self.hotbarStart = self.inventoryEnd - 9
            self.craftingResultSlot = craftingResultSlot
            self.requiresConfirmation = requiresConfirmation
            # in vanilla client, this is the item you are holding with the
            # mouse cursor
            self.selectedItem = None

        def acceptClick(self, click, gamemode=0):
            mode = _prop(click, 'mode')
            slot = _prop(click, 'slot')
            mouseButton = _prop(click, 'mouseButton')
            assert (
                (0 <= mode <= 6) and
                (0 <= mouseButton <= 8) and
                ((0 <= slot < self.inventoryEnd) or slot == -999 or
                 (self.type == 'minecraft:inventory' and slot == 45))
            ), 'invalid operation'

            if mode == 0:
                assert mouseButton <= 1, 'invalid operation'
                return self.mouseClick(click)
            elif mode == 1:
                assert mouseButton <= 1, 'invalid operation'
                return self.shiftClick(click)
            elif mode == 2:
                assert mouseButton <= 8, 'invalid operation'
                return self.numberClick(click)
            elif mode == 3:
                assert mouseButton == 2, 'invalid operation'
                return self.middleClick(click, gamemode)
            elif mode == 4:
                assert mouseButton <= 1, 'invalid operation'
                return self.dropClick(click)
            elif mode == 5:
                assert mouseButton in (1, 5, 9, 2, 6, 10), 'invalid operation'
                return self.dragClick(click, gamemode)
            elif mode == 6:
                assert mouseButton == 0, 'invalid operation'
                return self.doubleClick(click)

        def mouseClick(self, click):
            slot = _prop(click, 'slot')
            mouseButton = _prop(click, 'mouseButton')
            if slot == -999:
                self.dropSelectedItem(mouseButton == 0)
            else:
                item = _prop(click, 'item')
                if mouseButton == 0:  # left click
                    if item is not None and self.selectedItem is not None:
                        if Item.equal(item, self.selectedItem, False):
                            if slot == self.craftingResultSlot:
                                maxTransferrable = self.selectedItem.stackSize - self.selectedItem.count
                                if item.count > maxTransferrable:
                                    self.selectedItem.count += maxTransferrable
                                    item.count -= maxTransferrable
                                elif item.count <= maxTransferrable:
                                    self.selectedItem.count += item.count
                                    self.updateSlot(item.slot, None)
                            else:
                                self.fillSlotWithSelectedItem(item, True)
                        else:
                            self.swapSelectedItem(slot, item)

                        return [slot]
                    elif self.selectedItem is not None or item is not None:
                        self.swapSelectedItem(slot, item)

                        return [slot]
                elif mouseButton == 1:  # right click
                    if self.selectedItem is not None:
                        if item is not None:
                            if Item.equal(item, self.selectedItem, False):
                                self.fillSlotWithSelectedItem(item, False)
                            else:
                                self.swapSelectedItem(slot, item)
                        else:
                            item = Item(self.selectedItem.type, 0, self.selectedItem.metadata, self.selectedItem.nbt)
                            self.updateSlot(slot, item)
                            self.fillSlotWithSelectedItem(item, False)

                        return [slot]
                    elif item is not None and slot != self.craftingResultSlot:
                        self.splitSlot(item)

                        return [slot]

            return []

        def shiftClick(self, click):
            item = _prop(click, 'item')
            if item is None:
                return
            slot = _prop(click, 'slot')
            if self.type == 'minecraft:inventory':
                if slot < self.inventoryStart:
                    self.fillAndDump(item, self.inventoryStart, self.inventoryEnd, slot == self.craftingResultSlot)
                else:
                    if self.inventoryStart <= slot < self.inventoryEnd - 10:
                        self.fillAndDump(item, self.hotbarStart, self.inventoryEnd)
                    else:
                        self.fillAndDump(item, self.inventoryStart, self.inventoryEnd)
            else:
                if slot < self.inventoryStart:
                    self.fillAndDump(item, self.inventoryStart, self.inventoryEnd,
                                     self.craftingResultSlot == -1 or slot == self.craftingResultSlot)
                else:
                    self.fillAndDump(item, 0, self.inventoryStart - 1)

        def numberClick(self, click):
            if self.selectedItem is not None:
                return
            item = _prop(click, 'item')
            slot = _prop(click, 'slot')
            mouseButton = _prop(click, 'mouseButton')
            hotbarSlot = self.hotbarStart + mouseButton
            itemAtHotbarSlot = self.slots[hotbarSlot]
            if Item.equal(item, itemAtHotbarSlot) and (item is not None and item.slot == hotbarSlot):
                return
            if item is not None:
                if itemAtHotbarSlot is not None:
                    if (self.type == 'minecraft:inventory' or registry.version >= '1.9') and slot != self.craftingResultSlot:
                        self.updateSlot(slot, itemAtHotbarSlot)
                        self.updateSlot(hotbarSlot, item)
                    else:
                        self.dumpItem(itemAtHotbarSlot, self.hotbarStart, self.inventoryEnd)
                        if self.slots[hotbarSlot] is not None:
                            self.dumpItem(itemAtHotbarSlot, self.inventoryStart, self.hotbarStart - 1)
                        if self.slots[hotbarSlot] is None:
                            self.updateSlot(item.slot, None)
                            self.updateSlot(hotbarSlot, item)
                            slots = self.findItemsRange(self.hotbarStart, self.inventoryEnd, itemAtHotbarSlot.type,
                                                        itemAtHotbarSlot.metadata, True, itemAtHotbarSlot.nbt)
                            slots.extend(self.findItemsRange(self.inventoryStart, self.hotbarStart - 1, itemAtHotbarSlot.type,
                                                             itemAtHotbarSlot.metadata, True, itemAtHotbarSlot.nbt))
                            slots = [s for s in slots if s.slot != itemAtHotbarSlot.slot]
                            self.fillSlotsWithItem(slots, itemAtHotbarSlot)
                else:
                    self.updateSlot(item.slot, None)
                    self.updateSlot(hotbarSlot, item)
            elif itemAtHotbarSlot is not None and slot != self.craftingResultSlot:
                self.updateSlot(slot, itemAtHotbarSlot)
                self.updateSlot(hotbarSlot, None)

        def middleClick(self, click, gamemode):
            if self.selectedItem is not None:
                return []
            item = _prop(click, 'item')
            if gamemode == 1 and item is not None:
                self.selectedItem = Item(item.type, item.stackSize, item.metadata, item.nbt)
            return []

        def dropClick(self, click):
            item = _prop(click, 'item')
            if self.selectedItem is not None or item is None:
                return []
            slot = _prop(click, 'slot')
            mouseButton = _prop(click, 'mouseButton')
            if mouseButton == 0:
                item.count -= 1
                if item.count == 0:
                    self.updateSlot(slot, None)
                return [slot]
            elif mouseButton == 1:
                self.updateSlot(slot, None)
                return [slot]

        def dragClick(self, click, gamemode):
            # unimplemented (also unimplemented in prismarine-windows 2.9.0)
            raise AssertionError('unimplemented')

        def doubleClick(self, click):
            # unimplemented (also unimplemented in prismarine-windows 2.9.0)
            raise AssertionError('unimplemented')

        def fillAndDump(self, item, start, end, lastToFirst=False):
            self.fillSlotsWithItem(
                self.findItemsRange(start, end, item.type, item.metadata, True, item.nbt, True),
                item, lastToFirst)
            if self.slots[item.slot] is not None:
                self.dumpItem(item, start, end, lastToFirst)

        def fillSlotsWithItem(self, slots, item, lastToFirst=False):
            while slots and item.count:
                self.fillSlotWithItem(slots.pop() if lastToFirst else slots.pop(0), item)

        def fillSlotWithItem(self, itemToFill, itemToTake):
            newCount = itemToFill.count + itemToTake.count
            leftover = newCount - itemToFill.stackSize
            if leftover <= 0:
                itemToFill.count = newCount
                itemToTake.count = 0
                self.updateSlot(itemToTake.slot, None)
            else:
                itemToFill.count = itemToFill.stackSize
                itemToTake.count = leftover

        def fillSlotWithSelectedItem(self, item, untilFull):
            if untilFull:
                newCount = item.count + self.selectedItem.count
                leftover = newCount - item.stackSize
                if leftover <= 0:
                    item.count = newCount
                    self.selectedItem = None
                else:
                    item.count = item.stackSize
                    self.selectedItem.count = leftover
            else:
                if item.count + 1 <= item.stackSize:
                    item.count += 1
                    self.selectedItem.count -= 1
                    if self.selectedItem.count == 0:
                        self.selectedItem = None

        def dumpItem(self, item, start, end, lastToFirst=False):
            emptySlot = self.lastEmptySlotRange(start, end) if lastToFirst else self.firstEmptySlotRange(start, end)
            if emptySlot is not None and emptySlot != self.craftingResultSlot:
                slot = item.slot
                self.updateSlot(emptySlot, item)
                self.updateSlot(slot, None)

        def splitSlot(self, item):
            if item is None:
                return
            self.selectedItem = Item(item.type, math.ceil(item.count / 2), item.metadata, item.nbt)
            item.count -= self.selectedItem.count
            if item.count == 0:
                self.updateSlot(item.slot, None)

        def swapSelectedItem(self, slot, item):
            self.updateSlot(slot, self.selectedItem)
            self.selectedItem = item

        def dropSelectedItem(self, untilEmpty):
            # JS: if (untilEmpty || --this.selectedItem.count === 0) this.selectedItem = null
            if untilEmpty:
                self.selectedItem = None
            else:
                self.selectedItem.count -= 1
                if self.selectedItem.count == 0:
                    self.selectedItem = None

        def updateSlot(self, slot, newItem):
            if newItem is not None:
                newItem.slot = slot
            oldItem = self.slots[slot]
            self.slots[slot] = newItem

            self.emit('updateSlot', slot, oldItem, newItem)
            self.emit(f'updateSlot:{slot}', oldItem, newItem)

        def findItemsRange(self, start, end, itemType, metadata, notFull, nbt, withoutCraftResultSlot=False):
            items = []
            while start < end:
                item = self.findItemRange(start, end, itemType, metadata, notFull, nbt, withoutCraftResultSlot)
                if item is None:
                    break
                start = item.slot + 1
                items.append(item)
            return items

        def findItemRange(self, start, end, itemType, metadata=None, notFull=None, nbt=None, withoutCraftResultSlot=False):
            assert itemType is not None
            for i in range(start, end):
                item = self.slots[i]
                if (
                        item is not None and itemType == item.type and
                        (metadata is None or metadata == item.metadata) and
                        (not notFull or item.count < item.stackSize) and
                        (nbt is None or _nbt_equal(nbt, item.nbt)) and
                        not (item.slot == self.craftingResultSlot and withoutCraftResultSlot)):
                    return item
            return None

        def findItemRangeName(self, start, end, itemName, metadata=None, notFull=None):
            assert itemName is not None
            for i in range(start, end):
                item = self.slots[i]
                if (item is not None and itemName == item.name and
                        (metadata is None or metadata == item.metadata) and
                        (not notFull or item.count < item.stackSize)):
                    return item
            return None

        def findInventoryItem(self, item, metadata=None, notFull=None):
            assert item is None or isinstance(item, (int, str)), 'No valid type given'
            if isinstance(item, int) and not isinstance(item, bool):
                return self.findItemRange(self.inventoryStart, self.inventoryEnd, item, metadata, notFull)
            return self.findItemRangeName(self.inventoryStart, self.inventoryEnd, item, metadata, notFull)

        def findContainerItem(self, item, metadata=None, notFull=None):
            assert item is None or isinstance(item, (int, str)), 'No valid type given'
            if isinstance(item, int) and not isinstance(item, bool):
                return self.findItemRange(0, self.inventoryStart, item, metadata, notFull)
            return self.findItemRangeName(0, self.inventoryStart, item, metadata, notFull)

        def firstEmptySlotRange(self, start, end):
            for i in range(start, end):
                if self.slots[i] is None:
                    return i
            return None

        def lastEmptySlotRange(self, start, end):
            # note: the range is inclusive of `end` here (matches the JS source);
            # an out-of-range index is skipped, like `undefined === null` in JS
            for i in range(end, start - 1, -1):
                if 0 <= i < len(self.slots) and self.slots[i] is None:
                    return i
            return None

        def firstEmptyHotbarSlot(self):
            return self.firstEmptySlotRange(self.hotbarStart, self.inventoryEnd)

        def firstEmptyContainerSlot(self):
            return self.firstEmptySlotRange(0, self.inventoryStart)

        def firstEmptyInventorySlot(self, hotbarFirst=True):
            if hotbarFirst:
                slot = self.firstEmptyHotbarSlot()
                if slot is not None:
                    return slot
            return self.firstEmptySlotRange(self.inventoryStart, self.inventoryEnd)

        def sumRange(self, start, end):
            sum_ = 0
            for i in range(start, end):
                item = self.slots[i]
                if item is not None:
                    sum_ += item.count
            return sum_

        def countRange(self, start, end, itemType, metadata=None):
            sum_ = 0
            for i in range(start, end):
                item = self.slots[i]
                if (item is not None and itemType == item.type and
                        (metadata is None or item.metadata == metadata)):
                    sum_ += item.count
            return sum_

        def itemsRange(self, start, end):
            results = []
            for i in range(start, end):
                item = self.slots[i]
                if item is not None:
                    results.append(item)
            return results

        def count(self, itemType, metadata=None):
            itemType = int(itemType)  # allow input to be string
            return self.countRange(self.inventoryStart, self.inventoryEnd, itemType, metadata)

        def items(self):
            return self.itemsRange(self.inventoryStart, self.inventoryEnd)

        def containerCount(self, itemType, metadata=None):
            itemType = int(itemType)  # allow input to be string
            return self.countRange(0, self.inventoryStart, itemType, metadata)

        def containerItems(self):
            return self.itemsRange(0, self.inventoryStart)

        def emptySlotCount(self):
            count = 0
            for i in range(self.inventoryStart, self.inventoryEnd):
                if self.slots[i] is None:
                    count += 1
            return count

        def transactionRequiresConfirmation(self, click):
            return self.requiresConfirmation

        def clear(self, blockId=None, count=None):
            clearedCount = 0

            def iterLoop(currSlot):
                nonlocal clearedCount
                if currSlot is None or (blockId and currSlot.type != blockId):
                    return False
                blocksNeeded = None if count is None else count - clearedCount
                if count and currSlot.count > blocksNeeded:  # stack is bigger then needed
                    clearedCount += blocksNeeded
                    self.updateSlot(currSlot.slot, Item(blockId, currSlot.count - blocksNeeded, currSlot.metadata, currSlot.nbt))
                else:  # stack is just big enough or too little items to finish counter
                    clearedCount += currSlot.count
                    self.updateSlot(currSlot.slot, None)
                if count == clearedCount:
                    return True  # we have enough items
                return False

            for i in range(self.inventoryEnd, self.hotbarStart - 1, -1):
                # slots[inventoryEnd] can be out of range (undefined in JS)
                currSlot = self.slots[i] if 0 <= i < len(self.slots) else None
                if iterLoop(currSlot):
                    break

            if clearedCount != count:
                for i in range(self.inventoryStart, self.hotbarStart):
                    if iterLoop(self.slots[i]):
                        break

            return clearedCount

        # JS: instance fields aliasing acceptClick
        acceptOutsideWindowClick = acceptClick
        acceptInventoryClick = acceptClick
        acceptNonInventorySwapAreaClick = acceptClick
        acceptSwapAreaLeftClick = acceptClick
        acceptSwapAreaRightClick = acceptClick
        acceptCraftingClick = acceptClick

    return Window


def loader(registryOrVersion):
    registry = registryOrVersion
    if isinstance(registryOrVersion, str):
        from pyflayer.registry import load_registry
        registry = load_registry(registryOrVersion)

    try:
        cached = _cache.get(registry)
    except TypeError:
        cached = None
    if cached is not None:
        return cached

    from pyflayer.prismarine import item as _item
    Item = _item.loader(registry)
    Window = _make_window_class(Item, registry)

    windows = {}
    if registry.supportFeature('village&pillageInventoryWindows'):
        # https://wiki.vg/Inventory
        protocolId = -1

        def w(invStart, invEnd, slots, craft, requireConfirmation=True):
            # JS: { type: protocolId++, inventory: {...}, slots, craft, requireConfirmation }
            nonlocal protocolId
            info = {
                'type': protocolId,
                'inventory': {'start': invStart, 'end': invEnd},
                'slots': slots,
                'craft': craft,
                'requireConfirmation': requireConfirmation
            }
            protocolId += 1
            return info

        windows['minecraft:inventory'] = w(9, 44, 46, 0)
        windows['minecraft:generic_9x1'] = w(1 * 9, 1 * 9 + 35, 1 * 9 + 36, -1)
        windows['minecraft:generic_9x2'] = w(2 * 9, 2 * 9 + 35, 2 * 9 + 36, -1)
        windows['minecraft:generic_9x3'] = w(3 * 9, 3 * 9 + 35, 3 * 9 + 36, -1)
        windows['minecraft:generic_9x4'] = w(4 * 9, 4 * 9 + 35, 4 * 9 + 36, -1)
        windows['minecraft:generic_9x5'] = w(5 * 9, 5 * 9 + 35, 5 * 9 + 36, -1)
        windows['minecraft:generic_9x6'] = w(6 * 9, 6 * 9 + 35, 6 * 9 + 36, -1)
        windows['minecraft:generic_3x3'] = w(3 * 3, 3 * 3 + 35, 3 * 3 + 36, -1)
        if registry.version >= '1.20.3':
            windows['minecraft:crafter_3x3'] = w(10, 45, 46, -1)
        windows['minecraft:anvil'] = w(3, 38, 39, 2)
        windows['minecraft:beacon'] = w(1, 36, 37, -1)
        windows['minecraft:blast_furnace'] = w(3, 38, 39, 2)
        windows['minecraft:brewing_stand'] = w(5, 40, 41, -1)
        windows['minecraft:crafting'] = w(10, 45, 46, 0)
        windows['minecraft:enchantment'] = w(2, 37, 38, -1)
        windows['minecraft:furnace'] = w(3, 38, 39, 2)
        windows['minecraft:grindstone'] = w(3, 38, 39, 2)
        windows['minecraft:hopper'] = w(5, 40, 41, -1)
        windows['minecraft:lectern'] = w(1, 36, 37, -1)
        windows['minecraft:loom'] = w(4, 39, 40, 3)
        windows['minecraft:merchant'] = w(3, 38, 39, 2)
        windows['minecraft:shulker_box'] = w(27, 62, 63, -1)
        if registry.supportFeature('netherUpdateInventoryWindows'):
            windows['minecraft:smithing'] = w(3, 38, 39, 2)
        windows['minecraft:smoker'] = w(3, 38, 39, 2)
        windows['minecraft:cartography'] = w(3, 38, 39, 2)
        windows['minecraft:stonecutter'] = w(2, 37, 38, 1)
    else:
        # https://wiki.vg/index.php?title=Inventory&oldid=14093
        inventorySlots = 46 if registry.supportFeature('shieldSlot') else 45
        windows = {
            'minecraft:inventory': {'type': 'minecraft:inventory', 'inventory': {'start': 9, 'end': 44}, 'slots': inventorySlots, 'craft': 0, 'requireConfirmation': True},
            'minecraft:chest': None,
            'minecraft:crafting_table': {'type': 'minecraft:crafting_table', 'inventory': {'start': 10, 'end': 45}, 'slots': 46, 'craft': 0, 'requireConfirmation': True},
            'minecraft:furnace': {'type': 'minecraft:furnace', 'inventory': {'start': 3, 'end': 38}, 'slots': 39, 'craft': 2, 'requireConfirmation': True},
            'minecraft:dispenser': {'type': 'minecraft:dispenser', 'inventory': {'start': 3 * 3, 'end': 3 * 3 + 35}, 'slots': 3 * 3 + 36, 'craft': -1, 'requireConfirmation': True},
            'minecraft:enchanting_table': {'type': 'minecraft:enchanting_table', 'inventory': {'start': 2, 'end': 37}, 'slots': 38, 'craft': -1, 'requireConfirmation': True},
            'minecraft:brewing_stand': {'type': 'minecraft:brewing_stand', 'inventory': {'start': 5, 'end': 40}, 'slots': 41, 'craft': -1, 'requireConfirmation': True},
            'minecraft:container': None,
            'minecraft:villager': {'type': 'minecraft:villager', 'inventory': {'start': 3, 'end': 38}, 'slots': 39, 'craft': 2, 'requireConfirmation': True},
            'minecraft:beacon': {'type': 'minecraft:beacon', 'inventory': {'start': 1, 'end': 36}, 'slots': 37, 'craft': -1, 'requireConfirmation': True},
            'minecraft:anvil': {'type': 'minecraft:anvil', 'inventory': {'start': 3, 'end': 38}, 'slots': 39, 'craft': 2, 'requireConfirmation': True},
            'minecraft:hopper': {'type': 'minecraft:hopper', 'inventory': {'start': 5, 'end': 40}, 'slots': 41, 'craft': -1, 'requireConfirmation': True},
            'minecraft:dropper': {'type': 'minecraft:dropper', 'inventory': {'start': 3 * 3, 'end': 3 * 3 + 35}, 'slots': 3 * 3 + 36, 'craft': -1, 'requireConfirmation': True},
            'minecraft:shulker_box': {'type': 'minecraft:shulker_box', 'inventory': {'start': 27, 'end': 62}, 'slots': 63, 'craft': -1, 'requireConfirmation': True},
            'EntityHorse': None
        }

    windowByType = {}
    for key, win in windows.items():
        if win:
            windowByType[win['type']] = win
            win['key'] = key

    def createWindow(id, type, title, slotCount=None):
        winData = windowByType.get(type)
        if winData is None:
            winData = windows.get(type)
        if not winData:
            if slotCount is None:
                return None
            winData = {
                'type': type,
                'key': type,
                'inventory': {'start': slotCount, 'end': slotCount + 35},
                'slots': slotCount + 36,
                'craft': -1,
                'requireConfirmation': type != 'minecraft:container'
            }
        slotCount = winData['slots']
        return Window(id, winData['key'], title, slotCount, winData['inventory'], winData['craft'], winData['requireConfirmation'])

    namespace = SimpleNamespace(createWindow=createWindow, Window=Window, windows=windows)
    try:
        _cache[registry] = namespace
    except TypeError:
        pass
    return namespace
