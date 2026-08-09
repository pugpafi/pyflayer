# Ported from mineflayer/lib/plugins/settings.js
_chatToBits = {'enabled': 0, 'commandsOnly': 1, 'disabled': 2}
_handToBits = {'left': 0, 'right': 1}
_viewDistanceToBits = {'far': 12, 'normal': 10, 'short': 8, 'tiny': 6}


def inject(bot, options=None):
    options = options or {}

    def setSettings(settingsUpdate):
        bot.settings.update(settingsUpdate)

        # chat
        chatBits = _chatToBits.get(bot.settings['chat'])
        assert chatBits is not None, f"invalid chat setting: {bot.settings['chat']}"

        # view distance
        viewDistanceBits = None
        vd = bot.settings['viewDistance']
        if isinstance(vd, str):
            viewDistanceBits = _viewDistanceToBits.get(vd)
        elif isinstance(vd, (int, float)) and not isinstance(vd, bool) and vd > 0:
            # Make sure view distance is a valid # || should be 2 or more
            viewDistanceBits = vd
        assert viewDistanceBits is not None, f"invalid view distance setting: {vd}"

        # hand
        handBits = _handToBits.get(bot.settings['mainHand'])
        assert handBits is not None, f"invalid main hand: {bot.settings['mainHand']}"

        # skin
        # cape is inverted, not used at all (legacy?)
        # bot.settings['showCape'] = bool(bot.settings.get('showCape'))
        sp = bot.settings['skinParts']
        skinParts = (int(sp['showCape']) << 0 | int(sp['showJacket']) << 1 | int(sp['showLeftSleeve']) << 2
                    | int(sp['showRightSleeve']) << 3 | int(sp['showLeftPants']) << 4
                    | int(sp['showRightPants']) << 5 | int(sp['showHat']) << 6)

        bot._client.write('settings', {
            'locale': bot.settings.get('locale') or 'en_US',
            'viewDistance': viewDistanceBits,
            'chatFlags': chatBits,
            'chatColors': bot.settings['colorsEnabled'],
            'skinParts': skinParts,
            'mainHand': handBits,
            'enableTextFiltering': bot.settings['enableTextFiltering'],
            'enableServerListing': bot.settings['enableServerListing'],
            # 1.21.5+ requires this field; upstream JS gets away with omitting it
            # because node-protodef defaults missing mapper fields, ours does not
            'particleStatus': bot.settings.get('particleStatus', 'all'),
        })
    bot.setSettings = setSettings

    bot.settings = {
        'chat': options.get('chat') or 'enabled',
        'colorsEnabled': True if options.get('colorsEnabled') is None else options['colorsEnabled'],
        'viewDistance': options.get('viewDistance') or 'far',
        'difficulty': 2 if options.get('difficulty') is None else options['difficulty'],
        'skinParts': options.get('skinParts') or {
            'showCape': True, 'showJacket': True, 'showLeftSleeve': True, 'showRightSleeve': True,
            'showLeftPants': True, 'showRightPants': True, 'showHat': True,
        },
        'mainHand': options.get('mainHand') or 'right',
        'enableTextFiltering': options.get('enableTextFiltering') or False,
        # Keep mineflayer's ``value || true`` behavior for compatibility.
        'enableServerListing': options.get('enableServerListing') or True,
        'particleStatus': 'all',
    }

    bot._client.on('login', lambda *_: setSettings({}))
