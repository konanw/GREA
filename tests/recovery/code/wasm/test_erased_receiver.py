"""Recover an optimized dead receiver only with a bound body and current owner."""
import hashlib
import json
from pathlib import Path
import subprocess
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_state_fragments import fixture
from recovery.test_wasm_code_sources import section, uleb


@pytest.mark.parametrize('live',[False,True])
@pytest.mark.parametrize('operand',['2001','4100'])
def test_source_body_must_prove_original_receiver_has_no_reads(tmp_path,live,operand):
    caller='00'+operand+'410010020b'
    spec,args=fixture(tmp_path,setter_body=caller)
    for name,key in [('metadata','metadata'),('dump','dump')]:
        p=tmp_path/name;data=p.read_bytes().replace(b'set_Value',b'WriteData').replace(b'.ctor',b'Reset');p.write_bytes(data);spec[key]['sha256']=hashlib.sha256(data).hexdigest()
    from grea.recovery.code.wasm.wasm_code_sources import _u32
    p=tmp_path/'module';raw=p.read_bytes();cursor=8;result=bytearray(raw[:8])
    while cursor<len(raw):
        kind=raw[cursor];size,at=_u32(raw,cursor+1,len(raw));end=at+size;payload=raw[at:end]
        if kind==10:
            bodies=[bytes.fromhex(v)for v in ['0020002802080b',caller,'0020002802081a0b'if live else'004107210020001a0b']]
            payload=b'\3'+b''.join(uleb(len(b))+b for b in bodies)
        result.extend(section(kind,payload));cursor=end
    p.write_bytes(result);spec['segments'][0]['sha256']=hashlib.sha256(result).hexdigest()
    report=json.loads(Path(prepare(args())['report']).read_text())
    method=next((x for x in report['methods']if x['metadataMethodIndex']==1),None)
    if live:
        assert method is None
        assert 'call receiver identity differs'in json.dumps(report['blockedMethods'])
    else:
        assert method['source']=='this.@Reset();' and method['dependenciesNotClaimedRestored']==[2]
        proof=next(x for x in method['stateIR']['operations']if x['kind']=='unused-instance-argument')
        assert proof['source']['token']=='0x06000003' and proof['source']['functionIndex']==2


def erased_call(*,unused=True,static=False,owner=12,virtual=False,invoker=False):
    integer=dict(identity='int',storage='int',type='int')
    other=dict(identity='18:30',storage='reference',type='Other',typeDefinitionIndex=30)
    evidence=dict(segmentSha256='a'*64,functionIndex=8,sha256='b'*64)
    target=dict(metadataMethodIndex=8,name='Apply',owner='Probe',static=False,parameters=[integer],result=integer,evidence=evidence,receiverIdentity='owner',receiverTypeIndex=12,receiverUnused=unused,virtual=virtual,invoker=invoker)
    factory=dict(metadataMethodIndex=6,name='Make',owner='Probe',static=True,parameters=[],result=other,evidence={})
    argument=dict(metadataMethodIndex=7,name='Next',owner='Probe',static=True,parameters=[],result=integer,evidence={})
    return lower(bytes.fromhex('004100100641001007410010080b'),{},[],integer,object_abi=True,static=static,owner_index=owner,owner_type='Probe',calls={('direct',6,0):factory,('direct',7,0):argument,('direct',8,0):target},receiver_compatible=lambda a,b:a==b)


@pytest.mark.parametrize('options',[dict(unused=False),dict(static=True),dict(owner=13),dict(virtual=True),dict(invoker='virtual')])
def test_no_substitution_without_same_owner_and_nonvirtual_dead_receiver(options):
    with pytest.raises(ValueError,match='call receiver identity differs'):erased_call(**options)


