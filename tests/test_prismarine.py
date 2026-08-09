# Smoke tests for the prismarine ports (nbt, chunk, item, windows, chat).
from pyflayer.prismarine import chat as pchat
from pyflayer.prismarine import chunk as pchunk
from pyflayer.prismarine import item as pitem
from pyflayer.prismarine import nbt
from pyflayer.registry import load_registry
from pyflayer.vec3 import Vec3


def test_nbt_simplify():
    node = nbt.comp({'a': nbt.string('x'), 'b': nbt.int(5)})
    assert nbt.simplify(node) == {'a': 'x', 'b': 5}


def test_chunk_set_get():
    r = load_registry('1.18.2')
    Chunk = pchunk.loader(r)
    c = Chunk({'minY': -64, 'worldHeight': 384})
    stone = r.blocksByName['stone']
    state_id = stone.get('minStateId', stone.get('defaultState'))
    c.setBlockStateId(Vec3(3, 10, 5), state_id)
    assert c.getBlockStateId(Vec3(3, 10, 5)) == state_id
    # untouched position stays air (state 0)
    assert c.getBlockStateId(Vec3(0, 0, 0)) == 0


def test_item_basics():
    r = load_registry('1.18.2')
    Item = pitem.loader(r)
    it = Item(r.itemsByName['stone']['id'], 5)
    assert it.name == 'stone'
    assert it.count == 5


def test_chat_message_plain_text():
    r = load_registry('1.18.2')
    ChatMessage = pchat.loader(r)
    msg = ChatMessage({'text': 'hello', 'extra': [{'text': ' world'}]})
    assert msg.toString() == 'hello world'


def test_loader_cached_per_registry():
    r = load_registry('1.18.2')
    assert pitem.loader(r) is pitem.loader(r)
