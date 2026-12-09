"""Resource selection preserves its parent and enforces a real compiler boundary."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from grea.development.implementation import identity
from grea.development.intake_binding_spec import generate
from grea.development.intake_consumer_selection import ROOT, select
from grea.kernel.candidate_snapshot import snapshot, verify
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import write_json
from grea.kernel.output_limits import digest_file
from .test_intake import _write_asset
from .test_intake_binding_spec import BindingSpecTests as _BindingSpecFixture


class ConsumerSelectionTests(unittest.TestCase):
    def fixture(self, root):
        f, export, mapping = _BindingSpecFixture().setup_export(root)
        incoming = Path(export['candidate'])
        for path, code, asset_guid in (
            ('Assets/Editor/Importer.cs', b'// editor-only fixture', 'a' * 32),
            ('Assets/Unselected.cs', b'public class Unselected {}', 'b' * 32),
            ('Assets/Support.cs', b'public interface ISupport {}', 'c' * 32),
            ('Assets/Retained.cs', b'public class Retained : UnityEngine.MonoBehaviour {}', 'd' * 32),
        ):
            _write_asset(incoming, path, code, asset_guid)
        target = f['target']
        _write_asset(target, 'Assets/Support.cs', (incoming / 'Assets/Support.cs').read_bytes(), 'c' * 32)
        _write_asset(target, 'Assets/Retained.cs', (incoming / 'Assets/Retained.cs').read_bytes(), 'd' * 32)
        asmdef = target / 'Assets/Fixture.asmdef'
        write_json(asmdef, dict(name='Fixture'))
        dll = target / 'Library/ScriptAssemblies/Fixture.dll'
        dll.parent.mkdir(parents=True)
        dll.write_bytes(b'unit-test metadata identity pin; not native compilation evidence')
        manifest_path = incoming / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        owned = {r['path'] for r in manifest['files']}
        for path in sorted(incoming.rglob('*')):
            name = path.relative_to(incoming).as_posix()
            if path.is_file() and name != 'manifest.json' and name not in owned:
                manifest['files'].append(dict(path=name, sha256=digest_file(path), bytes=path.stat().st_size, owner='generated'))
        write_json(manifest_path, manifest)
        generated = generate(incoming, target, digest_file(manifest_path), mapping, root / 'parent-diagnostic')
        spec = json.loads(Path(generated['spec']).read_text())
        _, _, files, manifest_sha = snapshot(incoming)
        bridge = spec['externalScripts'][0]['source']
        scripts = sorted(p for p in files if p.endswith('.cs'))
        graph = {p: [] for p in scripts if not p.startswith('Assets/Editor/')}
        graph[bridge] = ['Assets/Support.cs']
        graph['Assets/Support.cs'] = ['Assets/Retained.cs']
        semantics_path = root / 'semantics.json'
        write_json(semantics_path, dict(status='ok', unknownCompileInputs=[], assemblies=[dict(
            sources=[dict(path=p, sha256=files[p]['sha256']) for p in graph],
            sourceSemantics=[dict(path=p, dependencies=[dict(path=d) for d in deps], unresolved=[])
                             for p, deps in graph.items()])]))
        selected = {bridge, 'Assets/Support.cs', 'Assets/Retained.cs'}
        categories = {bridge: 'verified_retained_script_binding', 'Assets/Widget.cs': 'preparation_replaced_original_script',
                      'Assets/Editor/Importer.cs': 'editor_only_importer_scope',
                      'Assets/Unselected.cs': 'outside_selected_static_dependency_closure',
                      'Assets/Support.cs': 'retained_compiler_support', 'Assets/Retained.cs': 'retained_script_same_identity'}
        rows = [dict(path=p, sha256=files[p]['sha256'], category=categories[p], inSelectedClosure=p in selected,
                     scope=dict(editorOnly=p.startswith('Assets/Editor/'))) for p in scripts]
        support = next(r for r in rows if r['path'] == 'Assets/Support.cs')
        support['retainedSupport'] = dict(target='Assets/Support.cs', types=['ISupport'], assembly='Fixture', asmdef=str(asmdef))
        retained = next(r for r in rows if r['path'] == 'Assets/Retained.cs')
        retained['externalScriptDeclaration'] = dict(source=retained['path'], sourceGuid='d' * 32,
            sourceType='Retained', sourceAssembly='Assembly-CSharp', target=retained['path'], targetGuid='d' * 32,
            targetType='Retained', targetAssembly='Fixture', targetLocalId=11500000,
            targetSha256=files[retained['path']]['sha256'], targetMetaSha256=files[retained['path'] + '.meta']['sha256'],
            reason='Byte-identical retained script identity fixture')
        evidence = dict(contract='grea-development-intake-dependencies/1', implementationSha256=identity(),
            candidateManifestSha256=manifest_sha, blockingInputs=[], dependencyGroups=[], contextPins={},
            sourceProject=str(f['project']), retainedCompilerPins={str(p): digest_file(p) for p in (
                target/'Assets/Support.cs', target/'Assets/Support.cs.meta', asmdef)},
            targetMetadata=dict(Fixture=dict(path=str(dll), sha256=digest_file(dll))),
            semanticReport=dict(path=str(semantics_path), sha256=digest_file(semantics_path)),
            selectedNativeRoots=[bridge], selectedCompilerClosure=sorted(selected), compilerClassifications=rows)
        evidence_path = root/'dependency-evidence.json'
        write_json(evidence_path, evidence)
        return incoming, target, spec, evidence, evidence_path

    def test_zero_new_scripts_produces_strict_owned_consumer_without_fake_omissions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            incoming, target, spec, evidence, report = self.fixture(root)
            original = {p.relative_to(incoming).as_posix(): p.read_bytes() for p in incoming.rglob('*') if p.is_file()}
            result = select(incoming, target, spec, report, root/'selected')
            self.assertEqual(result['status'], 'planned')
            self.assertEqual(result['deferredCompilerInputs'], 2)
            self.assertEqual(result['retainedCompilerSupport'], 1)
            self.assertFalse(result['targetWrites'])
            self.assertEqual(result['intakePlan']['externalScripts'], 2)
            consumer = Path(result['candidate'])
            _, manifest, files, _ = snapshot(consumer)
            verify(consumer, files)
            self.assertEqual(manifest['scopeMode'], 'selection')
            self.assertNotIn('Assets/Unselected.cs', files)
            self.assertNotIn('Assets/Editor/Importer.cs.meta', files)
            self.assertNotIn('Assets/Support.cs', files)
            self.assertIn('Assets/Retained.cs', files)
            selected_spec = json.loads(Path(result['spec']).read_text())
            self.assertEqual(selected_spec['omittedCompilerInputs'], spec['omittedCompilerInputs'])
            for path in files:
                if path != ROOT+'selected-consumer-lineage.json':
                    self.assertEqual((consumer/path).read_bytes(), original[path])
            self.assertEqual(original, {p.relative_to(incoming).as_posix(): p.read_bytes() for p in incoming.rglob('*') if p.is_file()})
            self.assertFalse((target/'Assets/Recovered').exists())

    def test_public_spec_generation_keeps_parent_diagnostic_and_exposes_separate_consumer(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            incoming, target, spec, evidence, report = self.fixture(root)
            classified = dict(report=str(report), batchCount=0, blockingInputs=0)
            with patch('grea.development.intake_binding_dependencies.analyze', return_value=classified):
                result = generate(incoming, target, spec['candidateManifestSha256'], root/'mapping.json', root/'generated',
                                  classification=dict(sourceProject=evidence['sourceProject'], dotnet='fixture', sdkRoot='fixture'))
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['intakePlan']['error']['code'], 'INTAKE_COMPILER_COVERAGE')
            self.assertEqual(result['selectedConsumer']['status'], 'planned')
            self.assertEqual(result['selectedConsumer']['intakePlan']['newScripts'], 0)
            self.assertFalse(result['selectedConsumer']['targetWrites'])

    def test_changed_target_support_and_semantic_proof_reject_before_output(self):
        for changed in ('target', 'semantics'):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as temp:
                root = Path(temp).resolve()
                incoming, target, spec, evidence, report = self.fixture(root)
                path = target/'Assets/Support.cs' if changed == 'target' else Path(evidence['semanticReport']['path'])
                path.write_bytes(path.read_bytes()+b' changed')
                with self.assertRaises(DevelopmentError):
                    select(incoming, target, spec, report, root/'selected')
                self.assertFalse((root/'selected').exists())

    def test_unknown_selected_code_incomplete_partition_and_forged_editor_exclusion_reject(self):
        for change in ('unknown', 'editor', 'partition', 'late-bound', 'closure'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                root = Path(temp).resolve()
                incoming, target, spec, evidence, report = self.fixture(root)
                row = next(r for r in evidence['compilerClassifications'] if r['path']=='Assets/Support.cs')
                if change == 'unknown': row['category']='unknown'
                elif change == 'editor': row.update(category='editor_only_importer_scope', scope=dict(editorOnly=True), inSelectedClosure=False)
                elif change == 'partition': spec['omittedCompilerInputs']=[]
                elif change == 'late-bound': row['lateBoundDependencies']=['runtime-name']
                else: evidence['selectedCompilerClosure']=[]
                write_json(report, evidence)
                with self.assertRaises(DevelopmentError):
                    select(incoming, target, spec, report, root/'selected')
                self.assertFalse((root/'selected').exists())

    def test_parent_source_drift_rejects_without_target_or_output_writes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            incoming, target, spec, evidence, report = self.fixture(root)
            (incoming/'Assets/Unselected.cs').write_text('// changed source')
            with self.assertRaises(DevelopmentError) as caught:
                select(incoming, target, spec, report, root/'selected')
            self.assertEqual(caught.exception.code, 'CANDIDATE_DRIFT')
            self.assertFalse((root/'selected').exists())