def test_native_dead_receiver_keeps_operand_effects_and_call_order(tmp_path):
    result=erased_call()
    assert any(o['kind']=='unused-instance-argument'for o in result['stateIR']['operations'])
    source='''public class Other {} public class Probe {
  public static int Order, Input; public static bool Fail;
  public static Other Make() { Order=Order*10+1; if(Fail) throw new System.InvalidOperationException(); return null; }
  public static int Next() { Order=Order*10+2; return Input; }
  public int Apply(int n) { Order=Order*10+3; return unchecked(n+7); }
  public int Run() { BODY }
  public static int Main() {
    var p=new Probe();
    foreach(int n in new [] { int.MinValue, -9, 0, 12, int.MaxValue }) {
      Order=0; Input=n; if(p.Run()!=unchecked(n+7) || Order!=123) return 1;
    }
    Order=0; Fail=true;
    try { p.Run(); return 2; } catch(System.InvalidOperationException) {}
    return Order==1 ? 0 : 3;
  }
}'''.replace('BODY',result['source'])
    run_managed(tmp_path,source)


def run_managed(tmp_path,source,*,library_source=None):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    references=[f'-r:"{p}"' for p in sorted(refs[-1].glob('*.dll'))]
    if library_source is not None:
        library=tmp_path/'FixtureLibrary.dll'
        lib_source=tmp_path/'FixtureLibrary.cs'
        lib_source.write_text(library_source)
        lib_rsp=tmp_path/'library.rsp'
        lib_rsp.write_text('\n'.join(['-nologo','-target:library',f'-out:"{library}"',*references,f'"{lib_source}"']))
        compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(lib_rsp)],capture_output=True,text=True,timeout=60)
        assert compiled.returncode==0,compiled.stdout+compiled.stderr
        references.append(f'-r:"{library}"')
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*references,f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr


def test_core_object_gettype_never_selects_a_hidden_interface_member(tmp_path):
    interface = dict(name='value', identity='18:30', storage='reference', type='IProbe', typeDefinitionIndex=30)
    result = dict(identity='18:40', storage='reference', type='System.Type', typeDefinitionIndex=40)
    target = dict(metadataMethodIndex=8, name='GetType', owner='System.Object', static=False,
                  parameters=[], result=result, evidence={}, receiverIdentity='object', receiverTypeIndex=50)
    body = bytes.fromhex('002000410010080b')

    def recover(call):
        return lower(body, {}, [interface], result, object_abi=True, static=True,
                     calls={('direct', 8, 0): call}, receiver_compatible=lambda a, b: a == b)

    with pytest.raises(ValueError, match='receiver identity differs'):
        recover(target)
    emitted = recover(dict(target, coreObjectReceiver=True))['source']
    run_managed(tmp_path, """
interface IProbe { System.Type GetType(); }
class Probe : IProbe {
    System.Type IProbe.GetType() { return typeof(string); }
    static System.Type Read(IProbe value) { """ + emitted + """ }
    static int Main() {
        if (Read(new Probe()) != typeof(Probe)) return 1;
        try { Read(null); } catch (System.NullReferenceException) { return 0; }
        return 2;
    }
}""")


def test_private_frame_base_can_replace_only_a_proven_dead_receiver():
    target=dict(metadataMethodIndex=8,name='Apply',owner='Probe',static=False,parameters=[],result=dict(identity='void',storage='void',type='void'),
                evidence={},receiverIdentity='owner',receiverTypeIndex=12,receiverUnused=True)
    def run(receiver, **overrides):
        body=bytes.fromhex('01017f230041106b22022400'+receiver+'41001008200241106a24000b')
        return lower(body,{},[],target['result'],object_abi=True,owner_index=12,owner_type='Probe',
                     calls={('direct',8,0):dict(target,**overrides)},receiver_compatible=lambda a,b:a==b)
    assert 'this.@Apply();' in run('2002')['source']
    for receiver,options in [('2002',{'receiverUnused':False}),('2002',{'receiverTypeIndex':13}),
                              ('2002',{'virtual':True}),('200241046a',{})]:
        with pytest.raises(ValueError):
            run(receiver,**options)


