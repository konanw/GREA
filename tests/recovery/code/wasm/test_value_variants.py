import hashlib

import pytest

from grea.recovery.code.wasm.wasm_value_variants import erase_boxes, implementations, name_frame_slots, same_shape


K=dict(name='TKey',typeKind=30,number=0,genericContainerIndex=11)
KIND={0:(28,'object'),1:(8,'int'),2:(11,'ulong'),3:(12,'float'),4:(28,'string')}
# static void Fill<TKey>(arg0, MethodInfo): key = context.produce(arg0); consume(arg0, key as object)
PRODUCE='2000 2001 28021c 280204 11{type:02x}00 2102'
FRAME='230041106b 2103 2003 2400'
RESTORE='2003 4110 6a 2400'


def code(spec, *, consumer=12, produced=PRODUCE, spill=None, after_box='', address=None, direct=False, context='2001 28021c 4100 1006'):
    if KIND[spec][0]==28:
        return bytes.fromhex('01017f'+produced.format(type=1)+'2000 2002 10%02x 0b'%consumer)
    width,store,locals_={1:(1,'360200','037f'),2:(2,'370300','017e027f'),3:(3,'380200','017d027f')}[spec]
    box='2003 2002 '+(spill or store)+context+(address or '2003')+'1007'
    use=('2000 '+box+'10%02x'%consumer) if direct else (box+'2104'+after_box+'2000 2004 10%02x'%consumer)
    return bytes.fromhex(('02' if spec>1 else '01')+locals_+FRAME+produced.format(type=width)+use+RESTORE+'0b')


def prove(changes=None, *, specs=(0,1,2,3), klass=K, helper='box', kinds=KIND):
    entries,functions={},{}
    leaf={f:dict(functionIndex=f,sha256=str(f)) for f in (6,7,12,13)}
    for spec in specs:
        b=(changes or {}).get(spec,code(spec) if spec in (0,1,2,3) else code(0))
        rec=dict(sha256=hashlib.sha256(b).hexdigest(),functionIndex=30+spec,offset=0,bytes=len(b),
                 typeSignature=dict(params=[127,127],results=[]))
        slot=60 if spec==4 and changes is None else 60+spec
        functions[slot]=rec if slot!=60 or spec==0 else functions[60][0],b,'unit'
        entries[spec,slot,'unit',functions[slot][0]['functionIndex']]=[]
    signatures={1:dict(params=[127],results=[127]),2:dict(params=[127],results=[126]),3:dict(params=[127],results=[125])}
    return implementations(entries,functions,parameters=[0],
        parameter_position=lambda td:td.get('number') if td.get('typeKind')==30 and td.get('genericContainerIndex')==11 else None,
        reference=lambda a:a['typeKind']==28,method_spec=lambda spec:(55,[],[dict(typeKind=kinds[spec][0],name=kinds[spec][1])]),
        initializer=lambda sh:None,usage=lambda a:None,bindings={'unit':dict(globals=[],tables=[])},types={'unit':signatures},
        dispatch=lambda sh,key:(sh,leaf[key[1]]),context=lambda n,k:(klass,dict(contextIndex=n)),
        lookup=lambda segment,fn:dict(segment=segment,functionIndex=fn),
        runtime_check=lambda sh,key:dict(kind=helper,sourceHelper=leaf[key[1]]),shared_memory=set())


def test_value_bodies_are_the_shared_body_with_their_own_representation_and_a_proved_box():
    shared,proof=prove()
    assert [key[0] for key in shared]==[0]
    assert [(r['methodSpecIndex'],r['representation']) for r in proof]==[(0,'reference-shared'),(1,'value'),(2,'value'),(3,'value')]
    assert [r['arguments'] for r in proof[1:]]==[{'0':'int'},{'0':'ulong'},{'0':'float'}]
    assert [[(b['parameter'],b['width'],b['frameOffset']) for b in r['boxes']] for r in proof[1:]]==[[(0,4,0)],[(0,8,0)],[(0,4,0)]]
    assert all(b['context']['contextIndex']==0 and b['box']['functionIndex']==7 for r in proof[1:] for b in r['boxes'])
    # Every reference instantiation registers the one shared function.
    shared,proof=prove(specs=(0,1,4))
    assert [key[0] for key in shared]==[0,4] and [r['representation'] for r in proof]==['reference-shared']*2+['value']
    # The box may stay on the operand stack, and may take its address as base + 0.
    assert prove({1:code(1,direct=True)},specs=(0,1))[1][1]['boxes'][0]['directOperand'] is True
    assert prove({1:code(1,address='2003 4100 6a')},specs=(0,1))[1][1]['boxes'][0]['frameOffset']==0


