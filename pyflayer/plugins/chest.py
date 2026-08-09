# Ported from mineflayer/lib/plugins/chest.js
from pyflayer.vec3 import Vec3

_allowedWindowTypes = [
    'minecraft:generic', 'minecraft:chest', 'minecraft:dispenser', 'minecraft:ender_chest',
    'minecraft:shulker_box', 'minecraft:hopper', 'minecraft:container', 'minecraft:dropper',
    'minecraft:trapped_chest', 'minecraft:barrel', 'minecraft:white_shulker_box',
    'minecraft:orange_shulker_box', 'minecraft:magenta_shulker_box', 'minecraft:light_blue_shulker_box',
    'minecraft:yellow_shulker_box', 'minecraft:lime_shulker_box', 'minecraft:pink_shulker_box',
    'minecraft:gray_shulker_box', 'minecraft:light_gray_shulker_box', 'minecraft:cyan_shulker_box',
    'minecraft:purple_shulker_box', 'minecraft:blue_shulker_box', 'minecraft:brown_shulker_box',
    'minecraft:green_shulker_box', 'minecraft:red_shulker_box', 'minecraft:black_shulker_box',
]


def inject(bot, options=None):
    def matchWindowType(window):
        return any(window.type.startswith(t) for t in _allowedWindowTypes)

    async def openContainer(containerToOpen, direction=None, cursorPos=None):
        direction = direction if direction is not None else Vec3(0, 1, 0)
        cursorPos = cursorPos if cursorPos is not None else Vec3(0.5, 0.5, 0.5)

        from pyflayer.prismarine import entity as entity_mod
        from pyflayer.prismarine.block import loader as block_loader
        Block = block_loader(bot.registry)
        Entity = entity_mod.loader(bot.version)
        allowedNames = [t.replace('minecraft:', '') for t in _allowedWindowTypes]

        if isinstance(containerToOpen, Block) and containerToOpen.name in allowedNames:
            chest = await bot.openBlock(containerToOpen, direction, cursorPos)
        elif isinstance(containerToOpen, Entity):
            chest = await bot.openEntity(containerToOpen)
        else:
            raise Exception('containerToOpen is neither a block nor an entity')

        if not matchWindowType(chest):
            raise Exception('Non-container window used as a container: ' + str(chest))
        return chest
    bot.openContainer = openContainer
    bot.openChest = openContainer
    bot.openDispenser = openContainer
