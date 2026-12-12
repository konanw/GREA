"""Nested wide value records are copied by their complete proved field layout."""
import json
import hashlib
import struct
from pathlib import Path
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_value_abi import record_components, record_initializer, supports_generic_value_copy
from recovery.code.wasm.test_scalar_value_abi import fixture as scalar_fixture, LONG, RECORD
from recovery.test_wasm_code_sources import section, uleb


def components():
    a=dict(RECORD,target='X',sourceFieldVisibility=6,sourceFieldReadonly=False)
    return record_components({0:a,8:dict(a,target='Y')},2,False,lambda d:d)

PAIR=dict(identity='17:2',storage='struct',type='Pair',components=components())


def test_generic_byref_value_uses_the_registered_extent_without_copying_it():
    from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods

    class Metadata(LayoutMethods):
        open_method_arguments = {}
        closed_primitives = {'int'}
        md = dict(types=[dict(byvalTypeIndex=4)])

        def value_type_definition(self, index):
            return index == 0

        def descriptor(self, index, owner):
            assert index == 4
            return dict(PAIR, typeDefinitionIndex=0)

        def compact_value_size(self, index):
            return 16 if index == 0 else None

    metadata = Metadata()
    operand = dict(typeKind=17, typeDefinitionIndex=0, name='Pair')
    assert metadata.closed_descriptor(operand, 1, False, by_ref='ref')['payloadBytes'] == 16
    assert metadata.closed_descriptor(operand, 1, False, by_ref='out')['closedValueReference']
    with pytest.raises(ValueError, match='separate lowering'):
        metadata.closed_descriptor(operand, 1, False)
    with pytest.raises(ValueError, match='separate lowering'):
        metadata.closed_descriptor(dict(operand, pinned=True), 1, False, by_ref='ref')


def test_direct_value_copy_wrapper_reaches_exact_spec_and_preserves_ref_identity():
    from grea.recovery.code.wasm.state_fragment_types import TypeMethods

    # Receiver, ref argument and MethodInfo go through unchanged. Only the
    # eight-byte by-value argument is copied to the private frame.
    frame = '01017f230041106b22042400'
    copy = '20042002290300370300'
    dispatch = '20002001200420031007'
    restore = '200441106a24000b'
    abi = dict(params=[127]*4, results=[])
    parameters = [dict(PAIR, byRef='ref', typeDefinitionIndex=0), dict(PAIR, typeDefinitionIndex=0)]

    class Metadata(TypeMethods):
        def payload_size(self, index):
            return 8 if index == 0 else None

    def bind(code, parameters=parameters, spec=9, stack='__stack_pointer'):
        data = bytes.fromhex(code)
        metadata = Metadata()
        metadata.module_bytes = {'source': data}
        metadata.modules = {'source': {7: dict(typeSignature=abi, sha256='callee')}}
        metadata.generic_specs = {('source', 7): [9]}
        metadata.binding_imports = {'source': dict(globals=[dict(module='env', name=stack, type=127, mutable=1)])}
        return metadata.generic_value_copy_target('source', dict(typeSignature=abi, offset=0, bytes=len(data)),
                                                  abi, parameters, 1, dict(methodSpecIndex=spec))

    body = frame+copy+dispatch+restore
    assert bind(body)['copies'] == [dict(leadIndex=2, sourceParameter=2, bytes=8)]
    assert bind(body, spec=10) is None
    assert bind(body, stack='other') is None
    assert bind(body, [parameters[0], dict(parameters[1], byRef='ref')]) is None
    assert bind(frame+copy.replace('290300', '290304')+dispatch+restore) is None
    assert bind(frame+copy+dispatch.replace('2003', '4100')+restore) is None
    assert bind(frame+copy+dispatch+restore.replace('4110', '4120')) is None


def test_generic_value_copy_checks_all_registered_bytes_and_writable_fields():
    field = dict(storage='float',sourceFieldVisibility=6)
    coordinates = {0:field,4:field,8:field}
    assert supports_generic_value_copy(coordinates,12,0x08)
    assert supports_generic_value_copy(PAIR['components'],16,0x08)
    for layout,size,flags in ((coordinates,16,0x08),(coordinates,12,0x10),({0:field,8:field},12,0x08),
                              ({0:field,2:field},8,0x08),({},0,0x08)):
        assert not supports_generic_value_copy(layout,size,flags)
    for change in (dict(storage='reference'),dict(sourceFieldReadonly=True),dict(sourceFieldVisibility=1),
                   dict(sourceExplicitLayout=True),dict(targetApiAdapter='property')):
        assert not supports_generic_value_copy({**coordinates,4:dict(field,**change)},12,0x08)


def test_nested_layout_keeps_each_path_and_exact_width():
    c=components();assert set(c)=={0,8}
    assert [f['target']for f in c.values()]==['X.@Bits','Y.@Bits']
    text=record_initializer(PAIR,{0:'a',8:'b'})
    assert text=='new Pair { @X = new Example.Number { @Bits = a }, @Y = new Example.Number { @Bits = b } }'
    assert not record_components({0:dict(LONG),12:dict(LONG,target='Other')},2,False,lambda d:d)
    assert not record_components({0:dict(RECORD,target='X',sourceFieldVisibility=1)},1,False,lambda d:d)


