import copy
import pytest
from grea.recovery.code.wasm.generic_instantiations import bind


def fixture():
    dump='''// Namespace: Game
internal class Pool<T> // TypeDefIndex: 0
{
// RVA: -1 Offset: -1
public T Get() { }
/* GenericInstMethod :
|
|-RVA: 0x3 Offset: 0x3 VA: 0x3
|-Pool<object>.Get
|
|-RVA: 0x4 Offset: 0x4 VA: 0x4
|-Pool<int>.Get
*/
// RVA: -1 Offset: -1
public void Put(T value) { }
/* GenericInstMethod :
|
|-RVA: 0x5 Offset: 0x5 VA: 0x5
|-Pool<object>.Put
*/
}
'''
    md=dict(types=[dict(methodStart=0,methodCount=2,genericContainerIndex=0)],methods=[dict(declaringType=0,flags=0,genericContainerIndex=-1)]*2)
    request=dict(typeIndex=0,methodOrdinal=0,slot=3,instance='Pool<object>.Get')
    return dump,md,{0:('Game','Pool`1')},request


def test_instances_bind_to_exact_declaration_not_a_nearby_comment():
    dump,md,selected,r=fixture()
    assert bind(dump,md,selected,[r])=={('Game.Pool`1',0,'public T Get() { }'):(3,0)}
    assert bind(dump,md,selected,[dict(r,slot=4,instance='Pool<int>.Get')])=={('Game.Pool`1',0,'public T Get() { }'):(4,0)}
    assert bind(dump,md,selected,[])=={}


@pytest.mark.parametrize('case',['owner','ordinal','negative','bool','slot','instance','neighbor','duplicate','abstract','nongeneric','addressed','count','missing','ambiguous','mismatched-address','extra-key'])
def test_rejects_unproven_generic_instance_bindings(case):
    dump,md,selected,r=fixture();md=copy.deepcopy(md);requests=[r]
    if case=='owner':r['typeIndex']=1
    elif case=='ordinal':r['methodOrdinal']=2
    elif case=='negative':r['slot']=-1
    elif case=='bool':r['slot']=True
    elif case=='slot':r['slot']=5
    elif case=='instance':r['instance']='Pool<object>.Put'
    elif case=='neighbor':r.update(slot=5,instance='Pool<object>.Put')
    elif case=='duplicate':requests.append(r.copy())
    elif case=='abstract':md['methods'][0]['flags']=0x400
    elif case=='nongeneric':md['types'][0]['genericContainerIndex']=-1
    elif case=='addressed':dump=dump.replace('// RVA: -1','// RVA: 0x3',1)
    elif case=='count':md['types'][0]['methodCount']=3
    elif case=='missing':dump=dump.replace('GenericInstMethod','Other',1)
    elif case=='ambiguous':dump=dump.replace('// RVA: -1 Offset: -1\npublic void','/* GenericInstMethod : */\n// RVA: -1 Offset: -1\npublic void',1)
    elif case=='mismatched-address':dump=dump.replace('VA: 0x3','VA: 0x9')
    elif case=='extra-key':r['assume']=True
    with pytest.raises(ValueError):bind(dump,md,selected,requests)
