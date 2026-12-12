import argparse
import hashlib
import json
from pathlib import Path
import pytest
from grea.features.asset import resource_backend as rb


def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def put(p, value):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(value, newline="\n"); return p


def fixture(tmp_path):
    project=tmp_path/'Unity';asset='Assets/Game/Content/Images/Stone.png'
    path=put(project/asset,'source-image');meta=put(Path(str(path)+'.meta'),'guid: '+'a'*32+'\n')
    manifest=put(project/'Packages/manifest.json',json.dumps({'dependencies':{rb.PACKAGE:rb.SOURCE}}))
    lock=put(project/'Packages/packages-lock.json',json.dumps({'dependencies':{rb.PACKAGE:{'source':'git','version':rb.SOURCE,'hash':rb.REVISION}}}))
    binding=project/rb.BINDING_RUNTIME
    binding.parent.mkdir(parents=True,exist_ok=True)
    binding.write_bytes(Path(rb.__file__).with_name('GreaAssetBinding.cs.txt').read_bytes())
    assembly=put(project/rb.BINDING_ASSEMBLY,json.dumps({'name':'Grea.ResourceBindings','references':[],'autoReferenced':False}))
    evidence=put(tmp_path/'evidence.json','{}')
    spec=dict(schemaVersion=1,provider='yooasset-3.0.6',packageName='Recovered',dependencies={'manifest.json':sha(manifest),'packages-lock.json':sha(lock)},
              prerequisites={rb.BINDING_RUNTIME:sha(binding),rb.BINDING_ASSEMBLY:sha(assembly)},evidence=[dict(path=str(evidence),sha256=sha(evidence))],
              bindings=[dict(key='Textures\\Stone',asset=asset,guid='a'*32,sha256=sha(path),metaSha256=sha(meta))])
    source=put(tmp_path/'source.json',json.dumps(spec));args=argparse.Namespace(project=str(project),manifest=str(source),expected_manifest=sha(source),output=str(tmp_path/'prepared'))
    return args,project,spec


def test_prepare_stage_and_reapply_preserves_assets(tmp_path):
    args,project,spec=fixture(tmp_path);before={str(p.relative_to(project)):p.read_bytes()for p in project.rglob('*')if p.is_file()}
    result=rb.prepare(args);assert not result['projectChanged'];assert before=={str(p.relative_to(project)):p.read_bytes()for p in project.rglob('*')if p.is_file()}
    plan=Path(result['report']);assert json.loads(plan.read_text())['bindings'][0]['key']=='textures/stone'
    args.manifest=str(plan);args.expected_manifest=sha(plan);args.output=str(tmp_path/'applied');result=rb.apply(args)
    assert len(result['changes'])==3 and result['sourceMethodsRecovered']==0 and not result['businessProviderSwitched']
    assert all((project/p).read_bytes()==v for p,v in before.items())
    args.output=str(tmp_path/'retry');assert rb.apply(args)['changes']==[]
    assert not list(project.rglob('*.asset'))


@pytest.mark.parametrize('kind',['package','asset','meta','evidence','prerequisite','candidate','orphan','occupied'])
def test_drift_fails_before_any_writes(tmp_path,kind):
    args,project,spec=fixture(tmp_path);plan=Path(rb.prepare(args)['report']);data=json.loads(plan.read_text())
    targets={'package':project/'Packages/manifest.json','asset':project/spec['bindings'][0]['asset'],'meta':Path(str(project/spec['bindings'][0]['asset'])+'.meta'),
             'evidence':Path(spec['evidence'][0]['path']),'prerequisite':project/rb.BINDING_RUNTIME,'candidate':plan.parent/'candidate'/rb.RUNTIME,
             'orphan':Path(str(project/rb.CATALOG)+'.meta'),'occupied':project/rb.CATALOG}
    put(targets[kind],'drift')
    args.manifest=str(plan);args.expected_manifest=sha(plan);args.output=str(tmp_path/'apply')
    with pytest.raises((ValueError,RuntimeError)):rb.apply(args)
    assert not (project/rb.RUNTIME).exists();assert not Path(args.output).exists()


