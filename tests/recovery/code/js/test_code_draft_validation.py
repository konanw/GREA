import json
import pytest
from grea.recovery.code.js.code_draft_audit import audit
from grea.recovery.code.js.code_draft_validation import prepare
from grea.recovery.io import sha
from grea.recovery.sources.compiled import ParseError
from recovery.code.js.test_code_draft_audit import candidate_request


def inputs(tmp_path):
    candidate,request=candidate_request(tmp_path)
    audit(request,sha(request.read_bytes()),tmp_path/'audit')
    report=tmp_path/'audit/draft-audit.json'
    template=tmp_path/'template'
    (template/'ProjectSettings').mkdir(parents=True)
    (template/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.7.1f1\n')
    (template/'Packages').mkdir()
    (template/'Packages/manifest.json').write_text('{"dependencies":{}}')
    return candidate,report,template


def test_stages_every_pinned_source_in_new_unity_project_without_adopting(tmp_path):
    candidate,report,template=inputs(tmp_path)
    before={str(f):f.read_bytes() for f in template.rglob('*') if f.is_file()}
    result=prepare(report,sha(report.read_bytes()),template,tmp_path/'probe')
    receipt=json.loads((tmp_path/'probe/validation-project.json').read_text())
    assert result['mainProjectModified'] is False and result['native']=='not_run'
    assert receipt['adoptedMethods']==0
    assert result['csharpSourceFiles']==len(list(candidate.rglob('*.cs')))
    root=tmp_path/'probe/UnityProject'
    for row in receipt['sources']:
        assert sha((root/row['targetPath']).read_bytes())==row['sourceSha256']
    assert len(list(root.rglob('*.cs')))==result['csharpSourceFiles']+1
    assert before=={str(f):f.read_bytes() for f in template.rglob('*') if f.is_file()}
    assert not (template/'Assets').exists()


def test_dynamic_binder_is_scoped_and_keeps_all_sources_and_template_settings(tmp_path):
    candidate,report,template=inputs(tmp_path)
    result=prepare(report,sha(report.read_bytes()),template,tmp_path/'probe',dynamic_binder=True,assembly_references=['Unity.ugui'])
    root=tmp_path/'probe/UnityProject'
    assembly=root/'Assets/Game/Scripts/Domain/RecoveredCandidates'
    assert json.loads((assembly/'Grea.Recovery.Candidates.asmdef').read_text())==dict(name='Grea.Recovery.Candidates',references=['Unity.ugui'],autoReferenced=True)
    assert (assembly/'csc.rsp').read_text()=='-r:Microsoft.CSharp.dll\n'
    assert not (root/'Assets/csc.rsp').exists()
    assert not list(root.rglob('*.dll'))
    assert (root/'ProjectSettings/ProjectVersion.txt').read_bytes()==(template/'ProjectSettings/ProjectVersion.txt').read_bytes()
    assert len(list(assembly.rglob('*.cs')))==result['csharpSourceFiles']==len(list(candidate.rglob('*.cs')))


@pytest.mark.parametrize('enabled,references',[(False,['Unity.ugui']),(True,['X','X']),(True,['../X']),(True,['Grea.Recovery.Candidates'])])
def test_invalid_scoped_reference_contract_fails_before_output(tmp_path,enabled,references):
    candidate,report,template=inputs(tmp_path)
    with pytest.raises(ParseError):
        prepare(report,sha(report.read_bytes()),template,tmp_path/'probe',dynamic_binder=enabled,assembly_references=references)
    assert not (tmp_path/'probe').exists()


@pytest.mark.parametrize('failure',['audit','source','coverage','local_package','unsafe_identity'])
def test_rejects_drift_or_incomplete_scope_before_creating_project(tmp_path,failure):
    candidate,report,template=inputs(tmp_path)
    data=json.loads(report.read_text())
    if failure=='source':
        path=next(candidate.rglob('*.cs'));path.write_text(path.read_text()+'// modified')
    if failure=='coverage':data['totals']['csharpFiles']+=1
    if failure=='unsafe_identity':data['sources'][0]['sourceSha256']='../../escape'
    if failure=='local_package':(template/'Packages/manifest.json').write_text('{"dependencies":{"local":"file:../other"}}')
    report.write_text(json.dumps(data));expected='0'*64 if failure=='audit' else sha(report.read_bytes())
    with pytest.raises(ParseError):prepare(report,expected,template,tmp_path/'probe')
    assert not (tmp_path/'probe').exists()