def test_wide_hidden_return_requires_all_nested_leaves():
    code='0020002001290300370300200020012903083703080b'
    r=lower(bytes.fromhex(code),{},[dict(PAIR,name='p')],PAIR,static=True,object_abi=True)
    assert 'greaResult.@X.@Bits ='in r['source']and 'greaResult.@Y.@Bits ='in r['source']
    with pytest.raises(ValueError,match='incomplete hidden return'):
        lower(bytes.fromhex('00200020012903003703000b'),{},[dict(PAIR,name='p')],PAIR,static=True,object_abi=True)


def scratch_call(*,incomplete=False):
    # Scratch 16 bytes initialized as two i64 stores; call takes Pair by value
    # and returns Pair through the same address. Reads must precede overwrites.
    prefix='01017f230041106b2201240020014207370300'
    if not incomplete:prefix+='20014279370308'
    body=prefix+'2001200141001007200141106a24000b'
    target=dict(metadataMethodIndex=7,name='Change',owner='Probe',static=True,parameters=[PAIR],result=PAIR,evidence={})
    return lower(bytes.fromhex(body),{},[],dict(identity='void',storage='void',type='void'),static=True,object_abi=True,calls={('direct',7,0):target})


def test_nested_argument_reads_packed_scratch_bits_and_call_result_copies_back():
    r=scratch_call();assert 'Probe.@Change(new Pair { @X = new Example.Number'in r['source']
    assert '.@X.@Bits'in r['source']and '>> 32'in r['source']
    with pytest.raises(ValueError,match='definite write'):scratch_call(incomplete=True)


