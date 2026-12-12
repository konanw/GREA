import struct

import pytest

from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_value_abi import float_setter_offset, packed_store_offset, wide_property_transform
from recovery.code.wasm.test_erased_receiver import run_managed


VOID = dict(identity='void', storage='void', type='void')
INT = dict(identity='int', storage='int', type='int')
DOUBLE = dict(identity='double', storage='double', type='double')


def test_private_float_lane_requires_an_unmodified_argument_and_no_other_effects():
    for tail in ('0b','0f0b'):
        assert float_setter_offset(bytes.fromhex('002000200138020c'+tail)) == 12
    for body in ('002000200038020c0b','002000200138010c0b','00200020018c38020c0b',
                 '002000200138020c10030b','01017f2000200138020c0b'):
        assert float_setter_offset(bytes.fromhex(body)) is None


def test_complete_wide_getter_matches_only_its_original_conversion_and_scale(tmp_path):
    scale=struct.pack('<d',0.25)
    expression=b'\xb9\x44'+scale+b'\xa2'
    getter=bytes.fromhex('002000290300')+expression+bytes.fromhex('0f0b')
    transform=wide_property_transform(getter)
    assert transform==((0xb9,),(0x44,int.from_bytes(scale,'little')),(0xa2,))
    assert wide_property_transform(bytes.fromhex('0020002903000b'))==()
    for code in (getter.replace(b'\xa2',b'\xa0'),getter.replace(b'\x29\x03',b'\x29\x02'),
                 getter.replace(b'\x0f',b'\x10\x01\x0f')):
        assert wide_property_transform(code) is None
    proof=dict(name='Scaled',method=15,metadataFieldIndex=51,transform=transform)
    value=dict(identity='17:7',storage='struct',type='Instant',typeDefinitionIndex=7,opaqueI64=51)
    cell=dict(identity=value['identity'],storage='managed-i64',type='Instant',typeDefinitionIndex=7)
    ctor=dict(metadataMethodIndex=18,name='.ctor',owner='Instant',static=False,constructor=True,
              receiverTypeIndex=7,receiverIdentity=value['identity'],parameters=[INT],result=VOID,evidence={})
    def recover(body, prop=proof):
        return lower(body, {}, [], DOUBLE, object_abi=True, calls={('direct',6,0):ctor},
                     value_descriptor=lambda _:dict(value,scalarPayloadGetters=[prop]),
                     frame_plan=[(8,dict(size=8,alignment=8,fields={0:cell}))])
    body=bytes.fromhex('01017f 230041106b22022400 200241086a417941001006 2002290308')+expression+bytes.fromhex('200241106a24000f0b')
    result=recover(body)
    assert set(result['dependenciesNotClaimedRestored'])=={15,18}
    assert '.@Scaled' in result['source']
    run_managed(tmp_path,'''struct Instant {
        readonly long bits;
        public Instant(int n) { bits=n; }
        public double Scaled => bits * 0.25;
    }
    class Probe { double Read() { BODY } public static int Main() { return new Probe().Read()==-1.75 ? 0 : 1; } }
    '''.replace('BODY',result['source']))
    for altered in (body.replace(scale,struct.pack('<d',0.5)),body.replace(b'\xb9\x44',b'\xba\x44')):
        with pytest.raises(ValueError):
            recover(altered)
    with pytest.raises(ValueError):
        recover(body,dict(proof,metadataFieldIndex=52))


def test_packed_property_assignment_keeps_both_bit_patterns_and_the_setter_dependency(tmp_path):
    receiver=dict(name='host',type='Host',storage='reference',identity='18:4',typeDefinitionIndex=4)
    word=dict(name='bits',type='ulong',storage='ulong',identity='ulong')
    lanes={i:dict(storage='float',type='float',identity='float',target=n) for i,n in ((0,'X'),(4,'Y'))}
    setter=dict(type='Pair',components=lanes,property='Position',evidence=dict(metadataMethodIndex=19))
    body=bytes.fromhex('0020002001a736021020002001422088a73602140b')
    def run(code):
        return lower(code,{},[receiver,word],VOID,static=True,object_abi=True,
                     packed_property_write=lambda ti,at:setter if (ti,at)==(4,16) else None)
    result=run(body)
    assert result['dependenciesNotClaimedRestored']==[19]
    run_managed(tmp_path,'''struct Pair { public float X, Y; }
    class Host { public Pair Position { get; set; } }
    class Probe {
        static void Put(Host host, ulong bits) { BODY }
        public static int Main() {
            var host=new Host();
            Put(host,0xffc1234580000000UL);
            return System.BitConverter.SingleToInt32Bits(host.Position.X)==int.MinValue &&
                   System.BitConverter.SingleToInt32Bits(host.Position.Y)==unchecked((int)0xffc12345u) ? 0 : 1;
        }
    }'''.replace('BODY',result['source']))
    for code in (body.replace(b'\x42\x20',b'\x42\x1f'),body.replace(b'\x36\x02\x14',b'\x36\x02\x18')):
        with pytest.raises(ValueError):
            run(code)
    assert packed_store_offset([],0) is None


def test_folded_aggregate_return_requires_the_same_declaring_type_initialization():
    from grea.recovery.code.wasm.wasm_call_parameters import common_static_initialization
    choices=[(0,4),(1,5)]
    md=dict(methods=[dict(name='Make',declaringType=0),dict(name='Make',declaringType=1),
                     dict(name='.cctor',declaringType=1)],
            types=[dict(methodStart=0,methodCount=1),dict(methodStart=1,methodCount=2)])
    assert not common_static_initialization(choices,md)
    md['types'][1]['methodCount']=1
    assert common_static_initialization(choices,md)
    component=dict(identity='float',storage='float',type='float')
    pair=dict(identity='17:5',storage='struct',type='Pair',components={0:dict(component,target='X'),4:dict(component,target='Y')})
    target=dict(metadataMethodIndex=12,static=True,name='Make',owner='A',parameters=[],result=pair,methodInfoUnused=True,
                evidence=dict(segmentSha256='b'*64,functionIndex=6,sha256='a'*64))
    candidates=[target,dict(target,metadataMethodIndex=13,owner='B')]
    caller=bytes.fromhex('01017f230041106b22012400200141001006200141106a24000b')
    def recover(approved):
        return lower(caller,{},[],VOID,static=True,object_abi=True,
                     calls={('direct',6,0):dict(foldedCandidates=candidates,equivalentStaticInitialization=approved)})
    assert 'A.@Make()' in recover(True)['source']
    with pytest.raises(ValueError,match='shared by several methods'):
        recover(False)
