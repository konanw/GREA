"""An archived concrete property implementation selected by its original interface slot."""
import hashlib
import json
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.candidate_corpus import export
from recovery.code.wasm.test_owner_candidates import fixture
from recovery.test_wasm_code_sources import section, uleb


def original_dispatch(tmp_path, kind='interface', *, constructor_calls_setter=False):
    source, _ = fixture(tmp_path)
    source.pop('methods')
    source.pop('profile')

    def pin(path):
        return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    metadata = tmp_path/'metadata'
    raw = bytearray(metadata.read_bytes())

    def table(section, suffix):
        at = 8+section*8
        start, size = struct.unpack_from('<II', raw, at)
        data = raw[start:start+size]+suffix
        struct.pack_into('<II', raw, at, len(raw), len(data))
        base = len(raw)
        raw.extend(data)
        return base, size

    strings, name = table(2, b'IReadable\0')
    methods, _ = table(5, struct.pack('<IiiiiIHHHH', raw.index(b'get_Value\0',strings)-strings,
                      2,1,0,-1,0x06000004,0x446,0,0,0))
    struct.pack_into('<H',raw,methods+24,0x46)
    struct.pack_into('<H',raw,methods+28,0)
    types, _ = table(19, struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name,
                     raw.index(b'Example\0',strings)-strings,4,-1,-1,-1,-1,0xa1,1,3,0,0,0,-1,0,0,
                     1,0,0,0,0,0,0,0,0,0x02000003))
    struct.pack_into('<ii',raw,types+56,0,0)
    struct.pack_into('<HHH',raw,types+74,1,0,int(kind=='interface'))
    if kind=='virtual':
        struct.pack_into('<i',raw,types+16,4)
        struct.pack_into('<I',raw,types+2*88+28,0x81)
    table(17,struct.pack('<I',(3<<29)|1))
    table(18,struct.pack('<ii',4,0))
    metadata.write_bytes(raw)
    source['metadata']=pin(metadata)
    module=tmp_path/'module'
    binary=bytearray(module.read_bytes())
    memory=len(binary)-512
    for offset,value in ((56,5),(72,3),(144,288),(288,2),(292,18<<16|6)):
        struct.pack_into('<I',binary,memory+offset,value)
    if constructor_calls_setter:
        prefix = bytes.fromhex('03 070020002802080b 0900200020013602080b')
        empty = section(10, prefix+bytes.fromhex('02000b'))
        # this.Value = this.backing; the setter invocation is original instruction 5.
        constructor = bytes.fromhex('0020002000280208410010010b')
        assert binary.count(empty) == 1
        binary = binary.replace(empty, section(10, prefix+uleb(len(constructor))+constructor))
    module.write_bytes(binary)
    source['segments']=[pin(module)]
    dump=tmp_path/'dump'
    declaration='public interface' if kind=='interface' else 'public abstract class'
    dump.write_text('// Image 0: Game.dll - 0\n// Image 1: mscorlib.dll - 1\n// Image 2: Contracts.dll - 2\n'
                    +dump.read_text().replace('public class Node //','public class Node : IReadable //')
                    +'// Namespace: Example\n'+declaration+' IReadable // TypeDefIndex: 2\n{\n// RVA: -1\npublic abstract object get_Value();\n}\n', newline="\n")
    source['dump']=pin(dump)
    source_path=tmp_path/'source.json'
    source_path.write_text(json.dumps(source))
    excluded=tmp_path/'excluded.json'
    excluded.write_text(json.dumps(dict(excludedTypes=[dict(typeIndex=0,type='Example.Node',disposition='archive-only')])))
    scope=dict(typeIndices=[2],assemblies=['Game','Contracts'],exclusions=pin(excluded),archivedInitializerMethods=[2])
    binding=dict(receiverTypeIndex=0,declaration=3,kind=kind,slot=0,vtableSlot=0,implementation=0)

    def execute(name, **changes):
        request=tmp_path/(name+'.json')
        selection={k:v for k,v in {**scope,**changes}.items() if v is not None}
        request.write_text(json.dumps(dict(schemaVersion=1,sourceRequest=pin(source_path),scope=selection)))
        return export(SimpleNamespace(manifest=str(request),expected_manifest=pin(request)['sha256'],
                                      output=str(tmp_path/name),resume=False))
    return binding,execute