@pytest.mark.parametrize('kind',['duplicate','traversal','wrong-guid','wrong-revision','wrong-version','bad-name','missing-evidence'])
def test_invalid_contract_rejected(tmp_path,kind):
    args,project,spec=fixture(tmp_path)
    if kind=='duplicate':spec['bindings'].append(dict(spec['bindings'][0],key='textures/stone'))
    if kind=='traversal':spec['bindings'][0]['asset']='Assets/Game/Content/../outside.png'
    if kind=='wrong-guid':spec['bindings'][0]['guid']='b'*32
    if kind=='wrong-version':spec['provider']='yooasset-3.0.5'
    if kind=='bad-name':spec['packageName']='../bad'
    if kind=='missing-evidence':spec['evidence']=[]
    if kind=='wrong-revision':
        path=project/'Packages/packages-lock.json';v=json.loads(path.read_text());v['dependencies'][rb.PACKAGE]['hash']='0'*40;path.write_text(json.dumps(v));spec['dependencies']['packages-lock.json']=sha(path)
    Path(args.manifest).write_text(json.dumps(spec));args.expected_manifest=sha(Path(args.manifest))
    with pytest.raises(ValueError):rb.prepare(args)
    assert not Path(args.output).exists()


def test_public_commands_receipts_and_failure(tmp_path,capsys):
    from grea.commands.interface import run_command
    args,project,_=fixture(tmp_path)
    def invoke(action,manifest,output,expected=None):
        return run_command('asset',action,['--project',str(project),'--manifest',str(manifest),'--expected-manifest',expected or sha(manifest),'--output',str(output)])
    assert invoke('prepare-resource-backend',Path(args.manifest),Path(args.output))==0
    receipt=json.loads(capsys.readouterr().out);assert receipt['result']['actualChanges']==[]
    plan=Path(receipt['result']['data']['report']);assert invoke('apply-resource-backend',plan,tmp_path/'apply')==0
    receipt=json.loads(capsys.readouterr().out);assert len(receipt['result']['actualChanges'])==3
    assert receipt['result']['verification']['native']=='not_run'
    assert invoke('apply-resource-backend',plan,tmp_path/'retry')==0
    assert json.loads(capsys.readouterr().out)['result']['actualChanges']==[]
    assert invoke('prepare-resource-backend',Path(args.manifest),tmp_path/'bad','0'*64)==2
    assert json.loads(capsys.readouterr().out)['exit_code']==2
    assert not(tmp_path/'bad').exists()


def test_catalog_revision_preserves_metadata_and_requires_before_pin(tmp_path):
    args,project,spec=fixture(tmp_path);plan=Path(rb.prepare(args)['report']);args.manifest=str(plan);args.expected_manifest=sha(plan);args.output=str(tmp_path/'first');rb.apply(args)
    meta=put(Path(str(project/rb.CATALOG)+'.meta'),'guid: '+'b'*32+'\n');original=(project/rb.CATALOG).read_bytes()
    spec['bindings'][0]['key']='Other/Key';source=put(tmp_path/'revision.json',json.dumps(spec));args.manifest=str(source);args.expected_manifest=sha(source);args.output=str(tmp_path/'revision')
    with pytest.raises(ValueError,match='occupied'):rb.prepare(args)
    spec['sourceRevisions']={rb.CATALOG:dict(sha256=sha(project/rb.CATALOG),metaSha256=sha(meta))};source.write_text(json.dumps(spec));args.expected_manifest=sha(source)
    plan=Path(rb.prepare(args)['report']);args.manifest=str(plan);args.expected_manifest=sha(plan);args.output=str(tmp_path/'second');result=rb.apply(args)
    assert len(result['changes'])==1 and result['changes'][0]['asset']==rb.CATALOG
    assert (project/rb.CATALOG).read_bytes()!=original and meta.read_text()=='guid: '+'b'*32+'\n'
    args.output=str(tmp_path/'second-retry');assert rb.apply(args)['changes']==[]


@pytest.mark.parametrize('revisions',[{'Assets/Game/Scripts/Services/Resources/GreaAssetBinding.cs':{}},{rb.CATALOG:{}},{rb.CATALOG:{'sha256':'0'*64,'metaSha256':'x'}}])
def test_revision_must_name_catalog_and_pin_code_and_metadata(tmp_path,revisions):
    args,project,spec=fixture(tmp_path);spec['sourceRevisions']=revisions;Path(args.manifest).write_text(json.dumps(spec));args.expected_manifest=sha(Path(args.manifest))
    with pytest.raises(ValueError):rb.prepare(args)
    assert not Path(args.output).exists()
