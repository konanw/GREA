import hashlib
import json
import os

import pytest

from grea.recovery.code.js.unity_refactor import export


def frozen_candidate(root, binding_inventory=None):
    script = b'function check(){return true;}'
    source_id = hashlib.sha256(script).hexdigest()
    draft = 'SourceRecovery/CSharp/game/Check.cs'
    source_path = 'SourceRecovery/Code/Source/game.js'
    report = 'Analysis/Code/Drafts/game.json'
    document = lambda value: json.dumps(value).encode()
    files = {
        'ProjectSettings/ProjectVersion.txt': b'm_EditorVersion: 6000.6.2f1\n',
        'Assets/Game/Content/Config/Rules.json': b'{}',
        'Assets/Game/Content/Config/Rules.json.meta': b'fileFormatVersion: 2\nguid: 0123456789abcdef0123456789abcdef\n',
        'Assets/Game/Scripts/SourcePackage/Startup.cs': b'class Startup {}',
        'Analysis/Launch/entry.json': b'{}',
        source_path: script,
        draft: b'class Check {}',
        'Analysis/Code/code-index.json': document({'modules': []}),
        'Analysis/Code/package-csharp-drafts.json': document({'sources': [{
            'reportPath': report, 'source': {'sha256': source_id},
            'sourceMembers': ['game.js'], 'coverage': {'functionsMapped': 1}}]}),
        report: document({'sourcePath': source_path, 'functions': [{
            'methodId': 'function@0', 'sourceBytes': {'start': 0, 'end': len(script)},
            'sourceSha256': source_id, 'sourceName': 'check', 'targetPath': draft}]})
    }
    if binding_inventory is not None:
        files['Analysis/Code/component-code-bindings.json'] = document(binding_inventory)
    for rel, raw in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    manifest = document({'targetProfile': 'unity-6000.6', 'codeDrafts': {'sources': 1}, 'files': [
        {'path': rel, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()} for rel, raw in files.items()]})
    (root / 'manifest.json').write_bytes(manifest)
    return hashlib.sha256(manifest).hexdigest(), files


def test_runtime_and_complete_agent_inputs_are_separate(tmp_path):
    source, output = tmp_path / 'package', tmp_path / 'handoff'
    identity, files = frozen_candidate(source)
    result = export(source, identity, output, 'verify compiled source isolation')
    assert result['verificationPurpose'] == 'verify compiled source isolation'
    assert result['unityProject'] == str(output / 'Unity')
    assert result['functions'] == 1
    assert result['nativeAdoption'] == 'not_verified' and result['runtimeCallersVerified'] is None
    assert result['sourceBindingInventory']['sourceComponents'] is None
    for name, raw in files.items():
        copies = [tree / name for tree in (output / 'Unity', output / 'AgentSource') if (tree / name).is_file()]
        assert len(copies) == 1 and copies[0].read_bytes() == raw
    assert (output / 'Unity/Assets/Game/Content/Config/Rules.json.meta').is_file()
    assert not list((output / 'Unity').rglob('Startup.cs'))


def test_corrupt_call_evidence_aborts_without_publishing(tmp_path):
    source, output = tmp_path / 'package', tmp_path / 'handoff'
    identity, _ = frozen_candidate(source)
    (source / 'Analysis/Launch/entry.json').write_bytes(b'modified')
    with pytest.raises(ValueError, match='differs'):
        export(source, identity, output, 'verify source identity')
    assert not output.exists()


@pytest.mark.parametrize('inventory,expected', [
    ({'inventoryAvailable': False, 'componentCount': None, 'bindings': [], 'unmatched': []}, (None, None, None)),
    ({'inventoryAvailable': True, 'componentCount': 0, 'bindings': [], 'unmatched': []}, (0, 0, 0)),
    ({'bindings': [{}]}, (None, 1, None)),
])
def test_export_distinguishes_known_binding_counts_from_missing_evidence(tmp_path, inventory, expected):
    source = tmp_path / 'package'
    identity, _ = frozen_candidate(source, inventory)
    result = export(source, identity, tmp_path / 'handoff', 'verify binding coverage')
    counts = result['sourceBindingInventory']
    assert (counts['sourceComponents'], counts['exactSourceBindings'], counts['unmatchedSourceBindings']) == expected