def fixture(root):
    args=scalar_fixture(root);p=Path(args.manifest);q=json.loads(p.read_text());raw=bytearray((root/'metadata').read_bytes())
    at,size=struct.unpack_from('<II',raw,8+2*8);names=raw[at:at+size];extra=len(names);names+=b'Extra\0';struct.pack_into('<II',raw,8+2*8,len(raw),len(names));raw.extend(names)
    at,size=struct.unpack_from('<II',raw,8+11*8);fields=raw[at:at+size]+struct.pack('<IiI',extra,3,0x04000002);struct.pack_into('<II',raw,8+11*8,len(raw),len(fields));raw.extend(fields)
    at=struct.unpack_from('<I',raw,8+19*8)[0];struct.pack_into('<H',raw,at+88+68,2)
    (root/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(root/'dump').read_text().replace('long Bits; // 0x0','long Bits; // 0x0\npublic long Extra; // 0x8');(root/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    wasm=(root/'module').read_bytes();pos=8;rebuilt=bytearray(wasm[:8])
    def read():
        nonlocal pos
        n=shift=0
        while True:
            v=wasm[pos];pos+=1;n|=(v&127)<<shift
            if not v&128:return n
            shift+=7
    while pos<len(wasm):
        tag=wasm[pos];pos+=1;size=read();data=bytearray(wasm[pos:pos+size]);pos+=size
        if tag==1:data=bytes.fromhex('0160047f7f7f7f00')
        if tag==10:
            bodies=[bytes.fromhex('00200020012002410010010b'),bytes.fromhex('002000200129030020022903007e3703002000200129030820022903087c3703080b')]
            data=b'\2'+b''.join(uleb(len(v))+v for v in bodies)
        if tag==11:
            memory=bytearray(data[-512:]);struct.pack_into('<II',memory,400,8,16);data=data[:-512]+memory
        rebuilt.extend(section(tag,data))
    (root/'module').write_bytes(rebuilt);q['segments'][0]['sha256']=hashlib.sha256(rebuilt).hexdigest();p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest();return args


def test_raw_aggregate_signature_uses_hidden_return_and_public_fields(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text())
    assert not r['blockedMethods'],r['blockedMethods']
    a,b=r['methods'];assert a['dependenciesNotClaimedRestored']==[1]
    assert 'greaResult.@Extra ='in a['source']and 'greaResult.@Bits ='in a['source']
    assert 'greaResult.@Extra ='in b['source']


def test_native_aggregate_result_and_argument_copy_preserve_all_bits(tmp_path):
    import subprocess
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    r=json.loads(Path(prepare(fixture(tmp_path/'source'))['report']).read_text());run,multiply=[m['source']for m in r['methods']]
    # A separate one-field value type supplies the nested-record probe.
    nested=record_components({0:dict(RECORD,type='Cell',target='X',sourceFieldVisibility=6),8:dict(RECORD,type='Cell',target='Y',sourceFieldVisibility=6)},2,False,lambda d:d)
    pair=dict(PAIR,components=nested)
    change=dict(metadataMethodIndex=7,name='Change',owner='Probe',static=True,parameters=[pair],result=pair,evidence={})
    observe=dict(change,metadataMethodIndex=8,name='Observe',result=dict(identity='void',storage='void',type='void'))
    body='01017f230041106b2201240020014207370300200142793703082001200141001007200141001008200141106a24000b'
    scratch=lower(bytes.fromhex(body),{},[],dict(identity='void',storage='void',type='void'),static=True,object_abi=True,calls={('direct',7,0):change,('direct',8,0):observe})['source']
    source='''namespace Example {
    public struct Number { public long Bits,Extra;
      public static Number operator *(Number a,Number b) { Host.Calls++; MULTIPLY }
    }
    public class Host { public static int Calls;
      public static Number Run(Number a,Number b) { RUN }
      public static int Main() {
        foreach(long x in new[]{long.MinValue,-1L,0L,7L,long.MaxValue}) foreach(long y in new[]{long.MinValue,-7L,0L,3L,long.MaxValue}) {
          var a=new Number{Bits=x,Extra=y}; var b=new Number{Bits=y,Extra=x}; Calls=0;
          var r=Run(a,b);if(r.Bits!=unchecked(x*y)||r.Extra!=unchecked(y+x)||Calls!=1||a.Bits!=x||a.Extra!=y) return 1;
        }
        Probe.Run();if(Probe.Calls!=1||Probe.Seen.X.Bits!=long.MaxValue||Probe.Seen.Y.Bits!=long.MinValue) return 2;
        Probe.Fail=true;try { Probe.Run();return 3; } catch(System.InvalidOperationException) {}
        return Probe.Calls==2?0:4;
      }
    }}
    public struct Cell {public long Bits;}
    public struct Pair {public Cell X,Y;}
    public class Probe {public static Pair Seen;public static int Calls;public static bool Fail;
      public static Pair Change(Pair p) {Calls++;if(p.X.Bits!=7||p.Y.Bits!=-7)throw new System.Exception();if(Fail)throw new System.InvalidOperationException();p.X.Bits=long.MaxValue;p.Y.Bits=long.MinValue;return p;}
      public static void Observe(Pair p) {Seen=p;}
      public static void Run() { SCRATCH }
    }'''.replace('MULTIPLY',multiply).replace('RUN',run).replace('SCRATCH',scratch)
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr


def test_value_instance_receiver_uses_unboxed_offset_from_raw_registration(tmp_path):
    # A private payload is legal through its own value-type receiver; it is not
    # a public aggregate/initializer contract for foreign callers.
    from recovery.code.wasm.test_state_fragments import fixture as state_fixture
    _,make_args=state_fixture(tmp_path,field_kind=10,setter_abi='7e',setter_body='00200020013703000b');args=make_args()
    p=Path(args.manifest);q=json.loads(p.read_text());raw=bytearray((tmp_path/'metadata').read_bytes())
    at,size=struct.unpack_from('<II',raw,8+2*8);strings=raw[at:at+size];name=len(strings);strings+=b'ValueType\0';struct.pack_into('<II',raw,8+2*8,len(raw),len(strings));raw.extend(strings)
    at=struct.unpack_from('<I',raw,8+19*8)[0];struct.pack_into('<I',raw,at+88,name);struct.pack_into('<i',raw,at+16,4);struct.pack_into('<i',raw,at+88+8,4)
    (tmp_path/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(tmp_path/'dump').read_text().replace('public class Node','public struct Node').replace('public class Object','public class ValueType').replace('// 0x8','// 0x0').replace('object','long');(tmp_path/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    wasm=(tmp_path/'module').read_bytes();pos=8;rebuilt=bytearray(wasm[:8])
    def read():
        nonlocal pos
        n=shift=0
        while True:
            v=wasm[pos];pos+=1;n|=(v&127)<<shift
            if not v&128:return n
            shift+=7
    while pos<len(wasm):
        tag=wasm[pos];pos+=1;size=read();data=bytearray(wasm[pos:pos+size]);pos+=size
        if tag==1:data=bytes.fromhex('0360027f7f017e60037f7e7f0060027f7f00')
        if tag==10:
            bodies=[bytes.fromhex(v)for v in ('0020002903000b','00200020013703000b','000b')];data=b'\3'+b''.join(uleb(len(v))+v for v in bodies)
        if tag==11:
            memory=bytearray(data[-512:]);struct.pack_into('<I',memory,260,(17<<16)|6);struct.pack_into('<I',memory,56,5);struct.pack_into('<I',memory,144,288);struct.pack_into('<II',memory,288,1,(18<<16)|6);data=data[:-512]+memory
        rebuilt.extend(section(tag,data))
    (tmp_path/'module').write_bytes(rebuilt);q['segments'][0]['sha256']=hashlib.sha256(rebuilt).hexdigest();p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest()
    r=json.loads(Path(prepare(args)['report']).read_text());m={x['metadataMethodIndex']:x for x in r['methods']}
    assert 0 in m and 1 in m,r['blockedMethods']
    assert 'this.@backing'in m[0]['source']and 'this.@backing ='in m[1]['source']
