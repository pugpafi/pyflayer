# Ported from mineflayer/lib/plugin_loader.js
def inject(bot, options):
    state = {'loaded': False}
    pluginList = []

    def loadPlugin(plugin):
        assert callable(plugin), 'plugin needs to be a function'
        if hasPlugin(plugin):
            return
        pluginList.append(plugin)
        if state['loaded']:
            plugin(bot, options)

    def loadPlugins(plugins):
        # While type checking is also done in the other function, it's useful to do it
        # here to prevent situations where only half the plugin list is loaded.
        assert all(callable(plugin) for plugin in plugins), 'plugins need to be an array of functions'
        for plugin in plugins:
            loadPlugin(plugin)

    def injectPlugins():
        for plugin in pluginList:
            plugin(bot, options)

    def hasPlugin(plugin):
        return plugin in pluginList

    def onInjectAllowed(*args):
        state['loaded'] = True
        injectPlugins()

    bot.once('inject_allowed', onInjectAllowed)

    bot.loadPlugin = loadPlugin
    bot.loadPlugins = loadPlugins
    bot.hasPlugin = hasPlugin
