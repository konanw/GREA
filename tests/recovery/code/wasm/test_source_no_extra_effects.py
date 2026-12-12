"""Metadata disposal never erases source data effects or unproved base behavior."""
import hashlib
import pytest
from grea.recovery.code.wasm.wasm_source_noops import recognize

SIG=dict(params=[127,127],results=[])
EMPTY=bytes.fromhex('000f0b')
METADATA=bytes.fromhex('0041102d000045044041201007411041013a00000b41202802001a0b')
INITIALIZER=dict(kind='direct',index=7,typeIndex=0)


def candidate(body=EMPTY,method=9):
    return dict(metadataMethodIndex=method,owner='Example.Base',signature=SIG,body=body,source=dict(segmentSha256='module',functionIndex=8,sha256=hashlib.sha256(body).hexdigest()))


def proof(body=METADATA,*,constructor=False,bases=(),usage=None,signature=SIG,resolve_call=None):
    return recognize(body,signature,initializer=INITIALIZER,resolve_usage=usage or(lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=3,name='Example.Base'))),constructor=constructor,base_candidates=bases,resolve_call=resolve_call)


def test_metadata_handle_disposal_has_exact_guard_and_no_data_effect():
    p=proof();assert p['source']==''and p['kind']=='source-noop'
    assert p['stateIR']['operations'][0]['kind']=='metadata-only-void'
    assert len(p['stateIR']['metadataInitializers'])==1
    assert p['stateIR']['operations'][0]['discardedHandles'][0]['address']==32


@pytest.mark.parametrize('body',[
    METADATA[:-1]+bytes.fromhex('410010080b'),
    METADATA.replace(bytes.fromhex('41202802001a'),bytes.fromhex('412028020410080b')),
    METADATA.replace(bytes.fromhex('411041013a0000'),bytes.fromhex('411041023a0000')),
    bytes.fromhex('00410141006d1a0b'), # trapping integer divide must not disappear
    bytes.fromhex('00200041013602080b'),
    bytes.fromhex('00412028020010080b'), # class initialization remains an effect
])
def test_extra_memory_arithmetic_guard_or_call_effect_is_rejected(body):
    with pytest.raises(ValueError):proof(body)


def test_unknown_metadata_and_nonvoid_results_are_rejected():
    with pytest.raises(ValueError):proof(usage=lambda _:dict(kind='field-info'))
    with pytest.raises(ValueError):proof(signature=dict(params=[127],results=[127]))


def test_reviewed_class_initialization_runs_before_exact_base_call():
    from grea.recovery.code.wasm.owner_candidates import render_owner
    original=dict(candidate(),typeIndex=3)
    helper=dict(allowedTypes=[3],sourceHelper=dict(sha256='a'*64))
    options=dict(initializer=None,resolve_usage=lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=3)),
                 constructor=True,base_candidates=[original],class_initializers={('direct',7,0):helper},
                 resolve_call=lambda k:original if k==('direct',8,0) else None)
    body=bytes.fromhex('00412028020010072000410010080b')
    result=recognize(body,SIG,**options)
    assert result['kind']=='guarded-base-constructor' and result['baseConstructor']['classInitialization']['source']==helper['sourceHelper']
    member=dict(metadataMethodIndex=2,signature='public void .ctor() { }')
    code,_=render_owner('public class Child : Example.Base','','',[member],{2:result['constructorBody']},
                        constructor_initializers={2:result['baseConstructor']['initializer']},constructor_guards={2:result['source']})
    assert 'public Child() : this(GreaBaseGuard2.Run())' in code
    assert 'RunClassConstructor(typeof(global::Example.Base).TypeHandle)' in code
    assert 'private Child(GreaBaseGuard2 _) : base()' in code
    for change in (dict(base_candidates=[dict(original,typeIndex=4)]),dict(class_initializers={}),
                   dict(resolve_call=lambda k:None)):
        with pytest.raises(ValueError):recognize(body,SIG,**(options|change))


