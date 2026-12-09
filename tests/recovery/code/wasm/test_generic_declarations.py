import struct
import pytest
from grea.recovery.code.wasm.generic_declarations import method_parameters, displayed_parameters


def fixture():
    raw=bytearray(256);struct.pack_into('<II',raw,0,0xFAB11BAF,29)
    for n,data in [(2,b'T\0'),(12,struct.pack('<iIhhHH',0,0,0,1,0,0)),(13,struct.pack('<i',100)),(14,struct.pack('<iiii',7,1,1,0))]:
        struct.pack_into('<II',raw,8+n*8,len(raw),len(data));raw+=data
    metadata=dict(types=[dict(namespace='UnityEngine',name='Component',byvalTypeIndex=100,genericContainerIndex=-1,declaringIl2CppTypeIndex=-1)])
    return raw,dict(index=7,genericContainerIndex=0),metadata


def test_source_generic_constraint_identity_is_explicit():
    raw,m,metadata=fixture()
    assert method_parameters(raw,m)==[dict(name='T',position=0,flags=0,constraintTypeIndices=[100])]
    assert displayed_parameters(raw,m,metadata)==[dict(name='T',position=0,flags=0,constraints=['UnityEngine.Component'])]
    assert method_parameters(raw,dict(genericContainerIndex=-1))==[]


@pytest.mark.parametrize('case',['bounds','count','negative','flags','string','version','unknown','generic','nested','duplicate'])
def test_source_constraints_never_guess_missing_or_complex_identities(case):
    raw,m,metadata=fixture();po=struct.unpack_from('<I',raw,8+12*8)[0];co=struct.unpack_from('<I',raw,8+13*8)[0]
    if case=='bounds':struct.pack_into('<h',raw,po+8,1)
    elif case=='count':struct.pack_into('<h',raw,po+10,65)
    elif case=='negative':struct.pack_into('<i',raw,co,-1)
    elif case=='flags':struct.pack_into('<H',raw,po+14,128)
    elif case=='string':struct.pack_into('<I',raw,po+4,300)
    elif case=='version':struct.pack_into('<I',raw,4,30)
    elif case=='unknown':metadata['types'][0]['byvalTypeIndex']=101
    elif case=='generic':metadata['types'][0]['genericContainerIndex']=0
    elif case=='nested':metadata['types'][0]['declaringIl2CppTypeIndex']=0
    elif case=='duplicate':metadata['types']*=2
    with pytest.raises(ValueError):displayed_parameters(raw,m,metadata)


def test_provider_expectation_keeps_unknown_constraint_instead_of_dropping_method():
    from grea.recovery.code.wasm.provider_api import expectations
    raw,m,meta=fixture();co=struct.unpack_from('<I',raw,8+14*8)[0];struct.pack_into('<i',raw,co,0)
    meta['types'].insert(0,dict(index=0,namespace='UI',name='Host',byvalTypeIndex=0,genericContainerIndex=-1,declaringIl2CppTypeIndex=-1,methodStart=0,methodCount=1))
    meta['types'][1].update(index=1,methodStart=1,methodCount=0)
    meta['methods']=[dict(index=0,declaringType=0,name='Find',token='0x06000001',flags=0x16,genericContainerIndex=0,parameterCount=0)]
    dump='// Namespace: UI\npublic class Host // TypeDefIndex: 0\n{\n// RVA: -1 Offset: -1\npublic static T Find<T>() { }\n}\n'
    hosts=[dict(typeIndex=0,source='UI/UI/Host')]
    row=expectations(meta,dump,hosts,raw)['methods'][0]
    assert row['preparation']=='ready' and row['genericConstraintsKnown']
    assert row['genericParameters'][0]['constraints']==['UnityEngine.Component']
    meta['types'][1]['byvalTypeIndex']=101
    row=expectations(meta,dump,hosts,raw)['methods'][0]
    assert row['preparation']=='ready' and not row['genericConstraintsKnown']
    assert 'registered type identity' in row['genericConstraintReason']


def test_type_parameters_do_not_accept_method_containers():
    from grea.recovery.code.wasm.generic_declarations import type_parameters
    raw,row,_=fixture()
    with pytest.raises(ValueError,match='identity'):type_parameters(raw,row)
    offset=struct.unpack_from('<I',raw,8+14*8)[0]
    struct.pack_into('<i',raw,offset+8,0)
    assert type_parameters(raw,row)==[dict(name='T',position=0,flags=0,constraintTypeIndices=[100])]
    with pytest.raises(ValueError,match='identity'):method_parameters(raw,row)
    with pytest.raises(ValueError,match='identity'):type_parameters(raw,dict(row,index=8))
