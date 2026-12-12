"""Scalar record ABI uses raw layouts and preserves managed operator calls."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_value_abi import scalar_record_field, operator_contract, wasm_type
from recovery.test_wasm_code_sources import section, uleb

LONG=dict(identity='long',storage='long',type='long',target='Bits',sourceFieldVisibility=6,sourceFieldReadonly=False,metadataFieldIndex=0)
RECORD=dict(identity='17:1',storage='struct',type='Example.Number',typeDefinitionIndex=1,scalarAbiField=LONG)
VOID=dict(identity='void',storage='void',type='void')


def fixture(root, *, visibility=6, readonly=False, offset=8, wrong_abi=False, has_ctor=False):
    root.mkdir(exist_ok=True);strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    for i,(ns,n,fc,ms,mc,parent)in enumerate([('Example','Host',0,0,1,2),('Example','Number',1,1,1+int(has_ctor),2),('System','ValueType',0,2+int(has_ctor),0,-1)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,-1,parent,-1,-1,1,0,ms,0,0,0,-1,0,0,mc,0,fc,0,0,0,0,0,0,0x02000001+i))
    methods=[]
    for i,(n,owner,ret,ps,pc,flags)in enumerate([('Run',0,1,0,2,0x16),('op_Multiply',1,1,2,2,0x816)]+([('.ctor',1,4,4,0,6)]if has_ctor else[])):
        methods.append(struct.pack('<IiiiiIHHHH',name(n),owner,ret,ps,-1,0x06000001+i,flags,0,65535,pc))
    params=b''.join(struct.pack('<IIi',name(n),0x08000001+i,1)for i,n in enumerate(['a','b','a','b']))
    fields=struct.pack('<IiI',name('Bits'),3,0x04000001)
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,b''.join(methods)),(10,params),(11,fields),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(512)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*values)
    put(32+24,5,128);put(32+40,3,192);put(192,0,400,0);put(400,offset)
    for i,kind in enumerate([18,17,18,10,1]):
        put(128+i*4,256+i*8);put(256+i*8,i if i<3 else 0,kind<<16|(visibility|int(readonly)*0x20 if i==3 else 6))
    bodies=[bytes.fromhex('0020002001410010010b'),bytes.fromhex('00200020017e0b')]
    wasm=b'\0asm\1\0\0\0'+section(1,bytes.fromhex('0260037e7e7f017e60037f7f7f017e'))+section(3,bytes([2,int(wrong_abi),0]))+section(4,b'\1\x70\0\2')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b020001'))+section(10,b'\2'+b''.join(uleb(len(v))+v for v in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public static Example.Number Run(Example.Number a, Example.Number b) { }
}
// Namespace: Example
public struct Number // TypeDefIndex: 1
{
VISIBILITY READONLYlong Bits; // 0x0
// RVA: 0x1
public static Example.Number op_Multiply(Example.Number a, Example.Number b) { }
CTOR
}
// Namespace: System
public class ValueType // TypeDefIndex: 2
{
}
'''.replace('VISIBILITY','public'if visibility==6 else'private').replace('READONLY','readonly 'if readonly else'').replace('CTOR','// RVA: -1\npublic void .ctor() { }'if has_ctor else'')
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    q=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0,1])
    p=pin('request.json',json.dumps(q).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def test_raw_single_field_signature_and_operator_are_bound(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text())
    assert not r['blockedMethods'],r['blockedMethods']
    a,b=r['methods'];assert a['dependenciesNotClaimedRestored']==[1]
    assert '@a.@Bits'in a['source']and ' * 'in a['source']and 'new Example.Number'in a['source']
    assert b['kind']=='typed-object-ir'and 'new Example.Number'in b['source']
    assert 'Example.Number a'in a['qualifiedSignature']


@pytest.mark.parametrize('bad',[dict(visibility=1),dict(readonly=True),dict(offset=12),dict(wrong_abi=True),dict(has_ctor=True)])
def test_unproved_layout_constructor_or_abi_stays_blocked(tmp_path,bad):
    r=json.loads(Path(prepare(fixture(tmp_path,**bad))['report']).read_text())
    assert not any(m['metadataMethodIndex']==0 for m in r['methods'])
    assert r['blockedMethods']


@pytest.mark.parametrize('fields,count,ctor',[
    ({},0,False),({0:LONG,8:LONG},2,False),({0:LONG},2,False),({8:LONG},1,False),
    ({0:dict(LONG,storage='reference')},1,False),({0:LONG},1,True),
])
def test_hidden_state_and_non_scalar_layout_are_not_projected(fields,count,ctor):
    assert scalar_record_field(fields,count,ctor)is None


def test_parameter_register_reuse_projects_scalar_before_branch_merge():
    r=lower(bytes.fromhex('0020010440200042017c21000b20000b'),{},[dict(RECORD,name='a'),dict(identity='int',storage='int',type='int',name='flag')],RECORD,static=True,object_abi=True)
    assert '@a.@Bits'in r['source']and 'new Example.Number'in r['source']
    assert 'Example.Number greaVar'not in r['source']


@pytest.mark.parametrize('body_inline',[True,False])
@pytest.mark.parametrize('native_results',[[0x7e],[0x7f],[]])
def test_inlined_scalar_result_keeps_its_native_word(body_inline,native_results):
    # The source getter reads a private word before the caller adds one.
    receiver=dict(identity='18:0',storage='reference',type='Example.Host',typeDefinitionIndex=0,name='host')
    tail=[(0x29,3,8)] if body_inline else [(0x28,2,8),(0xac,)]
    target=dict(metadataMethodIndex=7,name='get_Number',propertyKind='get',propertyName='Number',
                result=RECORD,parameters=[],receiverTypeIndex=0,nativeResults=native_results,
                nodes=[(0x20,0),*tail] if body_inline else tail,evidence={})
    options=(dict(inline_bodies=lambda ti:[target]) if body_inline else dict(inlined_methods=lambda ti,row:[target]))
    code=bytes.fromhex('002000'+('290308' if body_inline else '280208ac')+'42017c0b')
    def recover():
        return lower(code,{},[receiver],LONG,static=True,object_abi=True,receiver_compatible=lambda a,b:a==b,**options)
    if native_results != [0x7e]:
        with pytest.raises(ValueError,match='inlined scalar result ABI differs'):
            recover()
    else:
        lifted=recover()
        assert lifted['source'].count('.@Number')==1
        assert '.@Bits' in lifted['source'] and ' + ' in lifted['source']
        assert any(op['kind']=='inlined-scalar-value-result' for op in lifted['stateIR']['operations'])


@pytest.mark.parametrize('name,params,result',[
    ('op_Increment',[RECORD],RECORD),('op_True',[RECORD],dict(identity='bool',storage='bool',type='bool')),
    ('op_Multiply',[RECORD],RECORD),('op_Equality',[RECORD,RECORD],RECORD),
    ('op_Explicit',[dict(RECORD,byRef='ref')],LONG),
])
def test_non_invocable_or_mismatched_operator_shapes_are_rejected(name,params,result):
    with pytest.raises(ValueError):operator_contract(name,0x816,params,result)


def test_native_scalar_bits_calls_order_overflow_and_exceptions(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    r=json.loads(Path(prepare(fixture(tmp_path/'source'))['report']).read_text());run,multiply=[m['source']for m in r['methods']]
    def call(name,ps,ret):return dict(metadataMethodIndex=7,name=name,owner='Example.Number',static=True,parameters=ps,result=ret,evidence={},**operator_contract(name,0x816,ps,ret))
    unary=lower(bytes.fromhex('002000410010070b'),{},[dict(RECORD,name='a')],RECORD,static=True,object_abi=True,calls={('direct',7,0):call('op_UnaryNegation',[RECORD],RECORD)})['source']
    convert=lower(bytes.fromhex('002000410010070b'),{},[dict(RECORD,name='a')],LONG,static=True,object_abi=True,calls={('direct',7,0):call('op_Explicit',[RECORD],LONG)})['source']
    # Original operand evaluations must precede the operator, once each.
    left=dict(metadataMethodIndex=8,name='Left',owner='Example.Host',static=True,parameters=[],result=RECORD,evidence={})
    right=dict(left,metadataMethodIndex=9,name='Right')
    ordered=lower(bytes.fromhex('004100100841001009410010070b'),{},[],RECORD,static=True,object_abi=True,calls={('direct',8,0):left,('direct',9,0):right,('direct',7,0):call('op_Multiply',[RECORD,RECORD],RECORD)})['source']
    source='''namespace Example {
    public struct Number { public long Bits;
      public static Number operator *(Number a,Number b) { Host.Order=Host.Order*10+3; Host.Calls++; if(Host.Fail) throw new System.InvalidOperationException(); MULTIPLY }
      public static Number operator -(Number a) { return new Number {Bits=unchecked(-a.Bits)}; }
      public static explicit operator long(Number a) { return a.Bits; }
    }
    public class Host { public static int Order,Calls; public static bool Fail;
      public static Number Left() {Order=Order*10+1;return new Number{Bits=3};}
      public static Number Right() {Order=Order*10+2;return new Number{Bits=-7};}
      public static Number Run(Number a,Number b) { RUN }
      public static Number Negate(Number a) { UNARY }
      public static long Convert(Number a) { CONVERT }
      public static Number Ordered() { ORDERED }
      public static int Main() {
        foreach(long x in new[]{long.MinValue,-100L,-1L,0L,1L,37L,long.MaxValue}) foreach(long y in new[]{long.MinValue,-7L,0L,3L,long.MaxValue}) {
          var a=new Number{Bits=x}; var b=new Number{Bits=y}; Calls=0;
          if(Run(a,b).Bits!=unchecked(x*y)||Calls!=1||a.Bits!=x||b.Bits!=y) return 1;
          if(Negate(a).Bits!=unchecked(-x)||Convert(a)!=x) return 2;
        }
        Order=0;Calls=0;if(Ordered().Bits!=-21||Order!=123||Calls!=1) return 3;
        Order=0;Calls=0;Fail=true;try { Ordered();return 4; } catch(System.InvalidOperationException) {}
        return Order==123&&Calls==1?0:5;
      }
    }}'''.replace('MULTIPLY',multiply).replace('RUN',run).replace('UNARY',unary).replace('CONVERT',convert).replace('ORDERED',ordered)
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr


def test_generic_callee_uses_the_same_registered_scalar_record_abi(tmp_path):
    from recovery.code.wasm.test_wasm_state_methods import leb
    args=fixture(tmp_path);p=Path(args.manifest);q=json.loads(p.read_text());q['methods']=[0];q['codeRegistrationAddress']=96
    raw=bytearray((tmp_path/'metadata').read_bytes());at,size=struct.unpack_from('<II',raw,8+2*8);strings=raw[at:at+size];echo=len(strings);strings+=b'Echo\0';tname=len(strings);strings+=b'T\0';struct.pack_into('<II',raw,8+2*8,len(raw),len(strings));raw.extend(strings)
    for table,data in [(12,struct.pack('<iIhhHH',0,tname,0,0,0,0)),(14,struct.pack('<iiii',1,1,1,0))]:struct.pack_into('<II',raw,8+table*8,len(raw),len(data));raw.extend(data)
    at=struct.unpack_from('<I',raw,8+5*8)[0]+32;struct.pack_into('<I',raw,at,echo);struct.pack_into('<i',raw,at+16,0);struct.pack_into('<H',raw,at+24,0x16)
    (tmp_path/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(tmp_path/'dump').read_text().replace('// RVA: 0x1','// RVA: -1').replace('op_Multiply(','Echo<T>(');(tmp_path/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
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
        if tag==10:
            bodies=[bytes.fromhex('002000200141')+leb(800)+bytes.fromhex('28020010010b'),bytes.fromhex('00200020017e0b')];data=b'\2'+b''.join(uleb(len(v))+v for v in bodies)
        if tag==11:
            memory=bytearray(data[-512:])+bytearray(512)
            def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*[v&0xffffffff for v in values])
            put(56,6);put(148,296);put(296,0,(8<<16)|6);put(40,1,320);put(320,336);put(336,1,344);put(344,296)
            put(64,1,600);put(600,1,-1,0);put(48,1,632);put(632,0,0,-1,-1);put(104,1,700);put(700,1);put(800,0xc0000001)
            data=b'\1\0\x41\0\x0b'+uleb(len(memory))+memory
        rebuilt.extend(section(tag,data))
    (tmp_path/'module').write_bytes(rebuilt);q['segments'][0]['sha256']=hashlib.sha256(rebuilt).hexdigest();p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest()
    r=json.loads(Path(prepare(args)['report']).read_text());assert not r['blockedMethods'],r['blockedMethods']
    m=r['methods'][0];assert 'Example.Number.@Echo<int>(new Example.Number'in m['source']
    assert m['dependenciesNotClaimedRestored']==[1]
