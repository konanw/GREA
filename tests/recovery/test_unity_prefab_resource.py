import copy
import io
import struct

import pytest

from grea.recovery.sources.unity_typetree_envelope import read_tree
from grea.recovery.unity.unity_resource_prefab import matching_graph


class Reader(io.BytesIO):
    endian = '<'
    Position = property(io.BytesIO.tell, io.BytesIO.seek)
    Length = property(lambda self: self.getbuffer().nbytes)


def encoded_tree(stamp=23, nodes=1):
    body = struct.pack('<4I',0x7474686d,stamp,nodes,2) + bytes(32) + b'a\0'
    return bytes(16) + struct.pack('<I',len(body)) + body


def test_type_tree_envelope_preserves_byte_order_extent_and_legacy_reads():
    raw = encoded_tree()
    result = read_tree(Reader(raw),23,lambda r,v:(v,r.read()))
    assert result == (23,raw[28:])
    assert read_tree(Reader(b'data'),22,lambda r,v:r.read()) == b'data'


@pytest.mark.parametrize('raw,version',[(encoded_tree(24),23),(encoded_tree(nodes=2),23),
                                         (encoded_tree()[:-1],23),(bytes(20),23),(encoded_tree(),24)])
def test_unavailable_or_inconsistent_tree_never_enters_decoder(raw,version):
    with pytest.raises(ValueError):
        read_tree(Reader(raw),version,lambda r,v:pytest.fail('unverified envelope'))


def test_prefab_compares_source_fields_slot_order_and_resolved_external_contents():
    source=dict(schemaVersion=1,objects=[
        dict(slot='0',type='GameObject',fields=dict(name='Root',components=[{'$ref':'0#0'}])),
        dict(slot='0#0',type='MonoBehaviour',fields=dict(image={'$ref':dict(type='Sprite',name='Badge',pixels='one')}))])
    target=copy.deepcopy(source)
    target['objects'][1]['fields']['newVersionField']=0
    assert matching_graph(source,target)
    for mutate in (lambda g:g['objects'].reverse(),
                   lambda g:g['objects'][0]['fields']['components'].append({'$ref':'0#1'}),
                   lambda g:g['objects'][1]['fields']['image']['$ref'].update(pixels='two'),
                   lambda g:g['objects'][1]['fields'].pop('image')):
        different=copy.deepcopy(target)
        mutate(different)
        assert not matching_graph(source,different)
