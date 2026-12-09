import copy,struct
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.explicit_interfaces import methods
from grea.recovery.code.wasm.owner_candidates import render_owner


def test_explicit_member_is_bound_to_a_declared_interface_and_exact_signature():
    raw=bytearray(272);struct.pack_into('<II',raw,8+16*8,256,4);struct.pack_into('<i',raw,256,1)
    struct.pack_into('<II',raw,8+10*8,260,12);struct.pack_into('<i',raw,268,2)
    owner=dict(index=0,interfacesStart=0,interfacesCount=1)
    interface=dict(index=1,interfacesStart=0,interfacesCount=0,methodStart=1,methodCount=1,flags=0x20)
    method=dict(index=0,name='Game.IAction.Run',flags=0x1e1,genericContainerIndex=-1,returnTypeIndex=2,parameterStart=0,parameterCount=1)
    md=dict(types=[owner,interface],methods=[method,dict(method,index=1,name='Run',flags=0x446)])
    resolver=SimpleNamespace(registered_type=lambda i:dict(name='Game.IAction',typeDefinitionIndex=1)if i==1 else dict(name='int'))
    rows=[dict(metadataMethodIndex=0,signature='private int Game.IAction.Run(int value) { }')]
    mapping=methods(raw,md,owner,rows,resolver)
    code,missing=render_owner('public class Worker : Game.IAction','Game','',rows,{},explicit_methods=mapping)
    assert 'int Game.IAction.Run(int value)'in code and 'private int Game.IAction.Run'not in code and missing==[0]
    for mutate in ('flags','name','signature','interface'):
        changed=copy.deepcopy(md)
        if mutate=='flags':changed['methods'][0]['flags']=6
        if mutate=='name':changed['methods'][0]['name']='Other.IAction.Run'
        if mutate=='signature':changed['methods'][1]['parameterCount']=0
        if mutate=='interface':changed['types'][1]['flags']=1
        with pytest.raises(ValueError):methods(raw,changed,owner,rows,resolver)
