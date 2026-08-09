# Ported from bedrock-protocol/src/transforms/serializer.js (interpreter path only --
# the ProtoDefCompiler path in that file is not ported, matching the Java-side
# pyflayer/protocol/serializer.py's own interpreter-only scope).
from pyflayer.protocol.bedrock import datatypes as _bedrock_datatypes
from pyflayer.protocol.protodef import FullPacketParser, ProtoDef, Serializer
from pyflayer.registry import load_registry

_protocols = {}


def createProtocol(version):
    if version in _protocols:
        return _protocols[version]

    mcData = load_registry(f'bedrock_{version}')
    if mcData is None or mcData.protocol is None:
        raise Exception(f"Unsupported version: '{version}', no data available")

    proto = ProtoDef(False)
    proto.addTypes(_bedrock_datatypes.minecraft)
    proto.addTypes(mcData.protocol['types'])
    _protocols[version] = proto
    return proto


def createSerializer(version):
    return Serializer(createProtocol(version), 'mcpe_packet')


def createDeserializer(version):
    return FullPacketParser(createProtocol(version), 'mcpe_packet')
