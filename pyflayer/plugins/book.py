# Ported from mineflayer/lib/plugins/book.js
from pyflayer.promise_utils import once


def inject(bot, options=None):
    from pyflayer.prismarine import item as item_mod
    Item = item_mod.loader(bot.registry)

    editBook = None
    if bot.supportFeature('editBookIsPluginChannel'):
        bot._client.registerChannel('MC|BEdit', 'slot')
        bot._client.registerChannel('MC|BSign', 'slot')

        def editBook(book, pages, title, slot, signing=False):
            if signing:
                bot._client.writeChannel('MC|BSign', Item.toNotch(book))
            else:
                bot._client.writeChannel('MC|BEdit', Item.toNotch(book))
    elif bot.supportFeature('hasEditBookPacket'):
        if bot.supportFeature('editBookPacketUsesNbt'):  # 1.13 - 1.17
            def editBook(book, pages, title, slot, signing=False, hand=0):
                bot._client.write('edit_book', {'hand': slot, 'pages': pages, 'title': title})
        else:  # 1.18+
            def editBook(book, pages, title, slot, signing=False, hand=0):
                bot._client.write('edit_book', {'new_book': Item.toNotch(book), 'signing': signing, 'hand': hand})

    def modifyBook(slot, pages, author, title, signing):
        import copy
        book = copy.copy(bot.inventory.slots[slot])  # JS: Object.assign({}, bot.inventory.slots[slot])
        if not getattr(book, 'nbt', None) or book.nbt.get('type') != 'compound':
            book.nbt = {'type': 'compound', 'name': '', 'value': {}}
        if signing:
            if bot.supportFeature('clientUpdateBookIdWhenSign'):
                book.type = bot.registry.itemsByName['written_book']['id']
            book.nbt['value']['author'] = {'type': 'string', 'value': author}
            book.nbt['value']['title'] = {'type': 'string', 'value': title}
        book.nbt['value']['pages'] = {'type': 'list', 'value': {'type': 'string', 'value': pages}}
        bot.inventory.updateSlot(slot, book)
        return book

    async def write(slot, pages, author, title, signing):
        assert 0 <= slot <= 44, 'slot out of inventory range'
        book = bot.inventory.slots[slot]
        assert book and book.type == bot.registry.itemsByName['writable_book']['id'], f'no book found in slot {slot}'
        quickBarSlot = bot.quickBarSlot
        moveToQuickBar = slot < 36

        if moveToQuickBar:
            await bot.moveSlotItem(slot, 36)

        bot.setQuickBarSlot(0 if moveToQuickBar else slot - 36)

        modifiedBook = modifyBook(36 if moveToQuickBar else slot, pages, author, title, signing)
        editBook(modifiedBook, pages, title, 0 if moveToQuickBar else slot - 36, signing)
        await once(bot.inventory, f"updateSlot:{36 if moveToQuickBar else slot}")

        bot.setQuickBarSlot(quickBarSlot)

        if moveToQuickBar:
            await bot.moveSlotItem(36, slot)

    async def writeBook(slot, pages):
        await write(slot, pages, None, None, False)
    bot.writeBook = writeBook

    async def signBook(slot, pages, author, title):
        await write(slot, pages, author, title, True)
    bot.signBook = signBook