def test_ref_parameter_address_can_occupy_a_proved_dead_receiver_slot():
    result=dict(identity='void',storage='void',type='void')
    value=dict(name='arg',identity='reference:Other',storage='reference',type='Other',byRef='ref')
    callee=dict(metadataMethodIndex=8,name='Apply',owner='Probe',static=False,parameters=[],result=result,
                evidence={},receiverIdentity='owner',receiverTypeIndex=12,receiverUnused=True)
    def run(body, target):
        return lower(bytes.fromhex(body),{},[value],result,object_abi=True,owner_index=12,owner_type='Probe',
                     calls={('direct',8,0):target},receiver_compatible=lambda a,b:a==b)
    assert run('002001410010080b',callee)['source']=='this.@Apply();'
    with pytest.raises(ValueError,match='receiver identity differs'):
        run('002001410010080b',dict(callee,receiverUnused=False))
    with pytest.raises(ValueError):
        run('00200141046a410010080b',callee)


def test_cross_owner_direct_entry_preserves_static_state_without_an_instance(tmp_path):
    from grea.recovery.code.wasm.wasm_receiver_bodies import collect, insert, projection
    integer=dict(identity='int',storage='int',type='int')
    target=dict(metadataMethodIndex=17,name='Accumulate',owner='Sample.Counter',static=False,
                parameters=[integer],result=integer,receiverTypeIndex=8,receiverIdentity='reference:8',
                receiverUnused=True,directReceiverBody=True,evidence=dict(slot=4,sha256='1'*64))
    lifted=dict(source='return Sample.Counter.@total += @x;',dependenciesNotClaimedRestored=[],requiredRuntimeSupport=[])
    def project(c):
        return projection(c,'GreaDirectCall17',[dict(integer,name='x')],integer,lifted,'Case.dll')
    def run(c,provider):
        return lower(bytes.fromhex('0020002000200010110b'),{},[dict(integer,name='n')],integer,
            static=True,object_abi=True,owner_index=9,owner_type='Sample.Caller',calls={('direct',17,0):c},
            receiver_compatible=lambda a,b:a==b,receiver_body=provider)
    # The first and last copies of n occupy the unused receiver and MethodInfo slots.
    target['methodInfoUnused']=True
    restored=run(target,project)
    assert restored['dependenciesNotClaimedRestored']==[17]
    proof=collect([restored,dict(attempts=[dict(partialBody=restored)])])
    source='''namespace Sample { internal class Counter {
        private static int total=2;
        private Counter(){throw new System.InvalidOperationException();}
    } internal class Caller { static int Run(int n){ BODY }
        public static int Main(){return Run(5)==7 && Run(-3)==4 ? 0 : 1;}
    } }'''.replace('BODY',restored['source'])
    compiled=insert(source,'Sample.Counter',proof[8])
    assert insert(compiled,'Sample.Counter',proof[8])==compiled
    assert 'Sample.Counter.GreaDirectCall17.@Invoke(@n)' in compiled
    run_managed(tmp_path,compiled)
    for override in (dict(receiverUnused=False),dict(directReceiverBody=False),dict(invoker='virtual'),dict(virtual=True)):
        with pytest.raises(ValueError):run(dict(target,**override),project)
    with pytest.raises(ValueError):run(target,lambda c:None)
    assert projection(target,'GreaDirectCall17',[],integer,dict(lifted,source='return this.value;'),'Case.dll') is None


def test_receiver_independent_getter_invokes_the_lifted_entry(tmp_path):
    from grea.recovery.code.wasm.wasm_receiver_bodies import collect,insert,projection
    integer=dict(identity='int',storage='int',type='int')
    target=dict(metadataMethodIndex=17,name='get_Number',owner='Counter',static=False,propertyKind='get',
                propertyName='Number',parameters=[],result=integer,receiverTypeIndex=8,receiverIdentity='18:8',
                receiverUnused=True,directReceiverBody=True,evidence=dict(slot=4,sha256='1'*64))
    lifted=dict(source='return ++Counter.Reads;',dependenciesNotClaimedRestored=[],requiredRuntimeSupport=[])
    def run(t):
        return lower(bytes.fromhex('002000410010110b'),{},[dict(integer,name='n')],integer,static=True,
            object_abi=True,owner_index=9,calls={('direct',17,0):t},receiver_compatible=lambda a,b:a==b,
            receiver_body=lambda c:projection(c,'GreaDirectCall17',[],integer,lifted,'Case.dll'))
    r=run(target)
    original='class Counter { private static int Reads; public int Number => ++Reads; }'
    counter=insert(original,'Counter',collect([r])[8])
    run_managed(tmp_path,counter+' class Caller { static int Read(int n) { '+r['source']+
                ' } static int Main() { return Read(10)==1 && Read(-4)==2 ? 0 : 1; } }')
    with pytest.raises(ValueError,match='receiver identity differs'):
        run(dict(target,receiverUnused=False))


