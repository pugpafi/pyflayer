# Ported from minecraft-protocol/src/transforms/serializer.js (interpreter path only;
# the compiled ProtoDefCompiler path is not ported -- the interpreter is functionally
# equivalent, only slower).
import copy

from pyflayer.prismarine import nbt
from pyflayer.protocol import states
from pyflayer.protocol.datatypes import minecraft
from pyflayer.protocol.protodef import FullPacketParser, ProtoDef, Serializer
from pyflayer.registry import load_registry, versionsByMinecraftVersion

_protocols = {}


def _deep_merge(a, b):
    """lodash.merge subset: recursively merge dict b into a copy of dict a."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return copy.deepcopy(b) if b is not None else copy.deepcopy(a)
    out = copy.deepcopy(a)
    for k, v in b.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def createProtocol(state, direction, version, customPackets=None, compiled=False):
    key = f'{state};{direction};{version}'
    if key in _protocols:
        return _protocols[key]

    mcData = load_registry(version)
    versionInfo = (versionsByMinecraftVersion.get('pc') or {}).get(version)
    if mcData is None:
        raise Exception(f'No data available for version {version}')
    if versionInfo and versionInfo['version'] != mcData.version.version:
        raise Exception(
            f"Unsupported protocol version '{versionInfo['version']}' "
            f"(attempted to use '{mcData.version.version}' data); try updating your packages")

    custom = (customPackets or {}).get(mcData.version.majorVersion, {})
    mergedProtocol = _deep_merge(mcData.protocol, custom)

    # Interpreter path (compiled path not ported).
    proto = ProtoDef(False)
    proto.addTypes(minecraft)
    proto.addProtocol(mergedProtocol, [state, direction])
    nbt.addTypesToInterpreter('big', proto)
    _protocols[key] = proto
    return proto


def createSerializer(state=states.HANDSHAKING, isServer=False, version=None,
                     customPackets=None, compiled=False):
    direction = 'toServer' if not isServer else 'toClient'
    return Serializer(createProtocol(state, direction, version, customPackets, compiled), 'packet')


def createDeserializer(state=states.HANDSHAKING, isServer=False, version=None,
                       customPackets=None, compiled=False, noErrorLogging=False):
    direction = 'toServer' if isServer else 'toClient'
    return FullPacketParser(createProtocol(state, direction, version, customPackets, compiled),
                            'packet', noErrorLogging)
