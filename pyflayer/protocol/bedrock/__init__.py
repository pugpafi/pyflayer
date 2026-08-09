# Client-side bedrock-protocol implementation.
# Re-exports stay lazy to avoid loading the full network stack.
import importlib

__all__ = ['Client', 'createClient']


def __getattr__(name):
    if name in ('Client', 'createClient'):
        return getattr(importlib.import_module('pyflayer.protocol.bedrock.client'), name)
    raise AttributeError(name)