def test_private_getter_uses_the_original_proved_receiver_exactly_once(tmp_path):
    integer = dict(identity='int', storage='int', type='int')
    receiver = dict(identity='18:8', storage='reference', type='Counter', typeDefinitionIndex=8)
    factory = dict(metadataMethodIndex=6, name='Make', owner='Counter', static=True, parameters=[],
                   result=receiver, evidence={})
    getter = dict(metadataMethodIndex=17, name='get_Number', owner='Counter', static=False,
                  propertyKind='get', propertyName='Number', parameters=[], result=integer,
                  receiverTypeIndex=8, receiverIdentity='18:8', receiverUnused=True,
                  erasedGetterReceiver=True, evidence={})
    calls = {('direct', 6, 0): factory, ('direct', 17, 0): getter}

    def run(between='', proved=True):
        source = bytes.fromhex('00 4100 1006 1a '+between+' 4100 1011 0b')
        return lower(source, {}, [], integer, static=True, object_abi=True, calls=calls,
                     receiver_compatible=lambda a,b:a==b,
                     nonnull_receiver=lambda key, ti: dict(method=6)
                     if proved and (key, ti) == (('direct', 6, 0), 8) else None)

    lifted = run()
    assert lifted['dependenciesNotClaimedRestored'] == [6, 17]
    assert sum(op['kind']=='rebound-private-getter' for op in lifted['stateIR']['operations']) == 1
    run_managed(tmp_path, '''class Counter {
        static Counter cache;
        static int factories, reads;
        public static Counter Make() { ++factories; return cache ?? (cache = new Counter()); }
        public int Number => Hidden();
        private static int Hidden() { return 10*factories + ++reads; }
        static int Read() { BODY }
        static int Main() { return Read()==11 && Read()==22 ? 0 : 1; }
    }'''.replace('BODY', lifted['source']))
    with pytest.raises(ValueError, match='non-null source proof'):
        run(proved=False)
    with pytest.raises(ValueError, match='lacks a proved erased receiver'):
        run(between='4100 1a')


def test_projected_private_enum_parameter_is_callable_from_nested_owner(tmp_path):
    from grea.recovery.code.wasm.wasm_receiver_bodies import insert, projection
    target=dict(metadataMethodIndex=3,receiverTypeIndex=1,owner='Outer',receiverBodyVisibility='private',evidence={})
    lifted=dict(source='return (int)@level;',dependenciesNotClaimedRestored=[],requiredRuntimeSupport=[])
    row=projection(target,'GreaDirectCall3',[dict(type='Outer.Level',name='level')],dict(type='int'),lifted,'Case.dll')
    source='''class Outer { private enum Level { Medium=7 }
        class Nested { internal static int Read() {return Outer.GreaDirectCall3.Invoke(Level.Medium);} }
        public static int Main(){return Nested.Read()==7 ? 0 : 1;}
    }'''
    result=insert(source,'Outer',{3:row})
    assert 'private static class GreaDirectCall3' in result and insert(result,'Outer',{3:row})==result
    run_managed(tmp_path,result)
