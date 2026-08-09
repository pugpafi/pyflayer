# Ported from mineflayer/index.js + lib/loader.js.
# Plugins are loaded on demand to keep package imports independent of plugin setup.
import importlib
import logging

from pyflayer import plugin_loader
from pyflayer.bossbar import loader as BossBar
from pyflayer.events import EventEmitter, setTimeout
from pyflayer.location import Location
from pyflayer.painting import Painting
from pyflayer.particle import loader as Particle
from pyflayer.registry import load_registry, versionsByMinecraftVersion
from pyflayer.scoreboard import loader as ScoreBoard
from pyflayer.version import (
    latestSupportedVersion,
    oldestSupportedVersion,
    testedVersions,
)

logger = logging.getLogger(__name__)

__all__ = [
    'createBot', 'Location', 'Painting', 'ScoreBoard', 'BossBar', 'Particle',
    'latestSupportedVersion', 'oldestSupportedVersion', 'testedVersions', 'supportFeature',
]

# lib/loader.js's `plugins` object, in the same order.
_PLUGIN_NAMES = [
    'bed', 'title', 'block_actions', 'blocks', 'book', 'boss_bar', 'breath', 'chat',
    'chest', 'command_block', 'craft', 'creative', 'digging', 'enchantment_table',
    'entities', 'experience', 'explosion', 'fishing', 'furnace', 'game', 'health',
    'inventory', 'kick', 'physics', 'place_block', 'rain', 'ray_trace', 'resource_pack',
    'scoreboard', 'team', 'settings', 'simple_inventory', 'sound', 'spawn_point',
    'tablist', 'time', 'villager', 'anvil', 'place_entity', 'generic_place', 'particle',
]

_plugin_module_cache = {}


def _get_plugin_inject(name):
    if name not in _plugin_module_cache:
        try:
            module = importlib.import_module(f'pyflayer.plugins.{name}')
        except ImportError as e:
            raise ImportError(
                f"pyflayer plugin '{name}' is not available (pyflayer.plugins.{name} failed "
                f"to import: {e}). Pass plugins={{'{name}': False}} to createBot to skip it."
            ) from e
        _plugin_module_cache[name] = module.inject
    return _plugin_module_cache[name]


_latestSupportedProtocolVersion = (
    versionsByMinecraftVersion.get('pc', {}).get(latestSupportedVersion, {}).get('version'))
if not _latestSupportedProtocolVersion:
    raise Exception(f"Version '{latestSupportedVersion}' not supported by minecraft-data - is it up to date?")


def supportFeature(feature, version):
    return load_registry(version).supportFeature(feature)


def createBot(options=None):
    options = dict(options) if options else {}
    options.setdefault('username', 'Player')
    options.setdefault('version', False)
    options.setdefault('plugins', {})
    options.setdefault('hideErrors', False)
    options.setdefault('logErrors', True)
    options.setdefault('loadInternalPlugins', True)
    options.setdefault('client', None)
    options.setdefault('brand', 'vanilla')
    options.setdefault('respawn', True)

    # Fresh per-bot subclass: plugins add JS-style per-instance getters/properties
    # (e.g. inventory.py's `bot.heldItem`) via `type(bot).x = property(...)`, which in
    # Python lands on the *class*, not the instance. A shared EventEmitter class would
    # leak those properties onto every other bot/EventEmitter instance in the process.
    class _Bot(EventEmitter):
        pass
    bot = _Bot()
    bot._client = options['client']

    def end(reason=None):
        bot._client.end(reason)
    bot.end = end

    def _warn(*message):
        if options['hideErrors']:
            return
        logger.warning(' '.join(str(part) for part in message))
    bot._warn = _warn

    if options['logErrors']:
        def _on_error(err, *_):
            if not options['hideErrors']:
                logger.error('%s', err)
        bot.on('error', _on_error)

    plugin_loader.inject(bot, options)

    plugins_option = options['plugins']

    def _wanted_internal(key):
        val = plugins_option.get(key)
        if callable(val):
            return False
        if val is False:
            return False
        return bool(val) or options['loadInternalPlugins']

    internalPlugins = [_get_plugin_inject(key) for key in _PLUGIN_NAMES if _wanted_internal(key)]
    externalPlugins = [val for val in plugins_option.values() if callable(val)]
    bot.loadPlugins(internalPlugins + externalPlugins)

    options['validateChannelProtocol'] = False
    if bot._client is None:
        from pyflayer.protocol import createClient
        bot._client = createClient(options)

    bot._client.on('connect', lambda *a: bot.emit('connect'))
    bot._client.on('error', lambda err, *a: bot.emit('error', err))
    bot._client.on('end', lambda reason=None, *a: bot.emit('end', reason))

    def next_():
        serverPingVersion = bot._client.version
        bot.registry = load_registry(serverPingVersion)
        if bot.registry is None or bot.registry.version is None:
            raise Exception(f"Server version '{serverPingVersion}' is not supported, no data for version")

        versionData = bot.registry.version
        if (versionData['>'](latestSupportedVersion)
                and versionData.version != _latestSupportedProtocolVersion):
            raise Exception(
                f"Server version '{serverPingVersion}' is not supported. "
                f"Latest supported version is '{latestSupportedVersion}'.")
        elif versionData['<'](oldestSupportedVersion):
            raise Exception(
                f"Server version '{serverPingVersion}' is not supported. "
                f"Oldest supported version is '{oldestSupportedVersion}'.")

        bot.protocolVersion = versionData.version
        bot.majorVersion = versionData.majorVersion
        bot.version = versionData.minecraftVersion
        options['version'] = versionData.minecraftVersion
        bot.supportFeature = bot.registry.supportFeature
        setTimeout(lambda: bot.emit('inject_allowed'), 0)

    if not getattr(bot._client, 'wait_connect', False):
        next_()
    else:
        bot._client.once('connect_allowed', next_)

    return bot
