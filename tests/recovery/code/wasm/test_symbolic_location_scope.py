"""Symbolic addresses must retain their source location and managed root scope."""
import json
import re
import subprocess
from pathlib import Path

import pytest

from grea.recovery.code.wasm.wasm_state_ir import _lower


INT=dict(identity='int',storage='int',type='int')
PAYLOAD=dict(identity='18:12',storage='reference',type='Payload',typeDefinitionIndex=12,
             components={8:dict(INT,target='Value')})
NEXT=dict(metadataMethodIndex=7,owner='Probe',name='Next',static=True,
          parameters=[INT],result=INT,evidence={})
ADDRESS_BODY='01017f0240200041086a2104200121004109410010071a0b2004200236020020042802000b'
FRAME_SELECT='01017f230041106b21022002240020024101360200200241023602042002200241046a20001b280200200241106a24000b'


def address_method(*,facts=True,value_type=False):
    return _lower(bytes.fromhex(ADDRESS_BODY),{},
        [dict(PAYLOAD,name='item'),dict(PAYLOAD,name='replacement'),dict(INT,name='n')],INT,
        static=True,object_abi=True,general=True,calls={('direct',7,0):NEXT},
        allocation_facts=(lambda _:dict(valueType=value_type))if facts else None)


def frame_select(*,partial=False):
    return _lower(bytes.fromhex(FRAME_SELECT),{},[dict(INT,name='n')],INT,
        static=True,object_abi=True,general=True,diagnostic=partial,partial=partial)


def test_cross_scope_field_address_keeps_the_original_managed_reference():
    lifted=address_method();source=lifted['source']
    declaration=re.search(r'Payload (greaAlias\d+);',source)
    assert declaration and source.index(declaration[0])<source.index('{')
    alias=declaration[1]
    assert source.index(alias+' = @item;')<source.index('Probe.@Next(')
    assert source.index('Probe.@Next(')<source.index(alias+'.@Value = @n;')
    assert 'ref Payload'not in source and 'Payload '+alias+' ='not in source
    assert lifted['dependenciesNotClaimedRestored']==[7]


@pytest.mark.parametrize('options',[dict(facts=False),dict(value_type=True)])
def test_unknown_or_value_root_is_not_copied_to_hoist_an_address(options):
    with pytest.raises(ValueError,match='without a managed reference root'):
        address_method(**options)


def test_frame_select_keeps_distinct_locations_unresolved_instead_of_emitting_a_pointer_value():
    with pytest.raises(ValueError,match='symbolic select requires exact location proof'):
        frame_select()
    result=frame_select(partial=True)
    assert result['partial'] and len(result['blockers'])==1
    assert 'GreaGap.Unrecovered('in result['source']
    assert not re.search(r'\bgreaFrame\b',result['source'])
    assert '? greaFrame'not in result['source']


def test_native_address_alias_mutation_order_null_and_partial_gap(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'))
    refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'))
    runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:
        pytest.skip('Installed .NET SDK unavailable')
    source='''using System;
public class Payload { public int Value; }
public class Probe {
    static int Trace; static bool Fail;
    public static int Next(int n) { Trace=Trace*10+n; if(Fail) throw new ArgumentException(); return n; }
    public static int Run(Payload item,Payload replacement,int n) { ADDRESS }
    public static int Frame(int n) { FRAME }
    public static int Main() {
        foreach(int n in new [] {int.MinValue,-1,0,17,int.MaxValue}) {
            Trace=0; var original=new Payload {Value=3}; var replacement=new Payload {Value=5};
            if(Run(original,replacement,n)!=n || original.Value!=n || replacement.Value!=5 || Trace!=9) return 1;
        }
        Trace=0; try { Run(null,new Payload(),42); return 2; } catch(NullReferenceException) {}
        if(Trace!=9) return 3;
        var unchanged=new Payload {Value=31}; Trace=0; Fail=true;
        try { Run(unchanged,null,42); return 4; } catch(ArgumentException) {}
        if(unchanged.Value!=31 || Trace!=9) return 5;
        foreach(int n in new [] {0,1}) {
            try { Frame(n); return 6; } catch(Grea.Recovery.GreaGapException) {}
        }
        return 0;
    }
}'''.replace('ADDRESS',address_method()['source']).replace('FRAME',frame_select(partial=True)['source'])
    code=tmp_path/'Probe.cs';code.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    gap=Path(__file__).resolve().parents[4]/'src/grea/recovery/targets/unity_source/GreaGap.cs'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',
        *[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{code}"',f'"{gap}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(
        tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