def test_constant_slot_keeps_a_foreign_call_with_an_unused_frame_receiver(tmp_path):
    from grea.recovery.code.wasm.wasm_receiver_bodies import collect, insert, projection
    void = dict(identity='void', storage='void', type='void')
    callee = dict(metadataMethodIndex=17, owner='Counter', name='Tick', parameters=[], result=void,
                  static=False, evidence=dict(slot=8), receiverIdentity='ref:8', receiverTypeIndex=8,
                  receiverUnused=True, directReceiverBody=True)
    body = bytes.fromhex('01017f230041106b22012400200141004108110000200141106a24000b')
    lifted = dict(source='++calls;', dependenciesNotClaimedRestored=[], requiredRuntimeSupport=[])

    def run(target):
        return lower(body, {}, [], void, static=True, object_abi=True, owner_index=7, owner_type='Caller',
                     calls={('indirect', 8, 0): target}, call_signatures={0: dict(params=[127, 127], results=[])},
                     value_descriptor=lambda _: None, receiver_compatible=lambda a,b: a == b,
                     receiver_body=lambda bound: projection(bound, 'GreaDirectCall17', [], void, lifted, 'Case.dll'))

    result = run(callee)
    counter = insert('class Counter { public static int calls; }', 'Counter', collect([result])[8])
    run_managed(tmp_path, counter + ' class Caller { static void Tick() { ' + result['source'] +
                ' } static int Main() { Tick(); return Counter.calls == 1 ? 0 : 1; } }')
    with pytest.raises(ValueError):
        run(dict(callee, receiverUnused=False))


# A compiler-generated state machine calls an instance method of its enclosing type whose receiver is dead.

def captured(field=None, **options):
    integer=dict(identity='int',storage='int',type='int')
    other=dict(identity='18:30',storage='reference',type='Other',typeDefinitionIndex=30)
    evidence=dict(segmentSha256='a'*64,functionIndex=8,sha256='b'*64)
    target=dict(metadataMethodIndex=8,name='Apply',owner='Probe',static=False,parameters=[integer],result=integer,evidence=evidence,
                receiverIdentity='18:12',receiverTypeIndex=12,receiverUnused=options.pop('unused',True),virtual=options.pop('virtual',False))
    factory=dict(metadataMethodIndex=6,name='Make',owner='Probe',static=True,parameters=[],result=other,evidence={})
    argument=dict(metadataMethodIndex=7,name='Next',owner='Probe',static=True,parameters=[],result=integer,evidence={})
    outer=dict(storage='reference',identity='18:12',type='Probe',typeDefinitionIndex=12,target='recoveredField99',
               sourceName='<>4__this',declaringTypeIndex=13,metadataFieldIndex=99)
    fields={8:outer if field is None else field}
    fields.update(options.pop('extra',{}))
    return lower(bytes.fromhex('004100100641001007410010080b'),fields,[],integer,object_abi=True,owner_index=options.pop('owner',13),
                 owner_type='Probe.<Run>d__1',calls={('direct',6,0):factory,('direct',7,0):argument,('direct',8,0):target},
                 receiver_compatible=lambda a,b:a==b,**options)


def test_a_state_machine_calls_its_enclosing_instance_through_the_captured_this():
    result=captured()
    assert 'this.@recoveredField99.@Apply(' in result['source'] and 'Probe.@Make()' in result['source']
    proof=next(o for o in result['stateIR']['operations'] if o['kind']=='captured-instance-receiver')
    assert proof['metadataFieldIndex']==99 and proof['receiverTypeIndex']==12 and proof['metadataMethodIndex']==8
    assert result['fields']==[8]                 # the captured field is declared as read


@pytest.mark.parametrize('change',['live','virtual','name','type','declaring','value','twice','static'])
def test_the_captured_this_is_used_only_when_it_is_the_one_field_that_can_mean_the_receiver(change):
    outer=dict(storage='reference',identity='18:12',type='Probe',typeDefinitionIndex=12,target='recoveredField99',
               sourceName='<>4__this',declaringTypeIndex=13,metadataFieldIndex=99)
    options={}
    if change=='live':options['unused']=False
    if change=='virtual':options['virtual']=True
    if change=='name':outer['sourceName']='other'
    if change=='type':outer['typeDefinitionIndex']=14
    if change=='declaring':outer['declaringTypeIndex']=12
    if change=='value':outer['storage']='struct'
    if change=='twice':options['extra']={12:dict(outer,target='recoveredField100',metadataFieldIndex=100)}
    if change=='static':options['static']=True
    with pytest.raises(ValueError):captured(outer,**options)
