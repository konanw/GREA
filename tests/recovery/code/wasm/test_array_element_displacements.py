"""Typed element locations retain the array header through folded arithmetic."""
import json
from pathlib import Path
import subprocess
import pytest
from grea.recovery.code.wasm.wasm_state_ir import lower, ELEMENT_SIZES
from grea.recovery.code.wasm.wasm_state_methods import MEMORY
from recovery.code.wasm.test_wasm_forwarders import leb

INT=dict(identity='int',storage='int',type='int')
VOID=dict(identity='void',storage='void',type='void')

def const(n):return b'\x41'+leb(n)
def address(shape='after',*,size=4,data=16):
    array=b'\x20\x01';index=b'\x20\x02'+(const(size.bit_length()-1)+b'\x74'if size>1 else b'')
    if shape=='after':return array+index+b'\x6a'+const(data)+b'\x6a'
    if shape=='before':return array+const(data)+b'\x6a'+index+b'\x6a'
    if shape=='left-before':return const(data)+array+b'\x6a'+index+b'\x6a'
    if shape=='left-after':return const(data)+array+index+b'\x6a\x6a'
    if shape=='split':return array+const(4)+b'\x6a'+index+b'\x6a'+const(data-4)+b'\x6a'
    if shape=='subtract':return array+index+b'\x6a'+const(data+8)+b'\x6a'+const(8)+b'\x6b'
    if shape=='bare':return array+index+b'\x6a'
    raise AssertionError(shape)

def ir(code,element=INT,*,prefix=b'\0',result=None,string=False,resolve=True,**kwargs):
    type_name='string'if string else element['type']+'[]'
    ps=[dict(identity='string'if string else'array:'+type_name,storage='reference',type=type_name,name='values'),dict(INT,name='i')]
    return lower(prefix+code+b'\x0b',{},ps,result or element,object_abi=True,array_element=(lambda n:element if n==type_name else None)if resolve else None,**kwargs)

@pytest.mark.parametrize('storage',['byte','char','int','long','float','double','reference'])
@pytest.mark.parametrize('shape',['before','after','left-before','left-after','split','subtract'])
def test_all_supported_element_widths_keep_the_same_index(storage,shape):
    e=dict(identity='object'if storage=='reference'else storage,storage=storage,type='object'if storage=='reference'else storage)
    load,align,_=MEMORY[storage];r=ir(address(shape,size=ELEMENT_SIZES[storage])+bytes([load,align,0]),e)
    assert '@values[unchecked((int)(@i))]'in r['source']
    assert 'IntPtr'not in r['source']and 'unsafe'not in r['source']
    if shape in ('before','left-before'):assert any(o['kind']=='array-element-address'and o['baseOffset']==16 for o in r['stateIR']['operations'])
    else:assert any(o['kind']=='array-element-displacement'and o['offset']==16 for o in r['stateIR']['operations'])

@pytest.mark.parametrize('shape',['before','after','split'])
def test_string_uses_its_own_header_and_remains_immutable(shape):
    e=dict(identity='char',storage='char',type='char',readOnly=True)
    r=ir(address(shape,size=2,data=12)+bytes([0x2f,1,0]),e,string=True)
    assert '@values[unchecked((int)(@i))]'in r['source']
    with pytest.raises(ValueError,match='immutable string'):
        ir(address(shape,size=2,data=12)+const(65)+bytes([0x3b,1,0]),e,string=True,result=VOID)

@pytest.mark.parametrize('case',['wrong-header','wrong-scale','wrong-alignment','wrong-width','missing-type','unbounded','dynamic-displacement','pointer-result','pointer-multiply'])
def test_address_is_not_accepted_as_an_integer_or_an_unproved_location(case):
    code=address();opts={}
    if case=='wrong-header':code=address(data=20)
    if case=='wrong-scale':code=address(size=2)
    if case=='missing-type':opts['resolve']=False
    if case=='unbounded':code=address(data=4096)
    if case=='dynamic-displacement':code+=b'\x20\x02\x6a'
    if case=='pointer-multiply':code+=const(2)+b'\x6c'
    if case!='pointer-result':code+=bytes([0x2d if case=='wrong-width'else 0x28,1 if case=='wrong-alignment'else 2,0])
    with pytest.raises(ValueError):ir(code,**opts)


