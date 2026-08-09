# Ported from prismarine-recipe@1.5.

from types import SimpleNamespace
from weakref import WeakKeyDictionary

__all__ = ['loader', 'RecipeItem']

_cache = WeakKeyDictionary()


class RecipeItem:
    # lib/recipe_item.js
    def __init__(self, id, metadata, count):
        self.id = id
        self.metadata = metadata
        self.count = count

    @staticmethod
    def fromEnum(itemFromRecipeEnum):
        # A recipe item as found in minecraft-data recipes.json can be:
        #   null                       -> empty slot
        #   id (number)                -> item with any metadata
        #   [id, metadata]             -> item with specific metadata
        #   {id, metadata, count}      -> full form
        if itemFromRecipeEnum is None:
            return RecipeItem(-1, None, 1)
        # Python can handle the upstream switch's otherwise unreachable array case.
        if isinstance(itemFromRecipeEnum, (list, tuple)):
            return RecipeItem(itemFromRecipeEnum[0], itemFromRecipeEnum[1], 1)
        if isinstance(itemFromRecipeEnum, bool):
            return None  # JS: falls through the switch -> undefined
        if isinstance(itemFromRecipeEnum, (int, float)):
            return RecipeItem(itemFromRecipeEnum, None, 1)
        if isinstance(itemFromRecipeEnum, dict):
            metadata = itemFromRecipeEnum.get('metadata')
            return RecipeItem(
                itemFromRecipeEnum.get('id'),
                None if metadata is None else metadata,
                itemFromRecipeEnum.get('count') or 1  # JS: count || 1 (0/undefined -> 1)
            )
        return None  # JS: undefined for any other type

    @staticmethod
    def clone(recipeItem):
        return RecipeItem(recipeItem.id, recipeItem.metadata, recipeItem.count)

    def __repr__(self):  # debugging aid, no JS counterpart
        return f'RecipeItem(id={self.id!r}, metadata={self.metadata!r}, count={self.count!r})'


def loader(registry):
    # index.js + lib/recipe.js loader(); result cached per registry so repeated
    # calls are cheap and `is`-comparable (see CONVENTIONS.md).
    # Note: upstream lib/recipe.js stores `recipes`/`items` in module-level
    # variables, so in JS a second loader() call silently rebinds the Recipe
    # returned earlier to the new registry. We bind per registry instead.
    try:
        cached = _cache.get(registry)
    except TypeError:
        cached = None
    if cached is not None:
        return cached

    namespace = SimpleNamespace(
        Recipe=_makeRecipe(registry),
        RecipeItem=RecipeItem
    )

    try:
        _cache[registry] = namespace
    except TypeError:
        pass
    return namespace


def _makeRecipe(registry):
    recipes = registry.recipes or {}
    items = registry.items or {}

    def _recipesForItem(itemType):
        # minecraft-data recipes.json is keyed by result item id. JSON object keys
        # are strings and JS coerces numeric indexing; accept both key types here.
        found = recipes.get(itemType)
        if found is None and not isinstance(itemType, str):
            found = recipes.get(str(itemType))
        return found or []

    class Recipe:
        # function Recipe (recipeEnumItem) in lib/recipe.js
        def __init__(self, recipeEnumItem):
            self.result = RecipeItem.fromEnum(recipeEnumItem.get('result'))

            self.inShape = (_reformatShape(recipeEnumItem['inShape'], items)
                            if recipeEnumItem.get('inShape') else None)
            self.outShape = (_reformatShape(recipeEnumItem['outShape'], items)
                             if recipeEnumItem.get('outShape') else None)
            self.ingredients = (_reformatIngredients(recipeEnumItem['ingredients'], items)
                                if recipeEnumItem.get('ingredients') else None)
            self.delta = _computeDelta(self)
            self.requiresTable = _computeRequiresTable(self)

        @staticmethod
        def find(itemType, metadata=None):
            results = []
            for recipeEnumItem in _recipesForItem(itemType):
                result = recipeEnumItem.get('result')
                # Upstream checks ``meta`` although the data key is ``metadata``.
                if (metadata is None or
                        not (isinstance(result, dict) and 'meta' in result) or
                        result.get('metadata') == metadata):
                    results.append(Recipe(recipeEnumItem))
            return results

    return Recipe


def _computeRequiresTable(recipe):
    # function computeRequiresTable (recipe) in lib/recipe.js
    spaceLeft = 4

    if recipe.inShape:
        if len(recipe.inShape) > 2:
            return True
        for row in recipe.inShape:
            if len(row) > 2:
                return True
            for cell in row:
                # quirk: JS tests `if (row[x])` and every reformatted cell is a truthy
                # RecipeItem (even empty ones with id -1), so empty cells count too.
                if cell:
                    spaceLeft -= 1
    if recipe.ingredients:
        spaceLeft -= len(recipe.ingredients)
    return spaceLeft < 0


def _computeDelta(recipe):
    # function computeDelta (recipe) in lib/recipe.js
    # returns a list of item type and metadata with the delta how many more or
    # less you will have in your inventory after crafting
    delta = []

    # add to delta
    def add(recipeItem):
        for d in delta:
            if d.id == recipeItem.id and d.metadata == recipeItem.metadata:
                d.count += recipeItem.count
                return
        delta.append(recipeItem)

    def applyShape(shape, direction):
        for y in range(len(shape)):
            # Upstream reads inShape here during both passes.
            row = recipe.inShape[y]
            for x in range(len(row)):
                if row[x].id != -1:
                    item = RecipeItem.clone(row[x])
                    item.count = direction
                    add(item)

    def applyIngredients(ingredients):
        for ingredient in ingredients:
            add(RecipeItem.clone(ingredient))

    if recipe.inShape:
        applyShape(recipe.inShape, -1)
    if recipe.outShape:
        applyShape(recipe.outShape, 1)
    if recipe.ingredients:
        applyIngredients(recipe.ingredients)
    # add the result
    add(RecipeItem.clone(recipe.result))
    return delta


def _normalizeMetadata(recipeItem, items):
    # function normalizeMetadata (recipeItem) in lib/recipe.js
    if recipeItem.metadata is None or recipeItem.id == -1:
        return recipeItem
    # Vanilla Minecraft uses 32767 as the wildcard damage value in recipes
    if recipeItem.metadata >= 32767:
        recipeItem.metadata = None
        return recipeItem
    # If the item has known variations and the metadata doesn't match any of them,
    # treat it as a wildcard. This handles cases like minecraft-data using block
    # metadata (e.g. 12 for all-bark log) in recipes, which doesn't correspond
    # to any valid item variant (logs as items only have metadata 0-5).
    itemData = items.get(recipeItem.id)
    if itemData is None and not isinstance(recipeItem.id, str):
        itemData = items.get(str(recipeItem.id))
    if itemData and itemData.get('variations'):
        validMetadata = [v.get('metadata') for v in itemData['variations']]
        if recipeItem.metadata not in validMetadata:
            recipeItem.metadata = None
    return recipeItem


def _reformatShape(shape, items):
    # function reformatShape (shape) in lib/recipe.js
    return [
        [_normalizeMetadata(RecipeItem.fromEnum(cell), items) for cell in row]
        for row in shape
    ]


def _reformatIngredients(ingredients, items):
    # function reformatIngredients (ingredients) in lib/recipe.js
    out = []
    for ingredient in ingredients:
        item = _normalizeMetadata(RecipeItem.fromEnum(ingredient), items)
        item.count = -1
        out.append(item)
    return out
