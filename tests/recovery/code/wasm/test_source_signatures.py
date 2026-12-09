"""Delimiter-aware declarations keep defaults as evidence, not executable inputs."""
import struct
from pathlib import Path

import pytest

from grea.recovery.code.wasm.source_signatures import required_signature, split_arguments
from grea.recovery.code.wasm.owner_candidates import render_owner
from grea.recovery.code.wasm.owner_declarations import delegate_source, qualify_named_types


@pytest.mark.parametrize('value', ['"<color=#3a9321>"', '" : "', '"a,b"', '"(x)"', r'"a\"b, c"', r'"a\\"'])
def test_optional_strings_cannot_split_or_poison_required_parameters(value):
    original='public void Format(Dictionary<string, int> map, string separator = '+value+', int index = 3) { }'
    assert required_signature(original)=='public void Format(Dictionary<string, int> map, string separator, int index) { }'
    code,missing=render_owner('public class Owner','','',[dict(metadataMethodIndex=7,signature=original)],{})
    assert 'Format(Dictionary<string, int> map, string separator, int index)'in code
    assert missing==[7]and 'GREA unrecovered source method 7'in code


@pytest.mark.parametrize('bad', ['"unterminated', 'new Value()', 'Unknown', '1 == 1', '"x" + "y"'])
def test_unknown_defaults_remain_explicit_declaration_gaps(bad):
    with pytest.raises(ValueError):required_signature('public void Run(string value = '+bad+') { }')


def test_argument_splitter_keeps_nested_types_strings_and_escape_sequences():
    assert split_arguments('Dictionary<int, List<string>> items, string s = "<,>(=)", int[] xs')==[
        'Dictionary<int, List<string>> items','string s = "<,>(=)"','int[] xs']
    with pytest.raises(ValueError):split_arguments('List<int>> items')
    with pytest.raises(ValueError):split_arguments('Dictionary<int, string items')


def delegate_fixture(generic=False):
    raw=bytearray(256);struct.pack_into('<II',raw,0,0xFAB11BAF,29)
    tables=[(2,b'T\0'),(10,struct.pack('<IIi',0,0,3))]
    if generic:
        tables += [(12,struct.pack('<iIhhHH',0,0,0,0,0,20)),(14,struct.pack('<iiii',0,1,0,0))]
    for n,data in tables:
        struct.pack_into('<II',raw,8+n*8,len(raw),len(data));raw+=data
    owner=dict(index=0,parentTypeIndex=1,genericContainerIndex=0 if generic else -1,fieldStart=0,fieldCount=0)
    md=dict(types=[dict(byvalTypeIndex=1,namespace='System',name='MulticastDelegate')],fields=[],
            methods=[dict(index=0,returnTypeIndex=2,parameterStart=0)])
    methods=[dict(metadataMethodIndex=1,signature='public void .ctor(object object, IntPtr method) { }'),
             dict(metadataMethodIndex=0,signature='public virtual '+('T'if generic else'Value')+' Invoke(Value value) { }')]
    resolver=lambda i:{2:'T'if generic else'A.Value',3:'A.Value'}[i]
    return raw,md,owner,methods,resolver


def test_delegate_binds_exact_parameter_types_and_keeps_generic_constraints():
    for generic in (False,True):
        raw,md,owner,methods,resolver=delegate_fixture(generic)
        header='public sealed class Convert'+('<T>'if generic else'')+' : MulticastDelegate'
        text=delegate_source(md,owner,header,methods,raw=raw,resolve_type=resolver)
        assert text=='public delegate '+('T Convert<T>(A.Value value) where T : class, new();\n'if generic else'A.Value Convert(A.Value value);\n')
    with pytest.raises(ValueError,match='parameter identity'):
        delegate_source(md,owner,header.replace('<T>','<U>'),methods,raw=raw,resolve_type=resolver)
    with pytest.raises(ValueError,match='unresolved registered'):
        delegate_source(md,owner,header,methods,raw=raw,resolve_type=lambda _: 'Unknown')
    owner['fieldCount']=1
    with pytest.raises(ValueError,match='delegate shape'):delegate_source(md,owner,header,methods,raw=raw,resolve_type=resolver)


def test_qualification_removes_defaults_before_parsing_parentheses_and_types():
    raw,md,owner,_,_=delegate_fixture()
    signature=r'public string Format(string value = "x,)<color=\"y\">") { }'
    _,_,rows,_,gaps=qualify_named_types(raw,md,dict(owner,parentTypeIndex=-1),'','',
        [dict(metadataMethodIndex=0,signature=signature)],lambda _: 'string')
    assert not gaps and rows[0]['signature']=='public string Format(string value) { }'


def test_native_roslyn_accepts_qualified_and_generic_delegates(tmp_path):
    from grea.development.csharp import _resolve_toolchain, _run_semantic
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    if not(sdk/'dotnet').is_file():pytest.skip('Installed Unity SDK unavailable')
    refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*/*.dll'))
    if not refs:pytest.skip('Installed reference assemblies unavailable')
    declarations=[]
    for generic in (False,True):
        raw,md,owner,methods,resolver=delegate_fixture(generic)
        declarations.append(delegate_source(md,owner,'public sealed class '+('Factory<T>'if generic else'Convert')+' : MulticastDelegate',methods,raw=raw,resolve_type=resolver))
    signature=required_signature(r'public static string Format(string separator = "x,)<color=\"y\">") { }')
    source='namespace A { public class Value {} } namespace B { public class Value {} '+''.join(declarations)+'''
    public class Client {
        static A.Value Identity(A.Value value) => value;
        static Value Build(A.Value value) => new Value();
        Convert converter = Identity;
        Factory<Value> factory = Build;
    '''+signature.replace('{ }','{ return separator; }')+' } }'
    p=tmp_path/'Delegates.cs';p.write_text(source)
    result,_=_run_semantic(tmp_path,'syntax-audit',[dict(name='Probe',sources=[str(p)],references=[str(r)for r in refs],defines=[],languageVersion='latest')],_resolve_toolchain(dict(dotnet=str(sdk/'dotnet'),sdkRoot=sorted((sdk/'sdk').glob('*'))[-1])))
    assert not result['semanticDiagnostics']
    assert not result['files'][0]['diagnostics']