@pytest.mark.parametrize('dispatch,call', [
    (('direct', 7, 0), '1007'),
    (('indirect', 17, 2), '4111110200'),
])
def test_class_initializer_survives_an_inlined_empty_base_constructor(dispatch,call):
    body = bytes.fromhex('004120280200'+call+'0b')
    original = dict(candidate(), typeIndex=3)
    options = dict(initializer=None, resolve_usage=lambda _: dict(kind='type-info', type=dict(typeDefinitionIndex=3)),
                   constructor=True, class_initializers={dispatch: dict(allowedTypes=[3], sourceHelper={})})
    result = recognize(body, SIG, base_candidates=[original], **options)
    assert result['kind'] == 'guarded-base-constructor'
    assert result['baseConstructor']['proof'] == 'original-empty-base-body'
    with pytest.raises(ValueError):
        recognize(body, SIG, base_candidates=[dict(original, body=bytes.fromhex('00200041073602080b'))], **options)
    for changed in ('4112110200', '4111110300'):
        with pytest.raises(ValueError):
            recognize(bytes.fromhex('004120280200'+changed+'0b'), SIG, base_candidates=[original], **options)


def test_erased_base_requires_every_bound_implementation_to_be_empty():
    p=proof(constructor=True,bases=[candidate()]);assert p['baseConstructor']['initializer']==' : base()'
    assert p['dependenciesNotClaimedRestored']==[9]
    effect=candidate(bytes.fromhex('00200041073602080b'))
    for bases in ([],[effect],[candidate(),effect],[candidate(),candidate(method=10)]):
        with pytest.raises(ValueError):proof(constructor=True,bases=bases)


def test_original_nonempty_base_call_is_retained_with_dead_hidden_argument():
    c=candidate(bytes.fromhex('00200041073602080b'));resolve=lambda k:dict(source=c['source'],signature=c['signature'])if k==('direct',8,0)else None
    r=proof(bytes.fromhex('002000200010080b'),constructor=True,bases=[c],resolve_call=resolve)
    assert r['source']==''and r['baseConstructor']['initializer']==' : base()'
    assert r['baseConstructor']['proof']=='original-base-call-with-unused-methodinfo'
    active=candidate(bytes.fromhex('00200020013602080b'))
    with pytest.raises(ValueError):proof(bytes.fromhex('002000200010080b'),constructor=True,bases=[active],resolve_call=lambda _:dict(source=active['source'],signature=active['signature']))
    with pytest.raises(ValueError):proof(bytes.fromhex('002000200010090b'),constructor=True,bases=[c],resolve_call=resolve)