@pytest.mark.parametrize('kind',['interface','virtual'])
def test_only_bound_archive_method_and_initializer_enter_the_corpus(tmp_path,kind):
    entry,execute=original_dispatch(tmp_path,kind)
    old=execute('default')
    assert old['archivedInitializerMethods']==[2] and 'archivedDispatchMethods' not in old
    result=execute('bound',archivedDispatchBindings=[entry])
    assert result['archivedDispatchMethods']==[0] and result['archivedInitializerMethods']==[2]
    rows=[json.loads(s) for s in (tmp_path/'bound/methods.jsonl').read_text().splitlines()]
    assert [(r['category'],r['status']) for r in rows[:3]]==[
        ('runtime-dispatch','matched_nonempty'),('archive-only','archive-only'),('runtime-initializer','matched_original_noop')]
    assert rows[1]['target'] is None
    code=(tmp_path/'bound'/rows[0]['target']['path']).read_text()
    assert 'return this.@backing;' in code and 'GREA unrecovered source method 1' in code


@pytest.mark.parametrize('change',[{'receiverTypeIndex':1},{'implementation':1},{'vtableSlot':1},{'slot':1},
                                    {'methodSpecIndex':0},{'declaration':1},{'kind':'virtual'},{'slot':False}])
def test_archived_dispatch_requires_the_exact_original_slot(tmp_path,change):
    entry,execute=original_dispatch(tmp_path)
    with pytest.raises(ValueError):
        execute('wrong',archivedDispatchBindings=[dict(entry,**change)])
    assert not (tmp_path/'wrong').exists()


def test_archive_dispatch_rejects_duplicate_slots_and_excluded_assemblies(tmp_path):
    entry,execute=original_dispatch(tmp_path)
    with pytest.raises(ValueError):
        execute('duplicate',archivedDispatchBindings=[entry,entry])
    with pytest.raises(ValueError,match='assembly or archive policy'):
        execute('foreign',assemblies=['Contracts'],archivedInitializerMethods=None,archivedDispatchBindings=[entry])


def test_archived_ordinary_binding_is_replayed_from_original_caller_bytes(tmp_path):
    _, execute = original_dispatch(tmp_path, constructor_calls_setter=True)
    site = dict(caller=2, callee=1, instruction=5, kind='call')
    result = execute('original-call', archivedOrdinaryCallBindings=[site])
    assert result['archivedOrdinaryCallMethods'] == [1]
    rows = [json.loads(line) for line in (tmp_path/'original-call/methods.jsonl').read_text().splitlines()]
    assert [r['category'] for r in rows[:3]] == ['archive-only','runtime-ordinary-call','runtime-initializer']
    assert rows[1]['status'] == 'matched_nonempty' and rows[0]['target'] is None
    for change in (dict(instruction=6),dict(callee=0),dict(kind='delegate-target')):
        with pytest.raises(ValueError, match='original instructions'):
            execute('different-call', archivedOrdinaryCallBindings=[dict(site, **change)])
    with pytest.raises(ValueError, match='unreachable'):
        execute('unrooted', archivedInitializerMethods=None, archivedOrdinaryCallBindings=[site])
    with pytest.raises(ValueError, match='member scope'):
        execute('duplicate-call', archivedOrdinaryCallBindings=[site, site])


@pytest.mark.parametrize('kind',['interface','virtual'])
def test_a_slot_declared_by_an_archived_type_binds_its_archived_implementation(tmp_path,kind):
    from grea.recovery.code.wasm.candidate_corpus import archived_dispatch_members, source_scope_policy

    entry,_=original_dispatch(tmp_path,kind)
    source=json.loads((tmp_path/'source.json').read_text())
    def members(*excluded):
        policy_file=tmp_path/'policy.json'
        policy_file.write_text(json.dumps(dict(excludedTypes=[dict(typeIndex=i,type=name,disposition='archive-only')
                                                              for i,name in excluded])))
        pinned=dict(path=str(policy_file),sha256=hashlib.sha256(policy_file.read_bytes()).hexdigest())
        scope=dict(typeIndices=[2],assemblies=['Game','Contracts'],exclusions=pinned,archivedDispatchBindings=[entry])
        policy=source_scope_policy(tmp_path,scope,tmp_path,source)
        return dict(archived_dispatch_members(policy.scope,tmp_path,source,policy.metadata,policy.images,policy.starts))
    assert members((0,'Example.Node'))=={0:{0}}
    # The archived hierarchy answers its own slot: the declaration is archived like the implementation.
    assert members((0,'Example.Node'),(2,'Example.IReadable'))=={0:{0}}
    # The implementation itself must be archived; a selected type is generated whole.
    with pytest.raises(ValueError,match='assembly or archive policy'):
        members((2,'Example.IReadable'))
