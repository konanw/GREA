import argparse,hashlib,json
from pathlib import Path
import pytest
from recovery.code.wasm.test_owner_candidates import fixture
from grea.recovery.code.wasm.owner_candidates import prepare as owners
from grea.recovery.code.wasm.owner_overlay import prepare
from grea.features.code.overlay_apply import apply


def make(tmp_path, *, meta_newline='\n'):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0]
    for pin in [spec['metadata'],spec['dump'],*spec['segments']]:pin['path']=str(tmp_path/pin['path'])
    dump=tmp_path/'dump';dump.write_text('// Image 0: Assembly-CSharp.dll - 0\n'+dump.read_text(), newline="\n");spec['dump']['sha256']=hashlib.sha256(dump.read_bytes()).hexdigest();r=owners(args(spec));report=Path(r['report']);project=tmp_path/'Unity';root=project/'Assets/Game/Scripts/Recovered.123456789abc.Main';root.mkdir(parents=True);asm=root/'Main.asmdef';asm.write_text(json.dumps(dict(name=root.name,references=[])));Path(str(asm)+'.meta').write_text('fileFormatVersion: 2\nguid: '+'a'*32+'\n', newline=meta_newline);sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();request=dict(schemaVersion=1,ownerReport=dict(path=str(report),sha256=sha(report)),assemblies={'Assembly-CSharp':dict(asset=asm.relative_to(project).as_posix(),sha256=sha(asm))},owners=[dict(typeIndex=0,methods=[0,1])]);p=tmp_path/'overlay-request.json';p.write_text(json.dumps(request));return project,root,request,p,sha


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
def test_overlay_preserves_original_assembly_methods_guid_and_native_adoption_is_separate(tmp_path, newline):
    project,root,spec,p,sha=make(tmp_path, meta_newline=newline);args=argparse.Namespace(project=str(project),manifest=str(p),expected_manifest=sha(p),output=str(tmp_path/'overlay'));result=prepare(args);assert result['methods']==2 and not result['projectChanged'];assert not(root/'Example/Node.cs').exists()
    r=apply(project,Path(result['report']));assert r['methods']==2;target=root/'Example/Node.cs';meta=Path(str(target)+'.meta');before=meta.read_bytes()
    args.output=str(tmp_path/'overlay2');result=prepare(args);overlay=json.loads(Path(result['report']).read_text());assert not overlay['scripts'][0]['create'];assert overlay['scripts'][0]['before']==sha(target);apply(project,Path(result['report']));assert meta.read_bytes()==before


def test_wrong_method_owner_and_modified_generated_candidate_are_rejected(tmp_path):
    project,root,spec,p,sha=make(tmp_path);spec['owners'][0]['methods']=[999];p.write_text(json.dumps(spec))
    with pytest.raises(ValueError,match='matched original owner'):prepare(argparse.Namespace(project=str(project),manifest=str(p),expected_manifest=sha(p),output=str(tmp_path/'bad')))
    assert not(root/'Example/Node.cs').exists()


def test_declaration_companion_has_no_method_credit_and_source_type_cannot_be_changed(tmp_path):
    project,root,spec,p,sha=make(tmp_path);spec['owners'][0]['methods']=[];p.write_text(json.dumps(spec));r=prepare(argparse.Namespace(project=str(project),manifest=str(p),expected_manifest=sha(p),output=str(tmp_path/'overlay')));assert r['methods']==0
    op=Path(r['report']);data=json.loads(op.read_text());data['companions'][0]['sourceTypes'][0]['type']='Wrong';op.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='original source type'):apply(project,op)
    assert not(root/'Example/Node.cs').exists()
