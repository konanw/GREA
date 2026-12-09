import json
from pathlib import Path

import pytest

from grea.recovery.code.wasm.method_assemblies import validate
from grea.recovery.code.wasm.unity_method_overlay import digest


def fixture(tmp_path):
    project = tmp_path/'Unity'
    (project/'Assets').mkdir(parents=True)
    folder = 'Assets/Game/Scripts/Recovered.123456789abc.DodFixLib'
    value = dict(name='Recovered.123456789abc.DodFixLib', references=[], autoReferenced=True)
    source = tmp_path/'source.json'
    source.write_text(json.dumps(value))
    meta = tmp_path/'source.meta'
    meta.write_text('fileFormatVersion: 2\nguid: '+'a'*32+'\n')
    row = dict(asset=folder+'/DodFixLib.asmdef', sourceAssembly='DodFixLib',
               before=None, after=digest(source.read_bytes()), translation=source.name,
               guid='a'*32, metaTranslation=meta.name, metaSha256=digest(meta.read_bytes()))
    scripts = [dict(asset=folder+'/SampleCore/FP.cs', typeIndex=10,
                    methods=[dict(typeIndex=10)])]
    dump = '// Image 0: Main.dll - 0\n// Image 1: DodFixLib.dll - 10\n// Image 2: Other.dll - 20\n'
    return project, row, scripts, dump


def test_pinned_assembly_creation_resume_and_edit(tmp_path):
    project, row, scripts, dump = fixture(tmp_path)
    changes, meta = validate(project, tmp_path, [row], scripts, dump)
    assert not (project/row['asset']).exists()
    for path, (_, data) in changes.items():
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
    for path, data in meta.items():
        path.write_bytes(data)
    assert validate(project, tmp_path, [row], scripts, dump)[1] == meta
    target = project/row['asset']
    old = target.read_bytes()
    source = tmp_path/row['translation']
    value = json.loads(source.read_text())
    value['references'] = ['Existing.Source']
    value['autoReferenced'] = False
    source.write_text(json.dumps(value))
    row.update(before=digest(old), after=digest(source.read_bytes()))
    assert validate(project, tmp_path, [row], scripts, dump)[0][target][0] == digest(old)
    target.write_text('local edit')
    with pytest.raises(ValueError, match='occupied or modified'):
        validate(project, tmp_path, [row], scripts, dump)


@pytest.mark.parametrize('patch', [
    {'asset':'../outside.asmdef'}, {'asset':'Assets/Other.asmdef'},
    {'sourceAssembly':'Other'}, {'sourceAssembly':'Missing'},
    {'after':'0'*64}, {'guid':'b'*32}, {'before':'0'*64},
])
def test_rejects_assembly_identity_path_and_fingerprint_changes(tmp_path, patch):
    project, row, scripts, dump = fixture(tmp_path)
    with pytest.raises(ValueError):
        validate(project, tmp_path, [dict(row, **patch)], scripts, dump)
    assert not list((project/'Assets').rglob('*.asmdef'))


@pytest.mark.parametrize('patch', [
    {'name':'Assembly-CSharp'}, {'allowUnsafeCode':True},
    {'references':['A','A']}, {'references':['Recovered.123456789abc.DodFixLib']},
    {'references':[None]}, {'autoReferenced':None}, {'autoReferenced':1},
])
def test_rejects_unsupported_compilation_options(tmp_path, patch):
    project, row, scripts, dump = fixture(tmp_path)
    source = tmp_path/row['translation']
    value = json.loads(source.read_text())
    value.update(patch)
    source.write_text(json.dumps(value))
    row['after'] = digest(source.read_bytes())
    with pytest.raises(ValueError):
        validate(project, tmp_path, [row], scripts, dump)


def test_requires_source_owner_and_unambiguous_compilation_boundary(tmp_path):
    project, row, scripts, dump = fixture(tmp_path)
    with pytest.raises(ValueError, match='no reviewed'):
        validate(project, tmp_path, [row], [], dump)
    with pytest.raises(ValueError, match='different source'):
        validate(project, tmp_path, [row], [dict(scripts[0], typeIndex=20)], dump)
    nested = project/Path(scripts[0]['asset']).parent/'Nested.asmdef'
    nested.parent.mkdir(parents=True)
    nested.write_text('{"name":"Nested"}')
    with pytest.raises(ValueError, match='Nested assembly'):
        validate(project, tmp_path, [row], scripts, dump)
    nested.unlink()
    other = project/'Assets/Other.asmdef'
    other.write_text(json.dumps(dict(name='Recovered.123456789abc.DodFixLib')))
    with pytest.raises(ValueError, match='already belongs'):
        validate(project, tmp_path, [row], scripts, dump)


def test_rejects_symbolic_metadata_and_invalid_boundaries(tmp_path):
    project, row, scripts, dump = fixture(tmp_path)
    target = project/row['asset']
    target.parent.mkdir(parents=True)
    Path(str(target)+'.meta').symlink_to(tmp_path/'source.meta')
    with pytest.raises(ValueError, match='metadata'):
        validate(project, tmp_path, [row], scripts, dump)
    with pytest.raises(ValueError, match='boundar'):
        validate(project, tmp_path, [row], scripts, '// Image 0: DodFixLib.dll - 10\n')


@pytest.mark.parametrize('placement', ['nested', 'same-folder'])
@pytest.mark.parametrize('reference', ['Other.Runtime', 'GUID:'+'b'*32])
def test_rejects_asmref_compilation_override(tmp_path, placement, reference):
    project, row, scripts, dump = fixture(tmp_path)
    folder = Path(scripts[0]['asset']).parent if placement == 'nested' else Path(row['asset']).parent
    override = project/folder/'Override.asmref'
    override.parent.mkdir(parents=True, exist_ok=True)
    override.write_text(json.dumps({'reference': reference}))
    with pytest.raises(ValueError, match='Assembly reference diverts'):
        validate(project, tmp_path, [row], scripts, dump)
    assert not (project/row['asset']).exists()


def test_unrelated_asmref_does_not_change_reviewed_boundary(tmp_path):
    project, row, scripts, dump = fixture(tmp_path)
    sibling = project/Path(row['asset']).parent/'Other/Other.asmref'
    sibling.parent.mkdir(parents=True)
    sibling.write_text('{"reference":"Other.Runtime"}')
    changes, _ = validate(project, tmp_path, [row], scripts, dump)
    assert project/row['asset'] in changes