def raw_fixture(root,*,erased=False,nonempty_erased=False,private=False,live_hidden=False,padded=False):
    import json,struct
    from pathlib import Path
    from recovery.code.wasm.test_folded_base_constructor import fixture
    from recovery.test_wasm_code_sources import section, uleb
    from recovery.code.wasm.test_wasm_state_methods import leb
    args=fixture(root,different_body=True,private_base=private);p=Path(args.manifest);q=json.loads(p.read_text())
    raw=bytearray((root/'metadata').read_bytes());at=struct.unpack_from('<I',raw,8+5*8)[0]
    for i in range(2):struct.pack_into('<H',raw,at+i*32+30,0)
    (root/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(root/'dump').read_text().replace('.ctor(int value)','.ctor()').replace('.ctor(int input)','.ctor()');(root/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    caller=b'\0\x41'+leb(480)+bytes.fromhex('2802001a0b')if erased else bytes.fromhex('002000200010010b')
    parent=bytes.fromhex('000f0b')if erased and not nonempty_erased else bytes.fromhex('002000'+('2001'if live_hidden else'4109')+'3602080b')
    if padded:
        caller=bytes.fromhex('00010b')
        parent=bytes.fromhex('0001010f0b')
    def integer(data,pos):
        n=shift=0
        while True:
            v=data[pos];pos+=1;n|=(v&127)<<shift
            if not v&128:return n,pos
            shift+=7
    wasm=(root/'module').read_bytes();out=bytearray(wasm[:8]);pos=8
    while pos<len(wasm):
        tag=wasm[pos];size,start=integer(wasm,pos+1);data=wasm[start:start+size];pos=start+size
        if tag==1:data=bytes.fromhex('0160027f7f00')
        if tag==10:data=b'\2'+b''.join(uleb(len(x))+x for x in [caller,parent])
        if tag==11:
            memory=bytearray(data[-512:]);struct.pack_into('<I',memory,480,0x20000001);data=data[:-512]+memory
        out.extend(section(tag,data))
    (root/'module').write_bytes(out);q['segments'][0]['sha256']=hashlib.sha256(out).hexdigest();p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest();return args


@pytest.mark.parametrize('settings',[{},dict(erased=True),dict(padded=True)])
def test_raw_original_base_identity_survives_owner_emission(tmp_path,settings):
    import json
    from pathlib import Path
    from grea.recovery.code.wasm.owner_candidates import prepare
    r=json.loads(Path(prepare(raw_fixture(tmp_path,**settings))['report']).read_text());m=next(x for x in r['matchedMethods']if x['metadataMethodIndex']==0)
    assert m['source']==''and m['baseConstructor']['metadataMethodIndex']==1
    assert m['baseConstructor']['initializer']==' : base()'and m['dependenciesNotClaimedRestored']==[1]
    child=next(x for x in r['owners']if x['typeIndex']==0);code=(tmp_path/'out'/child['candidate']).read_text()
    assert 'public Child() : base() {  }'in code


@pytest.mark.parametrize('bad',[dict(erased=True,nonempty_erased=True),dict(private=True),dict(live_hidden=True)])
def test_raw_unproved_or_inaccessible_base_is_not_an_empty_body(tmp_path,bad):
    import json
    from pathlib import Path
    from grea.recovery.code.wasm.owner_candidates import prepare
    r=json.loads(Path(prepare(raw_fixture(tmp_path,**bad))['report']).read_text());assert not any(x['metadataMethodIndex']==0 for x in r['matchedMethods'])


def test_native_emitted_constructors_execute_base_and_preserve_exception(tmp_path):
    import json,subprocess
    from pathlib import Path
    from grea.recovery.code.wasm.owner_candidates import prepare
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    root=tmp_path/'source';root.mkdir();r=json.loads(Path(prepare(raw_fixture(root))['report']).read_text());sources=[root/'out'/o['candidate']for o in r['owners']]
    # The base's body stays a dependency. Its non-returning source body cannot
    # be replaced by an empty constructor merely because the caller adds nothing.
    base=candidate(bytes.fromhex('00000b'));p=proof(bytes.fromhex('002000200010080b'),constructor=True,bases=[base],resolve_call=lambda _:dict(signature=SIG,source=base['source']))
    code='''namespace UnityEngine {} namespace UnityEngine.UI {} namespace UnityEngine.Events {} namespace UnityEngine.EventSystems {}
    class Throws {public Throws(){throw new System.InvalidOperationException();}}
    class ChildThrows:Throws {public ChildThrows() INITIALIZER { BODY }}
    class Probe:Example.Child {public int Read(){return stored;}
    static int Main(){for(int i=0;i<20;i++)if(new Probe().Read()!=9)return 1;try{new ChildThrows();return 2;}catch(System.InvalidOperationException){}return 0;}}
    '''.replace('INITIALIZER',p['baseConstructor']['initializer']).replace('BODY',p['constructorBody'])
    source=tmp_path/'Probe.cs';source.write_text(code);sources.append(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp';rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{x}"'for x in sorted(refs[-1].glob('*.dll'))],*[f'"{x}"'for x in sources]]))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60);assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    run=subprocess.run([str(sdk/'dotnet'),str(assembly)],capture_output=True,text=True,timeout=30);assert run.returncode==0,run.stdout+run.stderr