def test_unity_component_uses_importable_namespace(tmp_path):
    from grea.recovery.code.js.unity_refactor import write_views

    declaration = dict(name='Panel', codeModule='Daily/Tab', sourceId='panel',
                       sourceEvidence='panel.js', sha256='source')
    bindings = dict(fields=[dict(name='title', type='cc.Node')], behaviors=[])
    view, = write_views(tmp_path, [declaration], [bindings])
    script = (tmp_path / view['target']).read_text()
    assert 'namespace Game.Presentation.Daily.Tab\n' in script
    assert 'class PanelViewBindings : MonoBehaviour' in script


def test_playable_mode_keeps_scene_code_meta_and_bundled_service(tmp_path):
    source, runtime, output = (tmp_path / name for name in ('package', 'runtime', 'handoff'))
    identity, original = frozen_candidate(source)
    files = {'ProjectSettings/ProjectVersion.txt': b'm_EditorVersion: 6000.6.2f1\n',
             'ProjectSettings/EditorBuildSettings.asset': b'  m_Scenes:\n  - enabled: 1\n    path: Assets/Main.unity\n    guid: abcd\n',
             'Packages/manifest.json': b'{"dependencies":{}}',
             'Assets/Main.unity': b'saved scene', 'Assets/Main.unity.meta': b'guid: abcd',
             'Assets/Game.cs': b'class Game {}', 'Assets/StreamingAssets/service': b'payload',
             'Library/temporary-file': b'not part of the editable client'}
    for name, data in files.items():
        path = runtime / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (runtime / 'Assets/Empty').mkdir()
    (runtime / 'Assets/StreamingAssets/service').chmod(0o755)
    report = export(source, identity, output, 'verify playable export', runtime_project=runtime)
    assert report['mode'] == 'adopted_runtime'
    assert report['enabledScenes'] == ['Assets/Main.unity']
    if os.name == 'posix':
        assert (output / 'Unity/Assets/StreamingAssets/service').stat().st_mode & 0o111
    assert (output / 'Unity/Assets/Empty').is_dir()
    assert not (output / 'Unity/Library').exists()
    assert {p.relative_to(output / 'Unity').as_posix():p.read_bytes()
            for p in (output / 'Unity').rglob('*') if p.is_file()} == {
                k:v for k,v in files.items() if not k.startswith('Library/')}
    assert all((output / 'AgentSource' / path).read_bytes() == data for path, data in original.items())
    (runtime / 'Assets/Main.unity').unlink()
    with pytest.raises(ValueError, match='build scene'):
        export(source, identity, tmp_path / 'bad', 'verify missing scene', runtime_project=runtime)
    assert not (tmp_path / 'bad').exists()


@pytest.mark.parametrize('defect', ['duplicate_source', 'missing_indexed_method'])
def test_unclosed_source_inventory_is_not_published(tmp_path, defect):
    root = tmp_path / 'input'
    frozen_candidate(root)
    path = 'Analysis/Code/package-csharp-drafts.json'
    summary = json.loads((root / path).read_bytes())
    source = summary['sources'][0]
    if defect == 'duplicate_source':
        summary['sources'].append(source)
    else:
        source['coverage'].update(indexedMethodsInSource=2, indexedMethodFunctionsEmitted=0)
    raw = json.dumps(summary).encode()
    (root / path).write_bytes(raw)
    manifest = json.loads((root / 'manifest.json').read_bytes())
    next(row for row in manifest['files'] if row['path'] == path).update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    manifest_raw = json.dumps(manifest).encode()
    (root / 'manifest.json').write_bytes(manifest_raw)
    with pytest.raises(ValueError, match='Duplicate frozen source|method coverage differs'):
        export(root, hashlib.sha256(manifest_raw).hexdigest(), tmp_path / 'out', 'verify inventory')
    assert not (tmp_path / 'out').exists()
