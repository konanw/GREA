import struct
import pytest
from grea.recovery.code.wasm.iterator_owners import cleanup_target, field_type, managed_iterator_name, render


def test_iterator_self_references_and_cleanup_calls_match_the_emitted_type():
    owner = dict(index=7, name='<Run>d__4', genericContainerIndex=-1)
    header = 'private sealed class Parent.<Run>d__4 : IEnumerator<object>, IDisposable, IEnumerator // TypeDefIndex: 7'
    method = dict(index=14, name='<>m__Finally1', declaringType=7, parameterCount=0, flags=1)
    assert managed_iterator_name('Example.Parent.<Run>d__4', 7) == 'Example.Parent.GreaSourceType7'
    assert cleanup_target(owner, method, header) == 'GreaSourceMethod14'
    assert cleanup_target(owner, dict(method, name='System.IDisposable.Dispose'), header) == 'Dispose'
    assert cleanup_target(owner, dict(method, declaringType=8), header) is None
    assert cleanup_target(owner, dict(method, name='<>m__Other1'), header) is None
    assert cleanup_target(owner, method, header.replace('IDisposable, ', '')) is None


def test_iterator_field_arguments_belong_to_their_original_nested_declarations():
    assert field_type('System.Collections.Generic.Dictionary`2.Enumerator<string,Example.Info>')=='System.Collections.Generic.Dictionary<string, Example.Info>.Enumerator'
    assert field_type('Outer`1.Inner`1<int,System.Collections.Generic.List`1<string>>[]')=='Outer<int>.Inner<System.Collections.Generic.List<string>>[]'
    assert field_type('System.Collections.Generic.List`1.Enumerator<string>')=='System.Collections.Generic.List<string>.Enumerator'
    for bad in ('List`1', 'Outer`1.Inner`1<int>', 'List`1<int,string>', 'List`1<int', 'List`1<int>;'):
        with pytest.raises(ValueError):field_type(bad)


@pytest.mark.parametrize('source_name',['<Run>d__4','<<Run>g__Wait|4_0>d'])
def test_iterator_preserves_explicit_getters_and_rejects_incompatible_return_or_state(source_name):
    names=['.ctor','System.IDisposable.Dispose','MoveNext','System.Collections.Generic.IEnumerator<System.Object>.get_Current','System.Collections.IEnumerator.Reset','System.Collections.IEnumerator.get_Current'];md=dict(fields=[dict(index=10,name='<>1__state',typeIndex=3),dict(index=11,name='<>2__current',typeIndex=2),dict(index=12,name='<>4__this',typeIndex=4)],methods=[dict(index=i,name=n,returnTypeIndex=1 if n=='MoveNext'else 2 if n.endswith('.get_Current')else 0,parameterCount=int(i==0),parameterStart=0,flags=1)for i,n in enumerate(names)]);owner=dict(name='<Run>d__4',index=7,genericContainerIndex=-1,fieldStart=0,fieldCount=3);raw=bytearray(300);struct.pack_into('<II',raw,8+10*8,256,12);struct.pack_into('<i',raw,264,3);resolve=lambda i:['void','bool','object','int','Parent','float'][i];header='private sealed class Parent.<Run>d__4 : IEnumerator<object>, IDisposable, IEnumerator';block='private int <>1__state; // 0x8\nprivate object <>2__current; // 0xC\npublic Parent <>4__this; // 0x10';rows=[dict(metadataMethodIndex=i)for i in range(6)];bodies={0:'this.recoveredField10=greaState;',1:'',2:'return false;',3:'return "generic";',5:'return null;'}
    owner['name']=source_name;header=header.replace('<Run>d__4',source_name)
    code,missing,mappings=render(md,raw,owner,header,block,rows,bodies,resolve);assert missing==[4]and 'GreaSourceType7'in code and 'return "generic";'in code and 'return null;'in code and 'recoveredField12'in code and len(mappings)==6
    md['methods'][2]['returnTypeIndex']=3
    with pytest.raises(ValueError,match='return/parameter'):render(md,raw,owner,header,block,rows,bodies,resolve)
    md['methods'][2]['returnTypeIndex']=1;struct.pack_into('<i',raw,264,5)
    with pytest.raises(ValueError,match='int32'):render(md,raw,owner,header,block,rows,bodies,resolve)


def test_iterator_keeps_private_finally_helper_as_explicit_gap():
    names=['.ctor','System.IDisposable.Dispose','MoveNext','System.Collections.Generic.IEnumerator<System.Object>.get_Current','System.Collections.IEnumerator.Reset','System.Collections.IEnumerator.get_Current','<>m__Finally1']
    md=dict(fields=[dict(index=0,name='<>1__state',typeIndex=3),dict(index=1,name='<>2__current',typeIndex=2)],methods=[dict(index=i,name=n,returnTypeIndex=1 if n=='MoveNext'else 2 if n.endswith('.get_Current')else 0,parameterCount=int(i==0),parameterStart=0,flags=1)for i,n in enumerate(names)])
    owner=dict(name='<Run>d__4',index=7,genericContainerIndex=-1,fieldStart=0,fieldCount=2);raw=bytearray(300);struct.pack_into('<II',raw,8+10*8,256,12);struct.pack_into('<i',raw,264,3)
    resolve=lambda i:['void','bool','object','int'][i];header='private sealed class Parent.<Run>d__4 : IEnumerator<object>, IDisposable, IEnumerator';block='private int <>1__state; // 0x8\nprivate object <>2__current; // 0xC'
    rows=[dict(metadataMethodIndex=i)for i in range(7)]
    code,missing,mapping=render(md,raw,owner,header,block,rows,{},resolve)
    assert missing==[0,1,2,4,3,5,6]and 'private void GreaSourceMethod6() { throw 'in code
    assert mapping[-1]['sourceName']=='<>m__Finally1'
    md['methods'][-1]['name']='UnknownHelper'
    with pytest.raises(ValueError,match='member set'):render(md,raw,owner,header,block,rows,{},resolve)
