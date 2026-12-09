"""Cached closure identity survives static layouts and register aliases."""
import json
import subprocess
from pathlib import Path
import pytest
from grea.recovery.code.wasm.wasm_state_ir import lower


def cached_delegate(*,declaring=30,actual=30,static=False,virtual=False):
    void=dict(identity='void',storage='void',type='void')
    callback=dict(identity='18:31',storage='reference',type='Game.Callback',typeDefinitionIndex=31)
    ctor=dict(metadataMethodIndex=60,name='.ctor',owner='Game.Callback',static=False,
              parameters=[dict(identity='object',storage='reference',type='object'),dict(identity='method-pointer',storage='method-pointer',type='System.IntPtr')],
              result=void,evidence={},constructor=True,delegateConstructor=True,receiverIdentity='18:31',receiverTypeIndex=31,methodInfoUnused=True)
    group=dict(metadataMethodIndex=77,name='GreaSourceMethod77',static=False,owner='Game.Cache',declaringType=declaring,virtual=virtual,sealed=False)
    usages={100:dict(kind='type-info',type=dict(typeDefinitionIndex=31,name='Game.Callback')),
            101:dict(kind='type-info',type=dict(typeDefinitionIndex=30,name='Game.Cache')),
            200:dict(kind='method-definition',metadataMethodIndex=77)}
    cache=dict(identity='owner',storage='reference',type='Game.Cache',target='Instance',typeDefinitionIndex=actual)
    # Allocate, load the foreign singleton, retain it in another local and bind
    # the exact source method. The layout-local identity intentionally is owner.
    local=1 if static else 2
    body=bytes.fromhex('01027f41e400280200100522')+bytes([local])+bytes.fromhex('41e50028020028025c28020022')+bytes([local+1])+bytes.fromhex('41c8012802004100100620')+bytes([local])+bytes.fromhex('0b')
    return lower(body,{},[],callback,object_abi=True,static=static,owner_index=12,owner_type='Game.Caller',
                 calls={('direct',6,0):ctor},resolve_usage=usages.get,static_fields=lambda ti:dict(type='Game.Cache',fields={0:cache})if ti==30 else None,
                 allocators={('direct',5,0):dict(sourceHelper=dict(segmentSha256='a'*64,functionIndex=5,sha256='b'*64))},
                 allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),method_group=lambda mi:group,
                 receiver_compatible=lambda a,b:a==b or(a,b)==(30,40))


@pytest.mark.parametrize('static',[False,True])
@pytest.mark.parametrize('declaring',[30,40])
def test_cached_receiver_uses_loaded_typedef_and_proven_ancestry(static,declaring):
    result=cached_delegate(static=static,declaring=declaring)
    assert 'Game.Cache.@Instance'in result['source']
    assert 'new Game.Callback('in result['source'] and '.@GreaSourceMethod77)'in result['source']
    assert 77 in result['dependenciesNotClaimedRestored']


@pytest.mark.parametrize('options',[dict(declaring=12),dict(actual=None),dict(actual=41)])
def test_layout_owner_label_cannot_replace_actual_receiver_type(options):
    with pytest.raises(ValueError,match='delegate receiver type differs'):cached_delegate(**options)


def test_cached_receiver_cannot_substitute_this_for_direct_virtual_dispatch():
    with pytest.raises(ValueError,match='requires base proof'):cached_delegate(virtual=True)


def test_native_cached_delegate_retains_each_target_instance(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    source='''namespace Game {
public delegate int Callback(int n);
public class Cache {
    public static Cache Instance; public int Offset;
    public int GreaSourceMethod77(int n) { return unchecked(n + Offset); }
}
public class Caller {
    public Callback Build() { BODY }
    public static Callback StaticBuild() { STATIC_BODY }
    public static int Main() {
        var caller=new Caller();
        for(int n=-100; n<=100; n++) {
            var first=new Cache { Offset=n }; Cache.Instance=first;
            var a=caller.Build(); var b=StaticBuild();
            Cache.Instance=new Cache { Offset=n+1000 };
            if(!object.ReferenceEquals(a.Target,first) || !object.ReferenceEquals(b.Target,first)) return 1;
            foreach(int value in new [] { int.MinValue, -9, 0, 12, int.MaxValue })
                if(a(value)!=unchecked(value+n) || b(value)!=unchecked(value+n)) return 2;
        }
        return 0;
    }
}}
'''.replace('STATIC_BODY',cached_delegate(static=True)['source']).replace('BODY',cached_delegate()['source'])
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
