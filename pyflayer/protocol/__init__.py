# Client-side minecraft-protocol implementation.
# Re-exports stay lazy to avoid import cycles.
import importlib

__all__ = ['Client', 'createClient', 'ping', 'states', 'ProtoDef']


def __getattr__(name):
    if name in ('Client', 'createClient'):
        return getattr(importlib.import_module('pyflayer.protocol.client'), name)
    if name == 'ping':
        return importlib.import_module('pyflayer.protocol.ping')
    if name == 'states':
        return importlib.import_module('pyflayer.protocol.states')
    if name == 'ProtoDef':
        return importlib.import_module('pyflayer.protocol.protodef').ProtoDef
    raise AttributeError(name)
