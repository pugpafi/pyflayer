# Smoke tests for the Java Edition protocol stack (protodef + serializer).
import pytest

from pyflayer.protocol.protodef import ProtoDef
from pyflayer.protocol.serializer import createDeserializer, createSerializer


@pytest.mark.parametrize('value', [0, 1, 127, 128, 255, 300, 2 ** 21, 2 ** 31 - 1])
def test_varint_roundtrip(value):
    p = ProtoDef()
    buf = p.createPacketBuffer('varint', value)
    result = p.read(buf, 0, 'varint', {})
    assert result['value'] == value
    assert result['size'] == len(buf)


@pytest.mark.parametrize('version', ['1.8.8', '1.18.2', '1.21.11'])
def test_handshake_roundtrip(version):
    s = createSerializer(state='handshaking', version=version)
    params = {
        'protocolVersion': 758,
        'serverHost': 'localhost',
        'serverPort': 25565,
        'nextState': 2,
    }
    buf = s.createPacketBuffer({'name': 'set_protocol', 'params': params})
    d = createDeserializer(state='handshaking', version=version, isServer=True)
    parsed = d.parsePacketBuffer(buf)
    assert parsed['data']['name'] == 'set_protocol'
    assert parsed['data']['params'] == params


def test_status_ping_roundtrip():
    s = createSerializer(state='status', version='1.18.2')
    buf = s.createPacketBuffer({'name': 'ping', 'params': {'time': 123456789}})
    d = createDeserializer(state='status', version='1.18.2', isServer=True)
    parsed = d.parsePacketBuffer(buf)
    assert parsed['data']['params']['time'] == 123456789
