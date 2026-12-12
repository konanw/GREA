import pytest

from grea.recovery.code.wasm import wasm_shared_constructors as ctors
from recovery.code.wasm.test_erased_receiver import run_managed
from recovery.code.wasm.test_wasm_state_ir import object_ir


def sequence(type_slot, ctor_slot, offset, *, temp=2, spill=True):
    context = bytes.fromhex('2001 280210 280260')
    method = context + bytes([0x28, 2, ctor_slot*4])
    return (context + bytes([0x41,type_slot,0x10,3,0x10,4,0x21,temp,0x20,temp]) + method*2 +
            bytes.fromhex('280204') + (bytes.fromhex('2403 2303') if spill else b'') +
            bytes([0x11,5,0,0x20,0,0x20,temp,0x36,2,offset]))


def test_constructor_requires_complete_ordered_allocations_and_the_same_new_object():
    first = sequence(0, 5, 8)
    second = sequence(2, 7, 12, spill=False)
    def match(ops, signature=ctors.ABI):
        return ctors.allocation_stores(bytes.fromhex('01017f')+ops+b'\x0b', {5:signature})
    assert match(first+second)==[(0,3,4,5,8),(2,3,4,7,12)]
    for wrong in (first+second[:-3], first+bytes.fromhex('4100 1a')+second, sequence(0,5,8,temp=1),
                  sequence(0,5,8,temp=3), first.replace(bytes.fromhex('2002 360208'),bytes.fromhex('2001 360208')),
                  first.replace(bytes.fromhex('2403 2303'),bytes.fromhex('2403 2302')),
                  first.replace(bytes.fromhex('280214'),bytes.fromhex('280218'),1),
                  first.replace(bytes.fromhex('110500'),bytes.fromhex('110501'))):
        assert match(wrong) is None
    assert match(first,{'params':[127],'results':[]}) is None


def test_generic_fields_bind_constructor_arguments_visibility_and_field_identity(tmp_path,monkeypatch):
    from types import SimpleNamespace
    variables = [dict(typeKind=19, name=n, number=i, genericContainerIndex=3, genericParameterIndex=20+i)
                 for i,n in enumerate(('K','V'))]
    box = dict(typeKind=21, name='Example.Box`1<K>', arguments=variables[:1],
               definition=dict(typeKind=18,typeDefinitionIndex=1))
    bag = dict(typeKind=21, name='Example.Bag`2<K,V>', arguments=variables,
               definition=dict(typeKind=18,typeDefinitionIndex=2))
    owner = dict(index=0,genericContainerIndex=3)
    methods = [dict(declaringType=i,name='.ctor',parameterCount=0,genericContainerIndex=-1,flags=6) for i in (1,2)]
    resolver=SimpleNamespace(raw_metadata=b'',metadata=dict(methods=methods,types=[owner,dict(flags=0),dict(flags=0)]))
    monkeypatch.setattr(ctors,'type_parameters',lambda raw,t:variables)
    def field(r,b,t,at,allocated):
        assert (at,allocated['name']) in ((8,box['name']),(12,bag['name']))
        return dict(name='First' if at==8 else 'Second',index=at),[dict(offset=at,width=4)]
    monkeypatch.setattr(ctors,'type_field',field)
    def context(owner,slot,kind):
        return ({0:box,1:bag}[slot] if kind=='class' else slot-2),dict(contextIndex=slot)
    specs=lambda n:(n,variables[:n+1],[])
    helpers={('seg',('direct',4,0)):dict(sourceHelper={'sha256':'a'*64})}
    def recover(spec=specs, allocations=helpers, access=lambda *args:True):
        return ctors.allocated_members([(0,3,4,2,8),(1,3,4,3,12)],owner,resolver,{},context,spec,
                                       lambda *_:dict(functionIndex=3),allocations,access,'seg')
    body,ops=recover()
    assert [op['offset'] for op in ops]==[8,12] and body['dependenciesNotClaimedRestored']==[0,1]
    run_managed(tmp_path,'''namespace Example {
        public class Box<K>{}
        public class Bag<K,V>{ public static bool Fail; public Bag(){if(Fail)throw new System.Exception();} }
        public class Owner<K,V>{ public Box<K> First; public Bag<K,V> Second; public void Reset(){'''+body['source']+'''} }
        class Probe { static int Main(){ var x=new Owner<uint,string>(); x.Reset();
          var a=x.First; var b=x.Second; Bag<uint,string>.Fail=true;
          try{x.Reset();return 1;}catch(System.Exception){}
          return a!=null && b!=null && x.First!=a && x.Second==b ? 0:2; } } }''')
    for overrides in (dict(spec=lambda n:(n,variables[::-1],[])),dict(allocations={}),dict(access=lambda *_:False)):
        with pytest.raises(ValueError):recover(**overrides)


def test_dead_interior_receiver_keeps_its_owner_and_evaluated_argument(tmp_path):
    integer=dict(identity='int',storage='int',type='int')
    fields={8:dict(integer,target='Slot',offset=8,declaringTypeIndex=12,metadataFieldIndex=42)}
    target=dict(metadataMethodIndex=9,name='Apply',owner='Probe',static=False,parameters=[integer],result=integer,
                receiverIdentity='owner',receiverTypeIndex=12,receiverUnused=True,methodInfoUnused=True,
                evidence=dict(functionIndex=8,sha256='a'*64,segmentSha256='b'*64))
    arg=dict(metadataMethodIndex=10,name='Input',owner='Probe',static=True,parameters=[],result=integer,evidence={})
    def lift(at=8, **overrides):
        raw='00200041'+format(at,'02x')+'6a41001007410010080b'
        return object_ir(raw,fields,integer,owner_type='Probe',value_descriptor=lambda _:None,
                         calls={('direct',7,0):arg,('direct',8,0):dict(target,**overrides)})
    body=lift()
    op,=[v for v in body['stateIR']['operations'] if v['kind']=='unused-interior-receiver']
    assert (op['offset'],op['fieldIndex'],op['metadataMethodIndex'])==(8,42,9)
    run_managed(tmp_path,'''class Probe {
        static int calls; static int Input(){calls=calls*10+1;return 8;}
        int Apply(int n){calls=calls*10+2;return n+3;}
        int Run(){'''+body['source']+'''}
        static int Main(){return new Probe().Run()==11 && calls==12 ? 0:1;} }''')
    for change in (dict(at=9),dict(receiverUnused=False),dict(methodInfoUnused=False),dict(receiverTypeIndex=2),dict(virtual=True)):
        with pytest.raises(ValueError):lift(**change)
