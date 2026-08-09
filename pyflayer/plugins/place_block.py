# Ported from mineflayer/lib/plugins/place_block.js
from pyflayer.promise_utils import onceWithCleanup


def inject(bot, options=None):
    async def placeBlockWithOptions(referenceBlock, faceVector, placeOptions):
        dest = referenceBlock.position.plus(faceVector)
        oldBlock = bot.blockAt(dest)
        await bot._genericPlace(referenceBlock, faceVector, placeOptions)

        newBlock = bot.blockAt(dest)
        if oldBlock.type == newBlock.type:
            def checkCondition(ob, nb):
                # Condition to wait for a block update that actually changes the type, in
                # case the bot receives block updates with no changes. oldBlock and
                # newBlock are both None when the world unloads.
                return not ob or not nb or ob.type != nb.type
            oldBlock, newBlock = await onceWithCleanup(
                bot, f'blockUpdate:{dest}', timeout=5000, checkCondition=checkCondition)

        # blockUpdate emits (None, None) when the world unloads
        if not oldBlock and not newBlock:
            return
        if oldBlock and oldBlock.type == newBlock.type:
            raise Exception(f'No block has been placed : the block is still {getattr(oldBlock, "name", None)}')
        else:
            bot.emit('blockPlaced', oldBlock, newBlock)
    bot._placeBlockWithOptions = placeBlockWithOptions

    async def placeBlock(referenceBlock, faceVector):
        await placeBlockWithOptions(referenceBlock, faceVector, {'swingArm': 'right'})
    bot.placeBlock = placeBlock
