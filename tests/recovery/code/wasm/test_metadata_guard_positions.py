"""Inlined metadata guards disappear without moving original business effects."""
import json
from pathlib import Path
import hashlib
import subprocess
import pytest
from grea.recovery.code.wasm.wasm_metadata_guards import MAX_INITIALIZERS, rewrite
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_wasm_state_methods import field, leb

VOID=dict(identity='void',storage='void',type='void')
INT=dict(identity='int',storage='int',type='int')
INIT=dict(kind='direct',index=9,typeIndex=0)
def guard(flag=100,usage=200,indirect=False):
    return (b'\x41'+leb(flag)+bytes.fromhex('2d0000450440')+b'\x41'+leb(usage)
            +(bytes.fromhex('4109110000')if indirect else bytes.fromhex('1009'))
            +b'\x41'+leb(flag)+bytes.fromhex('41013a00000b'))
def recover(body,**kw):
    return lower(body,{8:field('int','int','Count','int')},[],VOID,object_abi=True,
                 initializer=kw.pop('initializer',INIT),resolve_usage=kw.pop('resolve_usage',lambda a:dict(kind='method-definition',metadataMethodIndex=a)),**kw)


@pytest.mark.parametrize('indirect',[False,True])
def test_guard_after_store_and_between_calls_preserves_source_order(indirect):
    call=dict(metadataMethodIndex=7,name='Mark',owner='Example.Host',static=True,parameters=[INT],result=VOID,evidence={})
    before=bytes.fromhex('20004101360208')
    mark=lambda n:bytes([0x41,n,0x41,0,0x10,7])
    r=recover(b'\0'+before+mark(1)+guard(indirect=indirect)+mark(2)+b'\x0b',
              calls={('direct',7,0):call},initializer=dict(INIT,kind='indirect')if indirect else INIT)
    assert r['source'].index('this.@Count =')<r['source'].index('Mark(unchecked((int)(1)))')<r['source'].index('Mark(unchecked((int)(2)))')
    assert r['stateIR']['metadataInitializers'][0]['guard']['flag']==100
    assert r['dependenciesNotClaimedRestored']==[7]


def test_multiple_guards_after_real_effects_and_inside_a_conditional():
    r=recover(b'\0'+bytes.fromhex('20004101360208')+guard()+bytes.fromhex('20002802080440')+guard(101,201)+bytes.fromhex('200041023602080b0b'))
    assert 'if ('in r['source']and 'this.@Count = unchecked((int)(2));'in r['source']
    facts=r['stateIR']['metadataInitializers'];assert [x['address']for x in facts]==[200,201]
    assert len(facts[1]['guard']['path'])>len(facts[0]['guard']['path'])


@pytest.mark.parametrize('mutation',[
    lambda b:b.replace(bytes.fromhex('1009'),bytes.fromhex('1008')),
    lambda b:b.replace(bytes.fromhex('41013a0000'),bytes.fromhex('41023a0000')),
    lambda b:b.replace(bytes.fromhex('2d0000'),bytes.fromhex('2d0001')),
    lambda b:b[:-1]+bytes.fromhex('41001a0b'),
    lambda b:b[:-1]+bytes.fromhex('054041001a0b'),
])
def test_changed_helper_flag_access_or_extra_effects_remain_gaps(mutation):
    with pytest.raises(ValueError):recover(b'\0'+bytes.fromhex('20004101360208')+mutation(guard())+b'\x0b')


def test_unbound_usage_is_not_accepted_and_guard_only_is_not_nonempty():
    def unknown(a):raise ValueError('unbound usage')
    with pytest.raises(ValueError,match='unbound usage'):recover(b'\0'+bytes.fromhex('20004101360208')+guard()+b'\x0b',resolve_usage=unknown)
    with pytest.raises(ValueError,match='no-op'):recover(b'\0'+guard()+b'\x0b')


def test_guard_rewrite_preserves_sibling_nodes_and_branch_depth():
    from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
    g=tree(instructions(b'\0'+guard()+b'\x0b',state_constants=True,typed_locals=True,object_abi=True)[0])
    # tree consumes the function end. The branch outside the removed if keeps its depth.
    branch=(0x0c,1);store=(0x36,2,8);rows=[(0x02,[store]+g+[branch],[])];facts=[]
    result=rewrite(rows,INIT,lambda a:dict(kind='type-info'),facts)
    assert result[0][1][0] is store and result[0][1][-1] is branch
    assert len(facts)==1