def bump(parameter=INT):
    return dict(metadataMethodIndex=7,name='Bump',owner='Probe',static=True,parameters=[dict(parameter,byRef='ref')],result=VOID,evidence={},methodInfoUnused=True)

@pytest.mark.parametrize('shape',['before','after','left-before','left-after','split','subtract'])
def test_by_ref_requires_the_complete_element_address(shape):
    r=ir(address(shape)+const(0)+b'\x10\x07',result=VOID,calls={('direct',7,0):bump()})
    assert 'Probe.@Bump(ref @values[unchecked((int)(@i))]);'in r['source']
    assert any(o['kind']=='array-element-reference'and o['offset']==16 for o in r['stateIR']['operations'])

@pytest.mark.parametrize('shape,data,parameter',[('bare',16,INT),('after',20,INT),('after',16,dict(identity='uint',storage='uint',type='uint'))])
def test_by_ref_rejects_header_pointer_wrong_displacement_or_type(shape,data,parameter):
    with pytest.raises(ValueError,match='by-ref'):
        ir(address(shape,data=data)+const(0)+b'\x10\x07',result=VOID,calls={('direct',7,0):bump(parameter)})


def update_body():
    # A saved address is used to load, then store an incremented element.
    return ir(address()+b'\x22\x04\x20\x04\x28\x02\x00'+const(1)+b'\x6a\x36\x02\x00',prefix=bytes.fromhex('01017f'),result=VOID)


def test_saved_element_address_survives_read_modify_write():
    r=update_body();assert r['source'].count('@values[')==2
    assert 'array-element-displacement'in str(r['stateIR']['operations'])


def test_native_indexers_preserve_bits_identity_bounds_and_evaluation_order(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    calls={('direct',1,0):dict(metadataMethodIndex=1,name='GetArray',owner='Probe',static=True,parameters=[],result=dict(identity='array:int[]',storage='reference',type='int[]'),evidence={},methodInfoUnused=True),('direct',2,0):dict(metadataMethodIndex=2,name='GetIndex',owner='Probe',static=True,parameters=[],result=INT,evidence={},methodInfoUnused=True)}
    ordered=ir(const(0)+b'\x10\x01'+const(0)+b'\x10\x02'+const(2)+b'\x74\x6a'+const(16)+b'\x6a\x28\x02\x00',calls=calls)['source']
    source='''using System; public class Probe {
      public static int Order; public static bool Fail; public static int[] Data;
      public static int[] GetArray() { Order=Order*10+1; return Data; }
      public static int GetIndex() { Order=Order*10+2; if(Fail) throw new InvalidOperationException(); return 1; }
      public static void Bump(ref int n) { n=unchecked(n+7); }
      public int Read(int[] values,int i) { READ }
      public int Ordered(int[] values,int i) { ORDERED }
      public void Update(int[] values,int i) { UPDATE }
      public void ByRef(int[] values,int i) { BYREF }
      public static int Main() {
        var p=new Probe(); var a=new [] {int.MinValue,-1,0,int.MaxValue};
        for(int i=0;i<a.Length;i++) { int n=a[i]; if(p.Read(a,i)!=n) return 1; p.Update(a,i); if(a[i]!=unchecked(n+1)) return 2; p.ByRef(a,i); if(a[i]!=unchecked(n+8)) return 3; }
        Data=a; Order=0; if(p.Ordered(null,0)!=a[1]||Order!=12) return 4;
        Data=null; Order=0; Fail=true; try {p.Ordered(null,0);return 5;} catch(InvalidOperationException) {} if(Order!=12) return 6;
        Fail=false; Order=0; try {p.Ordered(null,0);return 7;} catch(NullReferenceException) {} if(Order!=12) return 8;
        foreach(int i in new [] {-1,a.Length,int.MinValue,int.MaxValue}) { try {p.Read(a,i);return 9;} catch(IndexOutOfRangeException) {} }
        return 0;
      }
    }'''.replace('READ',ir(address('before')+bytes.fromhex('280200'))['source']).replace('ORDERED',ordered).replace('UPDATE',update_body()['source']).replace('BYREF',ir(address()+const(0)+b'\x10\x07',result=VOID,calls={('direct',7,0):bump()})['source'])
    probe=tmp_path/'Probe.cs';probe.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{p}"'for p in sorted(refs[-1].glob('*.dll'))],f'"{probe}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60);assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30);assert ran.returncode==0,ran.stdout+ran.stderr
