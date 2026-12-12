import hashlib

import pytest

from grea.recovery.code.wasm.wasm_boxed_parameters import comparable, implementations


T=dict(name='TItem',typeKind=30,number=0,genericContainerIndex=11,genericParameterIndex=14,methodParameter=True)
KIND={0:(28,127,'object'),1:(8,127,'int'),2:(10,126,'long'),3:(12,125,'float')}


def code(spec, *, extra=b'', argument=1, width=None, target=12):
    receiver=bytes.fromhex('2000')
    entry=bytes((0x20,argument))
    call=bytes((0x10,target))
    if spec==0:
        return b'\x00'+receiver+entry+extra+call+b'\x0b'
    store,align={1:(0x36,2),2:(0x37,3),3:(0x38,2)}[spec]
    # Frame, spill of the generic argument, lookup(!!0), box, one consumer, balanced restore.
    return (bytes.fromhex('01027f230041106b2103200324002003')+entry+bytes((store if width is None else width,align,0))+
            bytes.fromhex('200228021c41001006200341006a10072104')+extra+receiver+bytes.fromhex('2004')+call+
            bytes.fromhex('200341106a24000b'))


def recover(changes=None, *, klass=T, helper='box'):
    entries,functions={},{}
    leaf={f:dict(functionIndex=f,sha256=str(f)) for f in (6,7,12,13)}
    for spec,(_,abi,_) in KIND.items():
        b=(changes or {}).get(spec,code(spec))
        rec=dict(sha256=hashlib.sha256(b).hexdigest(),functionIndex=30+spec,offset=0,bytes=len(b),
                 typeSignature=dict(params=[127,abi,127],results=[]))
        functions[60+spec]=rec,b,'unit'
        entries[spec,60+spec,'unit',30+spec]=[]
    def specification(spec):
        k,_,name=KIND[spec]
        return 55,[],[dict(typeKind=k,name=name)]
    def lookup(segment,fn):
        assert fn==6
        return dict(segment=segment,functionIndex=fn)
    return implementations(entries,functions,argument=1,parameter=T,method_spec=specification,initializer=lambda sh:None,
        usage=lambda a:None,bindings={'unit':dict(globals=[],tables=[])},types={'unit':{}},
        dispatch=lambda sh,key:(sh,leaf[key[1]]),context=lambda n,k:(klass,dict(contextIndex=n)),lookup=lookup,
        runtime_check=lambda sh,key:dict(kind=helper,sourceHelper=leaf[key[1]]),shared_memory=set())


def test_boxed_parameter_equivalence_uses_all_registered_widths_and_keeps_the_actual_reference_slot():
    slot,proof=recover()
    assert slot==60 and [r['argumentType'] for r in proof]==['object','int','long','float']
    assert [r['conversion'].get('width') for r in proof]==[None,4,8,4]
    assert all(r['conversion']['context']['contextIndex']==0 for r in proof[1:])


@pytest.mark.parametrize('changes,reason',[
    ({2:code(2,width=0x36)},'width'),
    ({1:code(1,argument=0)},'width'),
    ({2:code(2,target=13)},'different managed effects'),
    ({1:code(1,extra=bytes.fromhex('20031a'))},'another use'),
    ({3:code(3,extra=bytes.fromhex('100c'))},'crosses a possible managed effect'),
    ({1:code(1,extra=bytes.fromhex('20041a'))},'multiple reaching definitions'),
    ({0:code(0,extra=bytes.fromhex('2201'))},'consumed before its managed call'),
])
def test_box_proof_rejects_divergent_or_escaping_values(changes,reason):
    with pytest.raises(ValueError,match=reason):
        recover(changes)


def test_box_proof_rejects_unrelated_method_context_and_unreviewed_conversion():
    with pytest.raises(ValueError,match='class differs'):
        recover(klass=dict(T,genericContainerIndex=15))
    with pytest.raises(ValueError,match='reviewed runtime helper'):
        recover(helper='unbox')


def test_box_can_be_a_direct_stack_operand_after_the_receiver_is_loaded():
    spill=bytes.fromhex('360200')
    indirect=bytes.fromhex('1007210420002004')
    direct=code(1).replace(spill,spill+bytes.fromhex('2000')).replace(indirect,bytes.fromhex('1007'))
    _,proof=recover({1:direct})
    assert proof[1]['conversion']['directOperand'] is True
    for interruption in (bytes.fromhex('100c'),bytes.fromhex('2001'),bytes.fromhex('2003')):
        with pytest.raises(ValueError):
            recover({1:direct.replace(spill,spill+interruption)})


def test_equivalence_tracks_parameter_identity_and_reaching_writes_across_register_reuse():
    sig=dict(params=[127,127],results=[])
    def shape(a,b):
        return comparable([(0x20,a),(0x21,b),(0x20,b),(0x0b,)],sig,(127,127),None,{})
    assert shape(1,0)==shape(1,2)==shape(1,3)
    assert shape(1,2)!=shape(0,2)
