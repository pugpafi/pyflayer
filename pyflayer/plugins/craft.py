# Ported from mineflayer/lib/plugins/craft.js
import asyncio
import json
import math

from pyflayer.prismarine import item as prismarine_item
from pyflayer.prismarine import recipe as prismarine_recipe
from pyflayer.promise_utils import once


def inject(bot, options=None):
    Item = prismarine_item.loader(bot.registry)
    Recipe = prismarine_recipe.loader(bot.registry).Recipe
    windowCraftingTable = None

    async def craft(recipe, count=None, craftingTable=None):
        nonlocal windowCraftingTable
        assert recipe, 'recipe must be given'
        count = int(1 if count is None else count)
        if recipe.requiresTable and not craftingTable:
            raise Exception('Recipe requires craftingTable, but one was not supplied: ' +
                            json.dumps(recipe, default=lambda o: o.__dict__))

        try:
            for _ in range(count):
                await craftOnce(recipe, craftingTable)

            if windowCraftingTable:
                # JS calls bot.closeWindow synchronously (not awaited); ours is async.
                await bot.closeWindow(windowCraftingTable)
                windowCraftingTable = None
        except Exception as err:
            if windowCraftingTable:
                await bot.closeWindow(windowCraftingTable)
                windowCraftingTable = None
            # JS: throw new Error(err) -- rewraps the error, message is the stringified original
            raise Exception(str(err)) from err

    async def craftOnce(recipe, craftingTable):
        nonlocal windowCraftingTable
        if craftingTable:
            if not windowCraftingTable:
                # JS fires bot.activateBlock without awaiting it, then waits for windowOpen
                fut = asyncio.ensure_future(bot.activateBlock(craftingTable))
                # suppress "exception was never retrieved" for the fire-and-forget call
                fut.add_done_callback(lambda f: f.cancelled() or f.exception())
                window, *_ = await once(bot, 'windowOpen')
                windowCraftingTable = window
            if not windowCraftingTable.type.startswith('minecraft:crafting'):
                raise Exception('crafting: non craftingTable used as craftingTable: ' +
                                str(windowCraftingTable.type))
            await startClicking(recipe, windowCraftingTable, 3, 3)
        else:
            await startClicking(recipe, bot.inventory, 2, 2)

    async def startClicking(recipe, window, w, h):
        # In JS this is a closure inside craftOnce; recipe is passed explicitly here.
        ingredientIndex = 0
        originalSourceSlot = None
        it = None

        def slot(x, y):
            return 1 + x + w * y

        def unusedRecipeSlots():
            result = []
            if recipe.inShape:
                y = 0
                for y in range(len(recipe.inShape)):
                    row = recipe.inShape[y]
                    x = 0
                    for x in range(len(row)):
                        if row[x].id == -1:
                            result.append(slot(x, y))
                    for x in range(len(row), w):
                        result.append(slot(x, y))
                for y in range(len(recipe.inShape), h):
                    for x in range(w):
                        result.append(slot(x, y))
            else:
                for y in range(h):
                    for x in range(w):
                        result.append(slot(x, y))
            return result

        extraSlots = unusedRecipeSlots()

        def incrementShapeIterator():
            it['x'] += 1
            if it['x'] >= len(it['row']):
                it['y'] += 1
                if it['y'] >= len(recipe.inShape):
                    return None
                it['x'] = 0
                it['row'] = recipe.inShape[it['y']]
            return it

        async def nextShapeClick():
            if incrementShapeIterator():
                await clickShape()
            elif not recipe.ingredients:
                await putMaterialsAway()
            else:
                await nextIngredientsClick()

        async def clickShape():
            nonlocal originalSourceSlot
            destSlot = slot(it['x'], it['y'])
            ingredient = it['row'][it['x']]
            if ingredient.id == -1:
                await nextShapeClick()
                return
            if (not window.selectedItem or window.selectedItem.type != ingredient.id or
                    (ingredient.metadata is not None and
                     window.selectedItem.metadata != ingredient.metadata)):
                # we are not holding the item we need. click it.
                sourceItem = window.findInventoryItem(ingredient.id, ingredient.metadata)
                if not sourceItem:
                    raise Exception('missing ingredient')
                if originalSourceSlot is None:
                    originalSourceSlot = sourceItem.slot
                await bot.clickWindow(sourceItem.slot, 0, 0)
            await bot.clickWindow(destSlot, 1, 0)
            await nextShapeClick()

        async def nextIngredientsClick():
            nonlocal ingredientIndex, originalSourceSlot
            ingredient = recipe.ingredients[ingredientIndex]
            destSlot = extraSlots.pop()
            if (not window.selectedItem or window.selectedItem.type != ingredient.id or
                    (ingredient.metadata is not None and
                     window.selectedItem.metadata != ingredient.metadata)):
                # we are not holding the item we need. click it.
                sourceItem = window.findInventoryItem(ingredient.id, ingredient.metadata)
                if not sourceItem:
                    raise Exception('missing ingredient')
                if originalSourceSlot is None:
                    originalSourceSlot = sourceItem.slot
                await bot.clickWindow(sourceItem.slot, 0, 0)
            await bot.clickWindow(destSlot, 1, 0)
            ingredientIndex += 1
            if ingredientIndex < len(recipe.ingredients):
                await nextIngredientsClick()
            else:
                await putMaterialsAway()

        async def putMaterialsAway():
            start = window.inventoryStart
            end = window.inventoryEnd
            await bot.putSelectedItemRange(start, end, window, originalSourceSlot)
            await grabResult()

        async def grabResult():
            assert window.selectedItem is None
            # Causes a double-emit on 1.12+ --nickelpro
            # put the recipe result in the output
            item = Item(recipe.result.id, recipe.result.count, recipe.result.metadata)
            window.updateSlot(0, item)
            await bot.putAway(0)
            await updateOutShape()

        async def updateOutShape():
            if not recipe.outShape:
                for i in range(1, w * h + 1):
                    window.updateSlot(i, None)
                return
            slotsToClick = []
            for y in range(len(recipe.outShape)):
                row = recipe.outShape[y]
                for x in range(len(row)):
                    _slot = slot(x, y)
                    item = None
                    if row[x].id != -1:
                        item = Item(row[x].id, row[x].count, row[x].metadata or None)
                        slotsToClick.append(_slot)
                    window.updateSlot(_slot, item)
            for _slot in slotsToClick:
                await bot.putAway(_slot)

        if recipe.inShape:
            it = {
                'x': 0,
                'y': 0,
                'row': recipe.inShape[0]
            }
            await clickShape()
        else:
            await nextIngredientsClick()

    def recipesFor(itemType, metadata=None, minResultCount=None, craftingTable=None):
        minResultCount = 1 if minResultCount is None else minResultCount
        results = []
        for recipe in Recipe.find(itemType, metadata):
            if requirementsMetForRecipe(recipe, minResultCount, craftingTable):
                results.append(recipe)
        return results

    def recipesAll(itemType, metadata=None, craftingTable=None):
        results = []
        for recipe in Recipe.find(itemType, metadata):
            if not recipe.requiresTable or craftingTable:
                results.append(recipe)
        return results

    def requirementsMetForRecipe(recipe, minResultCount, craftingTable):
        if recipe.requiresTable and not craftingTable:
            return False

        # how many times we have to perform the craft to achieve minResultCount
        craftCount = math.ceil(minResultCount / recipe.result.count)

        # false if not enough inventory to make all the ones that we want
        for d in recipe.delta:
            if bot.inventory.count(d.id, d.metadata) + d.count * craftCount < 0:
                return False

        # otherwise true
        return True

    bot.craft = craft
    bot.recipesFor = recipesFor
    bot.recipesAll = recipesAll
