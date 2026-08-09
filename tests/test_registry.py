# Smoke tests for pyflayer.registry (minecraft-data + prismarine-registry port).
import pytest

from pyflayer.registry import load_registry

LOADABLE = ['1.8.8', '1.12.2', '1.16.5', '1.18.2', '1.19.2', '1.21.11']


@pytest.mark.parametrize('version', LOADABLE)
def test_load_registry(version):
    r = load_registry(version)
    assert r.version.minecraftVersion.startswith(version.rsplit('.', 1)[0])
    assert r.version.version > 0  # protocol number
    assert r.blocksByName and 'stone' in r.blocksByName
    assert r.itemsByName


def test_registry_is_cached():
    assert load_registry('1.18.2') is load_registry('1.18.2')


def test_version_comparisons():
    r = load_registry('1.18.2')
    assert r.version >= '1.13'
    assert r.version < '1.19'
    assert not (r.version >= '1.21')


def test_support_feature():
    old = load_registry('1.8.8')
    new = load_registry('1.18.2')
    # blockMetadata-era vs blockStateId-era
    assert old.supportFeature('blockStateId') != new.supportFeature('blockStateId')


def test_unknown_version_raises():
    with pytest.raises(ValueError):
        load_registry('0.0.0-not-a-version')