@pytest.mark.parametrize('address,slot,handler,removes',[
    (200,9,[(0x0C,2)],True),
    (201,9,[(0x0C,2)],False),
    (200,8,[(0x0C,2)],False),
    (200,9,[(0x41,0),(0x1A,),(0x0C,2)],False),
    # The clause keeps the caught exception for its body; the guard still only leaves.
    (200,9,[(0x10C,0),(0x21,5),(0x0C,2)],True),
    (201,9,[(0x10C,0),(0x21,5),(0x0C,2)],False),
    (200,9,[(0x10C,0),(0x21,5),(0x41,0),(0x1A,),(0x0C,2)],False),
    (200,9,[(0x10C,0),(0x0C,2)],False),
])
def test_protected_initializer_requires_an_already_available_metadata_slot(address,slot,handler,removes):
    from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION, flatten
    from grea.recovery.code.wasm.wasm_metadata_guards import redundant_protected_guards

    flag = (0x41,100)
    guard = [flag,(0x2D,0,0),(0x45,),(0x04,[
        (EXCEPTION_REGION,0),(0x04,[(0x41,address),(0x41,slot),(0x11,0,0)],handler),
        flag,(0x41,1),(0x3A,0,0),
    ],[])]
    effect = [(0x20,0),(0x41,11),(0x36,2,8)]
    code = flatten([(0x02,guard+effect,[])])+[(0x0B,)]
    facts = [dict(address=200,usage=dict(kind='type-info'))]
    alias = lambda call: dict(functionIndex=9) if call['index']==9 else None
    recovered = redundant_protected_guards(code,INIT,facts,alias,[{}])
    if removes:
        assert recovered == flatten([(0x02,effect,[])])+[(0x0B,)]
        assert facts[0]['redundantProtectedGuards'][0]['sourceHelper']==dict(functionIndex=9)
    else:
        assert recovered is code
        assert 'redundantProtectedGuards' not in facts[0]


def test_initializer_table_alias_requires_the_reviewed_local_body_and_call_site_abi():
    from grea.recovery.code.wasm.wasm_metadata_guards import equivalent_initializer
    actual = dict(kind='indirect', index=9, typeIndex=0)
    signature = dict(params=[127], results=[])
    modules = {'a': {9: dict(typeSignature=signature, sha256='checked')}}
    tables = {'a': {9: 9}}
    types = {'a': {0: signature}}
    alias = lambda b: equivalent_initializer('a', INIT, b, modules, tables, types)
    proof = alias(actual)
    assert proof == dict(segmentSha256='a', functionIndex=9, sha256='checked')
    assert equivalent_initializer('a', actual, INIT, modules, tables, types) == proof
    store=bytes.fromhex('20004101360208')
    for body in (guard(indirect=True)+store,store+guard(indirect=True)):
        result = recover(b'\0'+body+b'\x0b',initializer_alias=alias)
        entry, = result['stateIR']['metadataInitializers']
        assert entry['guard']['dispatch']==actual and entry['guard']['sourceHelper']==proof
        assert 'this.@Count' in result['source']
    assert alias(dict(actual,typeIndex=1)) is None
    assert alias(dict(actual,index=8)) is None
    tables['a'][9]=8
    assert alias(actual) is None
    tables['a'][9]=9
    tables['b']={9:9}
    assert alias(actual) is None
    with pytest.raises(ValueError):
        recover(b'\0'+store+guard(indirect=True)+b'\x0b',initializer_alias=alias)


def test_guard_budget_applies_across_original_and_inlined_guards():
    store = bytes.fromhex('20004101360208')
    original = guard() * 180
    inlined = guard() * 96
    result = recover(b'\0' + original + store + inlined + b'\x0b')
    assert len(result['stateIR']['metadataInitializers']) == 276
    with pytest.raises(ValueError,match='budget'):
        recover(b'\0' + guard() + store + guard() * MAX_INITIALIZERS + b'\x0b')


def test_missing_source_declaration_has_an_actionable_diagnostic(tmp_path):
    from recovery.code.wasm.test_source_call_adapters import fixture
    from grea.recovery.code.wasm.method_fragments import prepare
    args=fixture(tmp_path,nongeneric=True);p=Path(args.manifest);q=json.loads(p.read_text());dump=Path(q['dump']['path'])
    dump.write_text(dump.read_text().replace('// RVA: 0x0','// RVA: -1'), newline="\n")
    q['dump']['sha256']=hashlib.sha256(dump.read_bytes()).hexdigest();p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest()
    r=json.loads(Path(prepare(args)['report']).read_text())
    assert not r['methods']and 'Source method declaration has no bound function slot'in r['blockedMethods'][0]['reason']


def test_native_generated_guard_preserves_store_and_exception_order(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    call=dict(metadataMethodIndex=7,name='Mark',owner='Example.Host',static=True,parameters=[INT],result=VOID,evidence={})
    body=recover(bytes.fromhex('0020004101360208410141001007')+guard()+bytes.fromhex('200041023602084102410010070b'),calls={('direct',7,0):call})['source']
    code='''namespace Example { public class Host { public int Count; public static int Order; public static bool Fail;
    public static void Mark(int n) { Order=Order*10+n; if(Fail) throw new System.InvalidOperationException(); }
    public void Run() { BODY }
    public static int Main() { var h=new Host();h.Run();if(h.Count!=2||Order!=12)return 1;
    Order=0;Fail=true;h.Count=0;try {h.Run();return 2;}catch(System.InvalidOperationException){}
    return h.Count==1&&Order==1?0:3; } }}'''.replace('BODY',body)
    p=tmp_path/'Program.cs';p.write_text(code);dll=tmp_path/'Program.dll'
    cp=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'/nologo','/target:exe','/out:'+str(dll),*['/r:'+str(x)for x in refs[-1].glob('*.dll')],str(p)],capture_output=True,text=True,timeout=60);assert cp.returncode==0,cp.stdout+cp.stderr
    (tmp_path/'Program.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    rp=subprocess.run([str(sdk/'dotnet'),str(dll)],capture_output=True,text=True,timeout=30);assert rp.returncode==0,rp.stdout+rp.stderr