@pytest.mark.parametrize('changes,options,reason',[
    ({1:code(1,consumer=13)},{},'beyond its value representation'),
    ({2:code(2,produced=PRODUCE+'2000 2002 1a 1a')},{},'beyond its value representation'),
    ({2:code(2,spill='360200')},{},'spill width differs'),
    ({1:code(1,spill='360210')},{},'beyond its value representation'),   # spill and box address differ
    ({1:code(1,after_box='4100 2102')},{},'redefined before the box is used'),
    ({1:code(1,after_box='2000 2104')},{},'joins another definition|unused'),
    ({1:code(1,context='2001 4100 2101 1a 28021c 4100 1006')},{},'MethodInfo was overwritten|beyond its value'),
    ({},dict(klass=dict(K,number=1)),'not a value-instantiated parameter'),
    ({},dict(klass=dict(K,typeKind=19)),'not a value-instantiated parameter'),
    ({},dict(helper='castclass'),'reviewed runtime helper'),
    ({},dict(specs=(1,2)),'one reference-shared function'),
    ({},dict(specs=(0,)),'one reference-shared function'),
    ({4:code(0,consumer=13)},dict(specs=(0,1,4)),'one reference-shared function'),
    ({},dict(kinds={**KIND,3:(17,'Game.Pair')}),'not a primitive'),
])
def test_value_variant_proof_refuses_any_other_difference(changes,options,reason):
    with pytest.raises(ValueError,match=reason):
        prove(changes,**options)


def test_shape_rows_may_differ_only_where_the_shared_body_moves_a_word():
    read=lambda kind,origin=(('def',3),):(0x20,kind,origin)
    call=lambda *params,result=127:(-3,tuple(params),(result,))
    assert same_shape([read(127),call(127,127)],[read(126),call(127,126)],{126})
    assert same_shape([read(127),call(127,127)],[read(127),call(127,127)],{126})
    assert not same_shape([read(127)],[read(126)],{125})
    assert not same_shape([read(127)],[read(126,(('def',4),))],{126})
    assert not same_shape([read(126)],[read(127)],{127})
    assert not same_shape([call(127,127)],[call(127,126,127)],{126})
    assert not same_shape([call(127,result=127)],[call(127,result=126)],{125})
    assert not same_shape([(0x36,2,8)],[(0x37,3,8)],{126})
    assert not same_shape([read(127)],[read(127),read(127)],{126})


def test_a_body_without_a_private_frame_has_no_box_to_erase():
    rows=[(0x20,0),(0x0b,)]
    assert erase_boxes(rows,None,1,None,None)==(rows,[])


def test_private_frame_slots_are_named_by_first_access_only_through_the_frame_pointer():
    frame=dict(local=5,size=32)
    fp=(0x20,5)
    def body(a,b):
        return [fp,(0x41,0),(0x36,2,a), fp,(0x41,a),(0x6a,),(0x1a,), fp,(0x20,1),(0x37,3,b), fp,(0x28,2,a),(0x1a,),
                fp,(0x29,3,b),(0x1a,),(0x0b,)]
    assert name_frame_slots(body(12,16),frame)==name_frame_slots(body(28,8),frame)
    assert name_frame_slots(body(12,16),frame)!=name_frame_slots(body(12,12),frame)       # two slots became one
    named=name_frame_slots(body(12,16),frame)
    assert named[2]==(0x36,2,('frame-slot',0)) and named[4]==(0x41,('frame-slot',0)) and named[9]==(0x37,3,('frame-slot',1))
    # Offsets of any other base, and a store whose value is not one operand, keep their numbers.
    other=[(0x20,1),(0x28,2,12),(0x1a,), fp,(0x20,1),(0x20,2),(0x6a,),(0x36,2,12),(0x0b,)]
    assert name_frame_slots(other,frame)==other
    assert name_frame_slots(other,None)==other