def generic_base_fixture(root,*,wrong_argument=False,wrong_method=False):
    import json,struct
    from pathlib import Path
    from recovery.test_wasm_code_sources import section, uleb
    args=raw_fixture(root,erased=True);p=Path(args.manifest);q=json.loads(p.read_text());raw=bytearray((root/'metadata').read_bytes())
    at,size=struct.unpack_from('<II',raw,8+2*8);strings=bytes(raw[at:at+size]);t_index=len(strings);strings+=b'T\0';parent_name=len(strings);strings+=b'Parent`1\0';at=len(raw);raw.extend(strings);struct.pack_into('<II',raw,8+2*8,at,len(strings))
    ts=struct.unpack_from('<I',raw,8+19*8)[0];struct.pack_into('<i',raw,ts+16,6);struct.pack_into('<i',raw,ts+88+24,0);struct.pack_into('<I',raw,ts+88,parent_name)
    for table,data in [(12,struct.pack('<iIhhHH',0,t_index,0,0,0,0)),(14,struct.pack('<iiii',1,1,0,0))]:
        at=len(raw);raw.extend(data);struct.pack_into('<II',raw,8+table*8,at,len(data))
    (root/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(root/'dump').read_text().replace('Child : Parent','Child : Parent<Child>').replace('class Parent //','class Parent<T> //').replace('// RVA: 0x1','// RVA: -1');(root/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    def integer(data,pos):
        n=shift=0
        while True:
            v=data[pos];pos+=1;n|=(v&127)<<shift
            if not v&128:return n,pos
            shift+=7
    wasm=(root/'module').read_bytes();out=bytearray(wasm[:8]);pos=8
    while pos<len(wasm):
        tag=wasm[pos];size,start=integer(wasm,pos+1);data=wasm[start:start+size];pos=start+size
        if tag==11:
            memory=bytearray(data[-512:])+bytearray(512)
            def put(at,*v):struct.pack_into('<'+'I'*len(v),memory,at,*[x&0xffffffff for x in v])
            put(56,7,128);put(128+6*4,304);put(304,440,21<<16|6);put(440,264,460,0,0);put(460,1,468);put(468,256)
            put(40,1,580);put(580,544 if wrong_argument else 460);put(544,1,552);put(552,288);put(64,1,600);put(600,0 if wrong_method else 1,0,-1);put(48,1,624);put(624,0,0,-1,-1);put(104,1,700);put(700,1)
            data=b'\1\0\x41\0\x0b'+uleb(len(memory))+memory
        out.extend(section(tag,data))
    (root/'module').write_bytes(out);q['segments'][0]['sha256']=hashlib.sha256(out).hexdigest();q['codeRegistrationAddress']=96;p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest();return args


def test_raw_closed_generic_base_uses_exact_registered_constructor(tmp_path):
    import json
    from pathlib import Path
    from grea.recovery.code.wasm.owner_candidates import prepare
    r=json.loads(Path(prepare(generic_base_fixture(tmp_path))['report']).read_text());m=next(x for x in r['matchedMethods']if x['metadataMethodIndex']==0)
    assert m['baseConstructor']['metadataMethodIndex']==1 and m['baseConstructor']['classArguments'][0]['typeDefinitionIndex']==0
    assert m['baseConstructor']['proof']=='original-empty-base-body'


@pytest.mark.parametrize('bad',[dict(wrong_argument=True),dict(wrong_method=True)])
def test_raw_generic_spec_disagreement_keeps_constructor_incomplete(tmp_path,bad):
    import json
    from pathlib import Path
    from grea.recovery.code.wasm.owner_candidates import prepare
    r=json.loads(Path(prepare(generic_base_fixture(tmp_path,**bad))['report']).read_text());assert not any(x['metadataMethodIndex']==0 for x in r['matchedMethods'])
