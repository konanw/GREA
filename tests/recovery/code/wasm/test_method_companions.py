from pathlib import Path

import pytest

from grea.recovery.code.wasm.method_companions import BUILTIN_SOURCES, validate
from grea.recovery.code.wasm.unity_method_overlay import digest


def fixture(tmp_path):
    project = tmp_path/'Unity'
    (project/'Assets').mkdir(parents=True)
    guid = 'd'*32
    meta = ('fileFormatVersion: 2\nguid: '+guid+'\n').encode()
    (tmp_path/'support.meta').write_bytes(meta)
    row = dict(asset='Assets/Game/Scripts/Example/GreaWasmFloat32.cs',
               role='reviewed-runtime-support', builtin='wasm-float32', guid=guid,
               after=digest(BUILTIN_SOURCES['wasm-float32'].read_bytes()),
               metaTranslation='support.meta', metaSha256=digest(meta))
    return project, row


def test_builtin_support_is_pinned_and_additive(tmp_path):
    project, row = fixture(tmp_path)
    files = validate(project, tmp_path, [row])
    target = project/row['asset']
    assert files[target] == BUILTIN_SOURCES['wasm-float32'].read_bytes()
    assert not target.exists()  # validation cannot stage a partial candidate
    for path, data in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    assert validate(project, tmp_path, [row]) == files
    target.write_text('user edit')
    with pytest.raises(ValueError, match='occupied or locally modified'):
        validate(project, tmp_path, [row])


@pytest.mark.parametrize('override', [
    {'builtin': '../GreaWasmFloat32.cs'}, {'builtin': {}},
    {'translation': 'unreviewed.cs'}, {'asset': 'Assets/Game/Scripts/Other.cs'},
    {'asset': 'Assets/Other/GreaWasmFloat32.cs'}, {'role': 'license'},
    {'after': '0'*64},
])
def test_builtin_rejects_unpinned_or_ambiguous_source(tmp_path, override):
    project, row = fixture(tmp_path)
    with pytest.raises(ValueError):
        validate(project, tmp_path, [dict(row, **override)])
    assert not list((project/'Assets').rglob('*.cs'))


def test_builtin_still_refuses_reserved_targets_and_guid_collision(tmp_path):
    project, row = fixture(tmp_path)
    with pytest.raises(ValueError, match='Invalid runtime support target'):
        validate(project, tmp_path, [row], {project/row['asset']})
    (project/'Assets/Other.cs.meta').write_bytes((tmp_path/'support.meta').read_bytes())
    with pytest.raises(ValueError, match='GUID already belongs'):
        validate(project, tmp_path, [row])


def test_main_thread_queue_uses_the_same_pinned_additive_contract(tmp_path):
    project, row = fixture(tmp_path)
    row.update(asset='Assets/Game/Scripts/Example/GreaMainThreadQueue.cs',
               builtin='main-thread-queue',
               after=digest(BUILTIN_SOURCES['main-thread-queue'].read_bytes()))
    files = validate(project, tmp_path, [row])
    assert files[project/row['asset']] == BUILTIN_SOURCES['main-thread-queue'].read_bytes()
    assert not (project/row['asset']).exists()
    with pytest.raises(ValueError):
        validate(project, tmp_path, [dict(row, after='0'*64)])


def test_explicit_runtime_revision_requires_before_and_keeps_metadata(tmp_path):
    project,row=fixture(tmp_path);target=project/row['asset'];row['before']=digest(b'previous reviewed source')
    with pytest.raises(ValueError,match='absent'):validate(project,tmp_path,[row])
    target.parent.mkdir(parents=True);target.write_bytes(b'previous reviewed source')
    with pytest.raises(ValueError,match='absent'):validate(project,tmp_path,[row])
    meta=Path(str(target)+'.meta');meta.write_bytes((tmp_path/'support.meta').read_bytes())
    result=validate(project,tmp_path,[row]);assert target.read_bytes()==b'previous reviewed source'
    target.write_bytes(result[target]);assert validate(project,tmp_path,[row])==result
    target.write_bytes(b'user change')
    with pytest.raises(ValueError,match='occupied'):validate(project,tmp_path,[row])
    target.write_bytes(result[target]);meta.write_text('guid: '+'a'*32+'\n')
    with pytest.raises(ValueError,match='occupied'):validate(project,tmp_path,[row])


@pytest.mark.parametrize('patch',[{'before':None},{'before':'bad'},{'before':'A'*64},{'before':'a'*64,'role':'license'}])
def test_runtime_revision_does_not_change_license_or_accept_missing_fingerprint(tmp_path,patch):
    project,row=fixture(tmp_path)
    with pytest.raises(ValueError):validate(project,tmp_path,[dict(row,**patch)])
