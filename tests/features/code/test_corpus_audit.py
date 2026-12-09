"""Pinned candidate-corpus audit: accounting, failure groups, pins and Roslyn syntax."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from grea.kernel.errors import DevelopmentError
from grea.features.code.corpus_audit import audit

SDK = Path("/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk")
VALID = "namespace Game { public class Node { public int Value() { return 1; } } }\n"
BROKEN = "namespace Game { public class Broken { public int Value( { return 1; } }\n"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def corpus(tmp_path, *, owners=None, methods=None, extra=None, broken=BROKEN):
    root = tmp_path / 'corpus'
    (root / 'Candidates').mkdir(parents=True)
    (root / 'Candidates/Node.cs').write_text(VALID)
    (root / 'Candidates/Broken.cs').write_text(broken)
    report = tmp_path / 'owner-candidates.json'
    report.write_text(json.dumps(dict(blockedMethods=[dict(metadataMethodIndex=3, attempts=[], reason='Unsupported state field type')])))
    if owners is None:
        owners = [dict(typeIndex=0, type='Game.Node', target=dict(path='Candidates/Node.cs', sha256=sha(root / 'Candidates/Node.cs'))),
                  dict(typeIndex=1, type='Game.Broken', target=dict(path='Candidates/Broken.cs', sha256=sha(root / 'Candidates/Broken.cs'))),
                  dict(typeIndex=2, type='Game.Unrendered', target=None)]
    if methods is None:
        methods = [dict(metadataMethodIndex=0, status='matched_nonempty', target=owners[0]['target']),
                   dict(metadataMethodIndex=1, status='matched_original_noop', target=owners[0]['target']),
                   dict(metadataMethodIndex=2, status='unrestored_body', target=owners[1]['target'],
                        failure=[dict(pattern='typed-state', reason='Scalar state pattern does not use locals'),
                                 dict(pattern='typed-object-ir', reason='State IR call target is not uniquely bound to source metadata')]),
                   dict(metadataMethodIndex=3, status='unrestored_body', target=None, failure=[], generationReport=str(report)),
                   dict(metadataMethodIndex=4, status='abstract_declaration', target=owners[0]['target'])]
    for name, rows in (('owners.jsonl', owners), ('methods.jsonl', methods)):
        (tmp_path / name).write_text(''.join(json.dumps(r) + '\n' for r in rows))
    spec = dict(schemaVersion=1, corpusRoot='corpus',
                owners=dict(path='owners.jsonl', sha256=sha(tmp_path / 'owners.jsonl')),
                methods=dict(path='methods.jsonl', sha256=sha(tmp_path / 'methods.jsonl')), **(extra or {}))
    manifest = tmp_path / 'request.json'
    manifest.write_text(json.dumps(spec))
    return SimpleNamespace(manifest=str(manifest), expected_manifest=sha(manifest), output=str(tmp_path / 'audit'))


@pytest.fixture
def fake_roslyn(monkeypatch):
    calls = []

    def run(base, mode, assemblies, toolchain):
        calls.append(dict(base=base, mode=mode, assemblies=assemblies))
        files = []
        for source in assemblies[0]['sources']:
            broken = source.endswith('Broken.cs')
            files.append(dict(path=source, types=[dict(name='T', kind='ClassDeclaration', nested=False, line=1)],
                              diagnostics=[dict(code='CS1001')] if broken else []))
        return dict(files=files, semanticCompilation='not_run', semanticDiagnostics=[]), dict(dotnet='fake')

    monkeypatch.setattr('grea.development.csharp._resolve_toolchain', lambda: dict(dotnet='fake'))
    monkeypatch.setattr('grea.development.csharp._run_semantic', run)
    return calls


def test_audit_accounts_statuses_rates_and_ranked_failure_groups(tmp_path, fake_roslyn):
    args = corpus(tmp_path)
    result = audit(args)
    out = Path(args.output)
    assert fake_roslyn[0]['mode'] == 'syntax-audit'
    assert [Path(s).name for s in fake_roslyn[0]['assemblies'][0]['sources']] == ['Broken.cs', 'Node.cs']
    assert result['files'] == 2 and result['sourceTypes'] == 3 and result['sourceMethods'] == 5
    assert result['statuses'] == {'matched_nonempty': 1, 'matched_original_noop': 1, 'unrestored_body': 2, 'abstract_declaration': 1}
    assert result['statusesWithCandidate'] == {'matched_nonempty': 1, 'matched_original_noop': 1, 'unrestored_body': 1, 'abstract_declaration': 1}
    assert result['rates']['denominatorConcreteMethods'] == 4
    assert result['rates']['nonemptyRecognized'] == 0.25 and result['rates']['includingOriginalNoops'] == 0.5
    assert result['syntaxErrorFiles'] == 1 and result['syntaxErrors'] == {'CS1001': 1}
    assert result['native'] == 'not_run' and result['projectChanged'] is False
    groups = json.loads((out / 'gap-groups.json').read_text())
    # typed-object-ir is the primary reason; an empty attempt list falls back to the precondition in the batch report.
    assert {g['reason']: g['methods'] for g in groups['primary']} == {
        'State IR call target is not uniquely bound to source metadata': [2], 'Unsupported state field type': [3]}
    assert len(groups['allAttempts']) == 3
    assert json.loads((out / 'request.json').read_text())['corpusRoot'] == 'corpus'
    assert json.loads((out / 'audit.json').read_text())['report'] == str(out / 'audit.json')


def test_audit_rejects_changed_pins_duplicates_escapes_and_reused_output(tmp_path, fake_roslyn):
    args = corpus(tmp_path / 'tamper')
    (tmp_path / 'tamper/corpus/Candidates/Node.cs').write_text(VALID + '// edited\n')
    with pytest.raises(ValueError, match='fingerprint'):
        audit(args)
    args = corpus(tmp_path / 'dup', owners=[dict(typeIndex=0, target=None), dict(typeIndex=0, target=None)], methods=[])
    with pytest.raises(ValueError, match='Duplicate corpus source identities'):
        audit(args)
    outside = tmp_path / 'escape/outside.cs'
    outside.parent.mkdir(parents=True)
    outside.write_text(VALID)
    args = corpus(tmp_path / 'escape', owners=[dict(typeIndex=0, target=dict(path='../outside.cs', sha256=sha(outside)))], methods=[])
    with pytest.raises(ValueError, match='outside corpus'):
        audit(args)
    args = corpus(tmp_path / 'keys', extra=dict(adopt=True))
    with pytest.raises(ValueError, match='Explicit corpus audit inputs'):
        audit(args)
    args = corpus(tmp_path / 'reuse')
    Path(args.output).mkdir()
    with pytest.raises(DevelopmentError):
        audit(args)
    assert not fake_roslyn


def test_audit_without_concrete_methods_reports_no_rates(tmp_path, fake_roslyn):
    args = corpus(tmp_path, methods=[dict(metadataMethodIndex=0, status='abstract_declaration', target=None)])
    rates = audit(args)['rates']
    assert rates['denominatorConcreteMethods'] == 0 and rates['nonemptyRecognized'] is None


def add_graph(args,graph):
    manifest=Path(args.manifest);spec=json.loads(manifest.read_text());p=manifest.parent/spec['owners']['path']
    owners=[json.loads(line)for line in p.read_text().splitlines()]
    for row in owners:row['assembly']='First'if row['typeIndex']==0 else 'Second'
    p.write_text(''.join(json.dumps(r)+'\n'for r in owners));spec['owners']['sha256']=sha(p);spec['assemblyGraph']=graph
    manifest.write_text(json.dumps(spec));args.expected_manifest=sha(manifest);return args


@pytest.mark.parametrize('graph',[
    [dict(name='First',projectReferences=[])],
    [dict(name='First',projectReferences=['Second']),dict(name='Second',projectReferences=['First'])],
    [dict(name='First',projectReferences=[]),dict(name='Second',projectReferences=['Missing'])],
    [dict(name='First',projectReferences=[]),dict(name='First',projectReferences=[])],
])
def test_assembly_graph_rejects_missing_owners_cycles_and_unknown_dependencies(tmp_path,fake_roslyn,graph):
    with pytest.raises(ValueError):audit(add_graph(corpus(tmp_path),graph))
    assert not fake_roslyn


def test_native_assembly_audit_preserves_same_named_types_in_different_assemblies(tmp_path,monkeypatch):
    if not(SDK/'dotnet').is_file():pytest.skip('Unity .NET SDK unavailable')
    from grea.development import csharp
    resolve=csharp._resolve_toolchain
    monkeypatch.setattr(csharp,'_resolve_toolchain',lambda:resolve(dict(dotnet=str(SDK/'dotnet'),sdkRoot=sorted((SDK/'sdk').glob('*'))[-1])))
    refs=sorted((SDK/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*/*.dll'))
    if not refs:pytest.skip('SDK reference assemblies unavailable')
    args=corpus(tmp_path,broken='public class Node : System.Exception { public int Value() { return 2; } }',methods=[])
    p=tmp_path/'corpus/Candidates/Node.cs';p.write_text('public class Node { public int Value() { return 1; } }')
    owners=tmp_path/'owners.jsonl';rows=[json.loads(line)for line in owners.read_text().splitlines()];rows[0]['target']['sha256']=sha(p)
    owners.write_text(''.join(json.dumps(r)+'\n'for r in rows));manifest=Path(args.manifest);spec=json.loads(manifest.read_text());spec['owners']['sha256']=sha(owners);spec['references']=[dict(path=str(p),sha256=sha(p))for p in refs];manifest.write_text(json.dumps(spec))
    add_graph(args,[dict(name='First',projectReferences=[]),dict(name='Second',projectReferences=['First'])])
    result=audit(args)
    assert result['semanticCompilation']=='original_assemblies'and result['semanticErrors']=={}and result['files']==2
    assert [r['name']for r in result['assemblies']]==['First','Second']
    assert all(r['compilation']=='emitted_in_memory'and r['emittedSha256']for r in result['assemblies'])


def add_support(args, path, **extra):
    manifest = Path(args.manifest)
    spec = json.loads(manifest.read_text())
    spec.update(supportSources=[dict(path=str(path), sha256=sha(path))], **extra)
    manifest.write_text(json.dumps(spec))
    args.expected_manifest = sha(manifest)
    return args


def test_support_source_is_pinned_and_does_not_inflate_recovery_counts(tmp_path, fake_roslyn):
    args = corpus(tmp_path)
    support = tmp_path / 'corpus/Candidates/Support.cs'
    support.write_text('public class Support {}')
    result = audit(add_support(args, support))
    assert result['files'] == 3 and result['candidateFiles'] == 2 and result['supportFiles'] == 1
    assert result['sourceTypes'] == 3 and result['sourceMethods'] == 5
    assert str(support) in fake_roslyn[0]['assemblies'][0]['sources']


@pytest.mark.parametrize('kind', ['tamper', 'escape', 'duplicate', 'repeat'])
def test_support_source_rejects_changed_outside_or_duplicate_inputs(tmp_path, fake_roslyn, kind):
    args = corpus(tmp_path)
    support = tmp_path / ('outside.cs' if kind == 'escape' else 'corpus/Candidates/Support.cs')
    support.write_text('public class Support {}')
    if kind == 'duplicate':
        support = tmp_path / 'corpus/Candidates/Node.cs'
    add_support(args, support)
    if kind == 'tamper':
        support.write_text('public class Changed {}')
    if kind == 'repeat':
        manifest = Path(args.manifest)
        spec = json.loads(manifest.read_text())
        spec['supportSources'] *= 2
        manifest.write_text(json.dumps(spec))
        args.expected_manifest = sha(manifest)
    with pytest.raises(ValueError):
        audit(args)
    assert not fake_roslyn


def test_native_semantic_audit_includes_throwing_gap_support(tmp_path, monkeypatch):
    if not (SDK / 'dotnet').is_file() or not sorted((SDK / 'sdk').glob('*')):
        pytest.skip('Unity .NET SDK toolchain is unavailable')
    from grea.development import csharp
    resolve = csharp._resolve_toolchain
    monkeypatch.setattr(csharp, '_resolve_toolchain', lambda: resolve({'dotnet': str(SDK / 'dotnet'), 'sdkRoot': sorted((SDK / 'sdk').glob('*'))[-1]}))
    refs = sorted((SDK / 'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*/*.dll'))
    if not refs:
        pytest.skip('SDK reference assemblies unavailable')
    from grea.recovery.code.wasm.wasm_state_ir import lower, _lower
    integer = dict(identity='int', storage='int', type='int')
    empty = dict(identity='void', storage='void', type='void')
    members = []
    for setter in (False, True):
        target = dict(metadataMethodIndex=7, owner='Partial', name='set_Item' if setter else 'get_Item',
                      static=False, parameters=[integer]*(3 if setter else 2), result=empty if setter else integer,
                      evidence={}, receiverIdentity='owner', propertyKind='set' if setter else 'get',
                      propertyName='Item', propertyIndexParameters=2, methodInfoUnused=True)
        body = bytes.fromhex('00200041014102'+('4103' if setter else '')+'410010070b')
        generated = lower(body, {}, [], empty if setter else integer, object_abi=True, calls={('direct',7,0):target})['source']
        members.append(('public void Write()' if setter else 'public int Read()')+' { '+generated+' }')
    for abi, kind in ((127,'int'),(126,'ulong'),(125,'float'),(124,'double')):
        body = bytes([1,1,abi])+bytes.fromhex('10072102034020021a1007210241000d000b20020b')
        generated = _lower(body, {}, [], dict(identity=kind, storage=kind, type=kind), general=True,
                           object_abi=True, diagnostic=True, partial=True,
                           function_signature=lambda _: dict(params=[], results=[abi]))['source']
        members.append('public '+kind+' Gap'+str(abi)+'() { '+generated+' }')
    source = 'public class Partial { public int this[int a, int b] { get => a+b; set {} } '+ '\n'.join(members)+' }'
    args = corpus(tmp_path, broken=source)
    support = tmp_path / 'corpus/Candidates/GreaGap.cs'
    support.write_bytes((Path(csharp.__file__).parents[1] / 'recovery/targets/unity_source/GreaGap.cs').read_bytes())
    add_support(args, support, references=[dict(path=str(p), sha256=sha(p)) for p in refs])
    result = audit(args)
    assert result['semanticCompilation'] == 'aggregate_candidate'
    assert result['semanticErrors'] == {} and result['syntaxErrors'] == {}


def test_native_roslyn_syntax_audit_counts_broken_files(tmp_path, monkeypatch):
    if not (SDK / 'dotnet').is_file() or not sorted((SDK / 'sdk').glob('*')):
        pytest.skip('Unity .NET SDK toolchain is unavailable')
    from grea.development import csharp
    resolve = csharp._resolve_toolchain
    sdk_root = sorted((SDK / 'sdk').glob('*'))[-1]
    monkeypatch.setattr(csharp, '_resolve_toolchain', lambda: resolve({'dotnet': str(SDK / 'dotnet'), 'sdkRoot': sdk_root}))
    result = audit(corpus(tmp_path))
    assert result['files'] == 2 and result['syntaxErrorFiles'] == 1
    assert result['typeKinds'].get('ClassDeclaration') == 2
    assert result['semanticCompilation'] == 'not_run' and result['semanticErrors'] == {}
