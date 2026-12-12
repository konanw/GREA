import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.wasm_event_accessors import update_shape
from grea.recovery.code.wasm.wasm_generic_sharing import argument_proofs
from grea.recovery.code.wasm.wasm_shared_events import effective_entries, specialization_bindings, template_field
from grea.recovery.code.wasm.wasm_rgctx_statics import class_lookup_body


# MethodInfo is the third argument. All five scratch registers are disjoint
# from it and the receiver address must survive the calls inside the loop.
EVENT = bytes.fromhex(
    '01057f 200041186a2104 20002802182100 0340 20002106 2000200141001002 '
    '2002280210280260410310051003 2107 20042802002103 20002003462105 '
    '20042007200320051b360200 2000200320051b2100 20062000470d000b0b')
LOOKUP = bytes.fromhex('00200020014102746a28020010060f0b')


def test_shared_update_binds_the_original_method_class_and_lookup():
    offset, ctx, op, cast = update_shape(EVENT, shared=True)
    assert (offset,ctx,op,cast)==(24,dict(contextIndex=3,lookup=('direct',5,None)),('direct',2,None),('direct',3,None))
    with pytest.raises(ValueError): update_shape(EVENT)
    assert class_lookup_body(LOOKUP)==6
    with pytest.raises(ValueError): class_lookup_body(LOOKUP.replace(bytes.fromhex('410274'),bytes.fromhex('410174')))


@pytest.mark.parametrize('change', [('2002280210','2001280210'),('280260','28025c'),('21042000','21022000'),
                                    ('21072004','21062004'),('200720032005','200320072005'),('470d00','470d01')])
def test_shared_update_rejects_wrong_context_or_exchange(change):
    with pytest.raises(ValueError):
        update_shape(EVENT.replace(*[bytes.fromhex(x) for x in change]),shared=True)


def specialize(kind=18, *, canonical=(10,), nested=False):
    ref = dict(typeKind=18,typeDefinitionIndex=3,name='Item')
    concrete = dict(ref,typeKind=kind)
    if nested:
        concrete = dict(typeKind=21,name='Box<T>',definition=ref,arguments=[dict(typeKind=19,genericParameterIndex=2)])
    args = {10:[dict(typeKind=28,name='object')],11:[concrete]}
    reference=lambda td: td['typeKind'] in (18,21,28)
    return specialization_bindings(args,canonical,1,lambda n:(2,args[n],[]),reference,
                                   lambda a,b:argument_proofs(a,b,reference,lambda _:None))


def test_reference_sharing_requires_the_registered_canonical_instantiation():
    rows = specialize()
    assert rows[1]['implementationMethodSpec']==10 and rows[1]['argumentSharing']==[dict(kind='shared-reference')]
    for opts in (dict(kind=17),dict(canonical=(11,)),dict(nested=True),dict(canonical=())):
        with pytest.raises(ValueError): specialize(**opts)


ABI = dict(params=[127]*3,results=[])
STUB = bytes.fromhex('00100120002001200223001101000b')


def effective(*, body=STUB, table='functions', global_name='__wasm_split_waitTableId', wait='wait', active=9):
    views = {}
    for sh,name in [('first','functions'),('second',table)]:
        views[sh] = dict(tables=[dict(module='env',name=name,elementType=112)],globals=[
            dict(module='wasm_split',name=global_name,type=127,mutable=1)])
    stub = dict(typeSignature=ABI,bytes=len(body),offset=0,sha256='a',functionIndex=8)
    real = dict(typeSignature=ABI,functionIndex=9)
    modules = dict(first={8:stub},second={9:real})
    imports = dict(first={1:dict(module='wasm_split',name=wait,signature=dict(params=[],results=[]))})
    return effective_entries([(1,2,'first',8),(1,2,'second',9)],{1:5},{5:(dict(real,functionIndex=active),None,'second')},
                             modules,dict(first=body),dict(first={1:ABI}),imports,views)


def test_shadowed_wait_forwards_original_arguments_to_the_same_table():
    entries=effective()
    assert list(entries)==[(1,5,'second',9)]
    assert entries[1,5,'second',9][0]['functionIndex']==8


@pytest.mark.parametrize('opts',[dict(body=STUB.replace(b'\x20\x02',b'\x20\x00')),
                                dict(table='other'),dict(global_name='other'),dict(wait='custom'),dict(active=10)])
def test_unrelated_split_forwarder_does_not_authorize_the_final_body(opts):
    with pytest.raises(ValueError): effective(**opts)


def field(*, offset=24, value_offset=12, template_offset=0, packing=0xc00, foreign=False):
    ident = dict(typeKind=19,number=0,genericContainerIndex=2,name='T',genericParameterIndex=3)
    action = dict(typeKind=21,name='Action<T>',definition=dict(typeKind=18,typeDefinitionIndex=4),
                  arguments=[ident])
    types = {0:dict(typeKind=28),1:dict(typeKind=17,typeDefinitionIndex=2),2:dict(typeKind=12),
             3:ident,4:action,5:dict(typeKind=2)}
    owner=dict(index=1,flags=0,parentTypeIndex=0,fieldStart=0,fieldCount=4)
    record=dict(index=2,flags=8,genericContainerIndex=-1,fieldStart=4,fieldCount=2)
    root=dict(index=0,fieldCount=0)
    fields=[dict(index=i,name=n,typeIndex=t) for i,(n,t) in enumerate(
        [('item',3),('point',1),('enabled',5),('Changed',4),('x',2),('y',2)])]
    # Source type, size and field-offset registration arrays.
    words={124:6,128:400,140:3,144:500,148:3,152:600,
           504:700,508:740,600:800,604:820,608:840,800:8,820:0,840:16,
           700:0,704:template_offset,708:0,712:0,740:8,744:value_offset}
    for k in types: words[400+4*k]=1000+8*k;words[1004+8*k]=1
    image=SimpleNamespace(word=lambda a:words[a],words=lambda a,n:[words[a+i*4] for i in range(n)])
    raw=bytearray(512);struct.pack_into('<I',raw,8+19*8,200)
    struct.pack_into('<I',raw,200+88+80,packing);struct.pack_into('<I',raw,200+176+80,0xc19)
    decl=SimpleNamespace(row=owner, md=dict(types=[root,owner,record],fields=fields),
                         resolver=SimpleNamespace(registered_type=types.__getitem__),
                         parameter=lambda x: x if x==ident else pytest.fail('foreign parameter'),
                         type=lambda n:dict(type=types[n]['name'],storage='reference'))
    block='\n'.join('private Field '+f['name']+'; // 0x0'for f in fields[:4])
    event=dict(name='Changed',sourceTypeIndex=3 if foreign else 4,eventIndex=10,token='0x14000001')
    return template_field(decl,raw,image,100,block,event,offset,root)


def test_zero_template_offset_requires_complete_verified_wasm32_layout():
    f,proof=field()
    assert f['metadataFieldIndex']==3 and f['offset']==24
    assert [row['offset'] for row in proof['fields']]==[8,12,20,24]
    for opts in (dict(offset=20),dict(value_offset=16),dict(template_offset=4),dict(packing=0xc40),dict(foreign=True)):
        with pytest.raises(ValueError): field(**opts)
