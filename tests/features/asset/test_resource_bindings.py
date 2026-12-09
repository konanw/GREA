import argparse
import hashlib
import json
from pathlib import Path

import pytest

from grea.features.asset import resource_bindings as rb


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value)
    return path


def fixture(tmp_path):
    project = tmp_path / 'Unity'
    asset = 'Assets/Game/Content/Prefabs/UI/Item.prefab'
    path = put(project / asset, 'source asset')
    meta = put(Path(str(path) + '.meta'), 'guid: ' + 'a' * 32 + '\n')
    asm = 'Assets/Game/Scripts/Recovered.Test/GameBase.asmdef'
    assembly = put(project / asm, json.dumps({'name': 'Recovered.Test', 'references': ['UnityEngine.UI']}))
    evidence = put(tmp_path / 'source.json', '{}')
    spec = dict(schemaVersion=1, bindings=[dict(key='UI\\Item', asset=asset, guid='a'*32, sha256=sha(path), metaSha256=sha(meta))],
                consumers=[dict(asset=asm, sha256=sha(assembly))], evidence=[dict(path=str(evidence), sha256=sha(evidence))])
    manifest = put(tmp_path / 'manifest.json', json.dumps(spec))
    args = argparse.Namespace(project=str(project), manifest=str(manifest), expected_manifest=sha(manifest), output=str(tmp_path / 'prepared'))
    return args, project, spec


def test_prepare_apply_preserves_resources_and_idempotent(tmp_path):
    args, project, spec = fixture(tmp_path)
    original = {str(p.relative_to(project)): p.read_bytes() for p in project.rglob('*') if p.is_file()}
    result = rb.prepare(args)
    assert result['bindings'] == 1 and not result['projectChanged']
    assert all((project / path).read_bytes() == data for path, data in original.items())
    plan = Path(result['report'])
    data = json.loads(plan.read_text())
    assert data['bindings'][0]['key'] == 'ui/item'
    assert data['bindings'][0]['target'] == rb.target_for('UI/Item')
    args.manifest, args.expected_manifest, args.output = str(plan), sha(plan), str(tmp_path/'applied')
    applied = rb.apply_sources(args)
    assert len(applied['changes']) == 4
    assert applied['resourceAssetsCreated'] == 0 and applied['native'] == 'not_run'
    assert (project / spec['bindings'][0]['asset']).read_bytes() == b'source asset'
    asm = json.loads((project/spec['consumers'][0]['asset']).read_text())
    assert asm['references'] == ['UnityEngine.UI', rb.NAME]
    args.output = str(tmp_path/'retry')
    assert rb.apply_sources(args)['changes'] == []
    assert not list(project.rglob('*.asset'))


def test_optional_asset_request_is_pinned_and_preserves_default_contract(tmp_path):
    args, project, spec = fixture(tmp_path)
    spec['runtimeFeatures'] = ['asset-request']
    manifest = Path(args.manifest)
    manifest.write_text(json.dumps(spec))
    args.expected_manifest = sha(manifest)
    result = rb.prepare(args)
    plan = Path(result['report'])
    data = json.loads(plan.read_text())
    assert len(data['changes']) == 5
    assert any(row['asset'] == rb.REQUEST_RUNTIME for row in data['changes'])
    args.manifest, args.expected_manifest, args.output = str(plan), sha(plan), str(tmp_path/'applied')
    assert len(rb.apply_sources(args)['changes']) == 5
    assert (project/rb.REQUEST_RUNTIME).read_bytes() == Path(rb.__file__).with_name('GreaAssetRequest.cs.txt').read_bytes()
    args.output = str(tmp_path/'retry')
    assert rb.apply_sources(args)['changes'] == []


