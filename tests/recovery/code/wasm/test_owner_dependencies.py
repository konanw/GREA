import struct
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.owner_dependencies import expand


def fixture():
    raw=bytearray(256+3*88)
    struct.pack_into('<II',raw,8+19*8,256,3*88)
    types=[dict(index=i,name='T'+str(i),byvalTypeIndex=i,parentTypeIndex=-1,declaringIl2CppTypeIndex=-1,fieldStart=0,fieldCount=int(i==0),methodStart=0,methodCount=0,genericContainerIndex=-1)for i in range(3)]
    md=dict(types=types,fields=[dict(index=0,typeIndex=1)],methods=[])
    words={24:3,28:100,100:200,104:208,108:216,200:0,204:18<<16,208:1,212:18<<16,216:2,220:18<<16}
    def word(i):
        if i not in words:raise ValueError('Uncovered source byte')
        return words[i]
    resolver=SimpleNamespace(image=SimpleNamespace(word=word),registration=0,name=lambda i:'T'+str(i))
    return raw,md,resolver,words


def test_declaration_closure_follows_identity_and_reports_external_boundary():
    raw,md,r,w=fixture();dump='// Image 0: A.dll - 0\n// Image 1: B.dll - 2\n'
    out=expand(raw,md,dump,r,[0],dict(assemblies=['A']))
    assert out['typeIndices']==[0,1]and out['dependencyTypeIndices']==[1]and out['complete']and not out['claimsRestoredMethods']
    w[208]=2;out=expand(raw,md,dump,r,[0],dict(assemblies=['A']))
    assert out['typeIndices']==[0]and out['externalTypes']==[dict(typeIndex=2,type='T2',assembly='B')]


def test_dependency_budget_and_missing_data_stay_explicit_gaps():
    raw,md,r,w=fixture();dump='// Image 0: A.dll - 0\n'
    out=expand(raw,md,dump,r,[0],dict(assemblies=['A'],maxTypes=1))
    assert out['typeIndices']==[0]and not out['complete']and 'budget'in out['gaps'][0]['reason']
    del w[212];out=expand(raw,md,dump,r,[0],dict(assemblies=['A']))
    assert out['typeIndices']==[0]and not out['complete']
    with pytest.raises(ValueError):expand(raw,md,dump,r,[0],dict(assemblies=['Missing']))


def test_nested_metadata_must_agree_with_original_parent():
    raw,md,r,w=fixture();at=len(raw);raw.extend(struct.pack('<i',1));struct.pack_into('<II',raw,8+15*8,at,4)
    struct.pack_into('<i',raw,256+48,0);struct.pack_into('<H',raw,256+72,1)
    with pytest.raises(ValueError,match='parent differs'):expand(raw,md,'// Image 0: A.dll - 0\n',r,[0],dict(assemblies=['A']))
    md['types'][1]['declaringIl2CppTypeIndex']=0
    out=expand(raw,md,'// Image 0: A.dll - 0\n',r,[0],dict(assemblies=['A']))
    assert out['typeIndices']==[0,1]and out['complete']


def test_explicit_external_dependencies_do_not_expand_entire_external_assembly():
    raw,md,r,w=fixture();dump='// Image 0: A.dll - 0\n// Image 1: B.dll - 1\n'
    out=expand(raw,md,dump,r,[0],dict(assemblies=['A'],includeTypes=[1]));assert out['typeIndices']==[0,1]and out['rootTypeIndices']==[0]and out['explicitDependencyTypeIndices']==[1]
    md['types'][1].update(fieldCount=1);w[208]=2
    out=expand(raw,md,dump,r,[0],dict(assemblies=['A'],includeTypes=[1]));assert out['typeIndices']==[0,1]and out['externalTypes'][0]['typeIndex']==2
    for inc in [[1,1],[99],[True]]:
        with pytest.raises(ValueError):expand(raw,md,dump,r,[0],dict(assemblies=['A'],includeTypes=inc))


def test_provided_source_types_stop_closure_without_erasing_edges():
    raw,md,r,w=fixture();dump='// Image 0: A.dll - 0\n'
    result=expand(raw,md,dump,r,[0],dict(assemblies=['A'],providedTypeIndices=[1]))
    assert result['typeIndices']==[0]and result['externalTypes']==[dict(typeIndex=1,type='T1',assembly='A')]
    assert result['edges']==[dict(fromTypeIndex=0,toTypeIndex=1,member='field 0')]
    for provided in ([0],[1,1],[99],[True]):
        with pytest.raises(ValueError):expand(raw,md,dump,r,[0],dict(assemblies=['A'],providedTypeIndices=provided))
