import copy
import hashlib
from pathlib import Path
import pytest
from grea.features.asset.unity_scenes import validate_plan


def plan():
    return dict(schemaVersion=1,scenes=[dict(target='Assets/Game/Scenes/Example.unity',sourceFile='scene',sourceBundleSha256='a'*64,objects=[dict(id='1',type='GameObject',sourceSha256='b'*64),dict(id='2',type='Transform',gameObject='1',sourceSha256='c'*64)])],dependencies=[])


def test_native_scene_plan_rejects_escape_collision_and_missing_owner(tmp_path):
    assert len(validate_plan(plan(),tmp_path))==1
    for mutation in ('escape','collision','owner','hash'):
        doc=plan()
        if mutation=='escape':doc['scenes'][0]['target']='Assets/Game/Scenes/../../../escaped.unity'
        if mutation=='collision':doc['scenes'].append(copy.deepcopy(doc['scenes'][0]))
        if mutation=='owner':doc['scenes'][0]['objects'][1]['gameObject']='3'
        if mutation=='hash':doc['scenes'][0]['objects'][0]['sourceSha256']=''
        with pytest.raises(ValueError):validate_plan(doc,tmp_path)


def test_scene_dependency_is_checked_before_native_changes(tmp_path):
    p=tmp_path/'Assets/mesh.asset';p.parent.mkdir();p.write_bytes(b'original')
    doc=plan();doc['dependencies']=[dict(path='Assets/mesh.asset',sha256=hashlib.sha256(p.read_bytes()).hexdigest())]
    validate_plan(doc,tmp_path);p.write_bytes(b'mutated')
    with pytest.raises(ValueError,match='changed'):validate_plan(doc,tmp_path)


def test_native_version_reorder_does_not_accept_field_edits():
    from grea.features.asset.unity_scenes import native_version_reorder
    before=b'%YAML 1.1\nRenderTexture:\n  serializedVersion: 3\n  m_Width: 256\n'
    after=b'%YAML 1.1\nRenderTexture:\n  m_Width: 256\n  serializedVersion: 3\n'
    assert native_version_reorder(before,after)
    assert not native_version_reorder(before,after.replace(b'256',b'512'))
    assert not native_version_reorder(before,after.replace(b'Version: 3',b'Version: 4'))


def test_source_hierarchy_rejects_cycles_and_duplicate_positions():
    from grea.features.asset.unity_scenes import validate_hierarchy
    rows=[dict(id='1',type='Transform',parent='0',order=0),dict(id='2',type='RectTransform',parent='1',order=0)]
    validate_hierarchy(rows)
    for changes in ({'parent':'2'},{'parent':'0','order':0}):
        broken=copy.deepcopy(rows);broken[1].update(changes)
        with pytest.raises(ValueError):validate_hierarchy(broken)


@pytest.mark.parametrize('path',['../escape.asset','Assets/Game/Content/../../x.asset','Assets/Game/Content/x.cs','/tmp/x.asset'])
def test_data_target_rejected_before_preparation(path):
    from grea.features.asset.unity_scenes import content_target
    with pytest.raises(ValueError):content_target(path,('.asset','.physicsMaterial2D'))


def test_field_exclusions_cannot_turn_partial_recovery_into_pass(tmp_path):
    doc=plan();doc['compatibility']={'Transform':['m_LocalPosition']}
    with pytest.raises(ValueError,match='exclusions'):validate_plan(doc,tmp_path)


def test_nonempty_navmesh_is_not_silently_skipped(tmp_path):
    doc=plan();doc['scenes'][0]['objects'].append(dict(id='3',type='NavMeshSettings',sourceSha256='e'*64,data={'m_NavMeshData':{'$ref':{'asset':'source:123'}},'serializedVersion':2}))
    with pytest.raises(ValueError,match='navigation'):validate_plan(doc,tmp_path)
    doc['scenes'][0]['objects'][-1]['data']['m_NavMeshData']['$ref']=None
    validate_plan(doc,tmp_path)