@pytest.mark.parametrize('features', ['asset-request', ['unknown'], ['asset-request', 'asset-request'], [{}]])
def test_invalid_resource_feature_does_not_stage_files(tmp_path, features):
    args, project, spec = fixture(tmp_path)
    spec['runtimeFeatures'] = features
    manifest = Path(args.manifest)
    manifest.write_text(json.dumps(spec))
    args.expected_manifest = sha(manifest)
    with pytest.raises(ValueError):
        rb.prepare(args)
    assert not Path(args.output).exists()


@pytest.mark.parametrize('kind', ['asset', 'meta', 'evidence', 'candidate', 'consumer', 'orphan'])
def test_apply_preflight_drift_writes_nothing(tmp_path, kind):
    args, project, spec = fixture(tmp_path)
    report = rb.prepare(args)
    plan = Path(report['report'])
    if kind in ('asset', 'meta'):
        p = project / (spec['bindings'][0]['asset'] + ('.meta' if kind == 'meta' else ''))
    elif kind == 'evidence': p = Path(spec['evidence'][0]['path'])
    elif kind == 'candidate': p = plan.parent / 'candidate' / rb.RUNTIME
    elif kind == 'consumer': p = project / spec['consumers'][0]['asset']
    else: p = project / (rb.RUNTIME + '.meta')
    put(p, 'changed')
    before = {str(p):p.read_bytes() for p in project.rglob('*') if p.is_file()}
    args.manifest, args.expected_manifest, args.output = str(plan), sha(plan), str(tmp_path/'applied')
    with pytest.raises((ValueError, RuntimeError)): rb.apply_sources(args)
    assert before == {str(p):p.read_bytes() for p in project.rglob('*') if p.is_file()}


@pytest.mark.parametrize('key', ['', '../x', 'UI//Item', '/UI/Item', 'C:/Item', 'UI/./x', 'a'*1025])
def test_invalid_key(key):
    with pytest.raises(ValueError): rb.normalize_key(key)


@pytest.mark.parametrize('asset', ['Assets/Game/Content/../Scripts/x.cs', 'Assets/Game/Content//x', 'Assets/Game/Content/./x'])
def test_noncanonical_paths(tmp_path, asset):
    with pytest.raises(ValueError): rb.asset_path(tmp_path, asset, 'Assets/Game/Content/')


def test_duplicate_normalized_key(tmp_path):
    args, _, spec = fixture(tmp_path)
    spec['bindings'].append(dict(spec['bindings'][0], key='ui/item'))
    path = Path(args.manifest); path.write_text(json.dumps(spec)); args.expected_manifest = sha(path)
    with pytest.raises(ValueError): rb.prepare(args)


def test_public_commands_return_receipts_and_record_source_changes(tmp_path, capsys):
    from grea.commands.interface import run_command
    args, project, spec = fixture(tmp_path)
    def invoke(action, manifest, output):
        return run_command('asset', action, ['--project', str(project), '--manifest', str(manifest),
            '--expected-manifest', sha(manifest), '--output', str(output)])
    assert invoke('prepare-resource-bindings', Path(args.manifest), Path(args.output)) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt['result']['actualChanges'] == []
    plan = Path(receipt['result']['data']['report'])
    assert invoke('apply-resource-binding-sources', plan, tmp_path/'applied') == 0
    receipt = json.loads(capsys.readouterr().out)
    assert len(receipt['result']['actualChanges']) == 4
    assert receipt['result']['verification']['native'] == 'not_run'
    assert invoke('apply-resource-binding-sources', plan, tmp_path/'retry') == 0
    assert json.loads(capsys.readouterr().out)['result']['actualChanges'] == []


def test_public_prepare_failure_is_structured_and_does_not_write(tmp_path, capsys):
    from grea.commands.interface import run_command
    args, project, _ = fixture(tmp_path)
    code = run_command('asset', 'prepare-resource-bindings', ['--project', str(project),
        '--manifest', args.manifest, '--expected-manifest', '0'*64, '--output', args.output])
    receipt = json.loads(capsys.readouterr().out)
    assert code == 2 and receipt['exit_code'] == 2
    assert not Path(args.output).exists()
