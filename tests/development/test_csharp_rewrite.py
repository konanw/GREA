"""Real Roslyn gates and exact worker-scope regressions; no compiler mocks."""
import json
from copy import deepcopy
from pathlib import Path
import shutil
import tempfile
import unittest

from grea.development import csharp_rewrite as rewrite
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import sha, encoded, write_json
from grea.development.project_profile import setup_plan, setup_apply

UNITY = Path('/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents')
MONO = UNITY / 'Resources/Scripting/MonoBleedingEdge/lib/mono/unityjit-macos'
CORE = UNITY / 'Resources/Scripting/Managed/UnityEngine/UnityEngine.CoreModule.dll'


@unittest.skipUnless(CORE.is_file() and shutil.which('dotnet'), 'Local Unity SDK and .NET SDK required')
class RewriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name).resolve()
        cls.project = cls.root / 'UnityProject'
        p = cls.project
        (p / 'Assets/Scripts').mkdir(parents=True)
        (p / 'Packages').mkdir(); (p / 'ProjectSettings').mkdir()
        (p / 'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.7.1f1\n')
        write_json(p / 'Packages/manifest.json', dict(dependencies={}))
        cls.path = 'Assets/Scripts/Widget.cs'
        cls.code = 'using UnityEngine; public sealed class Widget : MonoBehaviour { public float amount; public void Show() { transform.localScale = Vector3.one; } }\n'
        (p / cls.path).write_text(cls.code)
        (p / (cls.path + '.meta')).write_text('fileFormatVersion: 2\nguid: 0123456789abcdef0123456789abcdef\n')
        cls.evidence = cls.root / 'original.cs'; cls.evidence.write_text(cls.code)
        cls.setup = cls.root / 'project-spec.json'
        write_json(cls.setup, dict(schemaVersion=1, engine='unity', name='RewriteTest', writableRoots=['Assets/Scripts'], generatedRoots=[]))
        plan = setup_plan(p, cls.setup, cls.root / 'setup-plan')
        setup_apply(plan['report'], plan['planSha256'], cls.root / 'setup-apply')
        refs = [str(MONO / n) for n in ('mscorlib.dll', 'System.dll', 'System.Core.dll', 'Facades/netstandard.dll')]
        refs.append(str(CORE))
        cls.toolchain = dict(assemblies=[dict(name='Assembly-CSharp', sourceFiles=[cls.path], references=refs)])
        cls.spec = dict(contract=rewrite.REQUEST, instances=[], sources=[dict(path=str(cls.evidence), sha256=sha(cls.evidence.read_bytes()), sourceId='widget-original')],
                        scripts=[dict(path=cls.path, sha256=sha(cls.code.encode()), metaSha256=sha((p/(cls.path+'.meta')).read_bytes()), guid='0123456789abcdef0123456789abcdef', assembly='Assembly-CSharp', fullType='Widget')],
                        expectedBehavior=[dict(description='Show restores scale', sourceIds=['widget-original'])], profile=str(p/'.grea-development/project.json'))
        write_json(cls.root/'request.json', cls.spec)
        cls.prepared = rewrite.prepare(p, cls.root/'request.json', cls.root/'prepared', cls.toolchain)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(dir=self.root))
        self.workspace = self.case/'work'
        shutil.copytree(self.root/'prepared', self.workspace)

    def change(self, code):
        (self.workspace/'files'/self.path).write_text(code)
        write_json(self.workspace/'result.json', dict(contract=rewrite.RESULT, changedPaths=[self.path], limitations=['Runtime behavior requires owner acceptance'], behaviorEvidence=self.spec['expectedBehavior']))

    def plan(self):
        return rewrite.plan(self.workspace/'workspace.json', self.prepared['workspaceSha256'], self.case/'plan')

    def reject(self, code):
        with self.assertRaises(DevelopmentError) as found: self.plan()
        self.assertEqual(found.exception.code, code)
        self.assertEqual((self.project/self.path).read_text(), self.code)

    def test_real_compile_and_reviewable_patch_without_project_write(self):
        self.change(self.code.replace('Vector3.one', 'Vector3.one * 2f'))
        result = self.plan()
        self.assertEqual(result['status'], 'planned')
        report = json.loads(Path(result['report']).read_text())
        self.assertEqual(report['native'], 'not_run')
        self.assertEqual(report['behavior'], 'not_verified')
        self.assertEqual(len(report['compatibility'][0]['fieldMappings']), 1)
        self.assertIn('Vector3.one * 2f', (Path(result['report']).parent/'changes.patch').read_text())
        self.assertEqual((self.project/self.path).read_text(), self.code)

    def test_compile_error_blocks(self):
        self.change(self.code.replace('Vector3.one', 'DoesNotExist.Value'))
        self.reject('REWRITE_PATCH_COMPILE')

    def test_serialized_field_change_blocks(self):
        self.change(self.code.replace('float amount', 'double amount'))
        self.reject('REWRITE_FIELD_MIGRATION')

    def test_nonserialized_attribute_blocks_field_loss(self):
        self.change(self.code.replace('public float amount', '[System.NonSerialized] public float amount'))
        self.reject('REWRITE_FIELD_MIGRATION')

    def test_serialization_mode_change_blocks(self):
        self.change(self.code.replace('public float amount', '[SerializeReference] public float amount'))
        self.reject('REWRITE_FIELD_MIGRATION')

    def test_event_method_removal_blocks(self):
        self.change(self.code.replace('void Show()', 'void Hidden()'))
        self.reject('REWRITE_EVENT_METHOD')

    def test_wrong_type_blocks(self):
        self.change(self.code.replace('class Widget', 'class OtherWidget'))
        self.reject('REWRITE_TYPE_IDENTITY')

    def test_extra_file_blocks_before_compilation(self):
        self.change(self.code.replace('Vector3.one', 'Vector3.zero'))
        (self.workspace/'extra.cs').write_text('class Extra {}')
        self.reject('REWRITE_WORKER_SCOPE')

    def test_context_edit_blocks(self):
        self.change(self.code.replace('Vector3.one', 'Vector3.zero'))
        (self.workspace/'context/request.json').write_text('{}')
        self.reject('REWRITE_WORKER_SCOPE')

    def test_symlink_directory_blocks(self):
        self.change(self.code.replace('Vector3.one', 'Vector3.zero'))
        (self.workspace/'escape').symlink_to(self.project, target_is_directory=True)
        self.reject('REWRITE_WORKER_SCOPE')

    def test_false_changed_ledger_blocks(self):
        self.change(self.code.replace('Vector3.one', 'Vector3.zero'))
        path = self.workspace/'result.json'; data=json.loads(path.read_text()); data['changedPaths']=[];write_json(path,data)
        self.reject('REWRITE_CHANGED_PATHS')

    def test_pinned_source_drift_blocks(self):
        self.change(self.code.replace('Vector3.one', 'Vector3.zero'))
        original = self.evidence.read_bytes()
        try:
            self.evidence.write_bytes(original+b'// changed\n')
            self.reject('REWRITE_SOURCE_HASH')
        finally: self.evidence.write_bytes(original)

    def test_workspace_hash_blocks(self):
        self.change(self.code.replace('Vector3.one', 'Vector3.zero'))
        path = self.workspace/'workspace.json'; path.write_bytes(path.read_bytes()+b' ')
        self.reject('REWRITE_WORKSPACE_IDENTITY')


@unittest.skipUnless(CORE.is_file() and shutil.which('dotnet'), 'Local Unity SDK and .NET SDK required')
class EditorStaticRewriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name).resolve()
        cls.project = cls.root / 'UnityProject'
        p = cls.project
        (p / 'Assets/Editor').mkdir(parents=True)
        (p / 'Packages').mkdir(); (p / 'ProjectSettings').mkdir()
        (p / 'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.7.1f1\n')
        write_json(p / 'Packages/manifest.json', dict(dependencies={}))
        cls.path = 'Assets/Editor/Preview.cs'
        cls.code = '''using System;
public static partial class Preview {
    public sealed class Data { public int count; }
    public const int Capacity = 8;
    public static int Limit { get; set; }
    public static event Action Changed;
    public static int Render<T>(T value, int count = 3) where T : class { return count; }
}
'''
        (p / cls.path).write_text(cls.code)
        (p / (cls.path + '.meta')).write_text('fileFormatVersion: 2\nguid: fedcba9876543210fedcba9876543210\n')
        evidence = cls.root / 'original.cs'; evidence.write_text(cls.code)
        spec_path = cls.root / 'project-spec.json'
        write_json(spec_path, dict(schemaVersion=1, engine='unity', name='EditorRewriteTest', writableRoots=['Assets/Editor'], generatedRoots=[]))
        setup = setup_plan(p, spec_path, cls.root / 'setup-plan')
        setup_apply(setup['report'], setup['planSha256'], cls.root / 'setup-apply')
        refs = [str(MONO / n) for n in ('mscorlib.dll', 'System.dll', 'System.Core.dll', 'Facades/netstandard.dll')]
        refs.append(str(CORE))
        extra_sources = []
        partial = 'Assets/Editor/Preview.Part.cs'; extra_sources.append(partial)
        (p/partial).write_text('partial class Preview { public static int OtherPart(int number = 7) { return number; } }\n')
        # A complete API repeated for every unrelated partial declaration used
        # to exceed the unchanged one-million-node response budget. Every part
        # still compiles and retains its ordinary source semantics.
        for part in range(20):
            path = 'Assets/Editor/Catalog' + str(part) + '.cs'; extra_sources.append(path)
            fields = ' '.join('public int value' + str(n) + ';' for n in range(40))
            (p/path).write_text('public static partial class Catalog { public sealed class Row' + str(part) + ' { ' + fields + ' } }\n')
        cls.toolchain = dict(assemblies=[dict(name='Assembly-CSharp-Editor', sourceFiles=[cls.path] + extra_sources, references=refs, defines=['UNITY_EDITOR'])])
        cls.spec = dict(contract=rewrite.REQUEST, instances=[],
            sources=[dict(path=str(evidence), sha256=sha(evidence.read_bytes()), sourceId='editor-original')],
            scripts=[dict(path=cls.path, sha256=sha(cls.code.encode()), metaSha256=sha((p/(cls.path+'.meta')).read_bytes()),
                          guid='fedcba9876543210fedcba9876543210', assembly='Assembly-CSharp-Editor', fullType='Preview', kind='editor-static')],
            expectedBehavior=[dict(description='Render retains the declared count contract', sourceIds=['editor-original'])],
            profile=str(p/'.grea-development/project.json'))
        write_json(cls.root/'request.json', cls.spec)
        cls.prepared = rewrite.prepare(p, cls.root/'request.json', cls.root/'prepared', cls.toolchain)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(dir=self.root))
        self.workspace = self.case/'work'
        shutil.copytree(self.root/'prepared', self.workspace)

    def plan_change(self, code):
        (self.workspace/'files'/self.path).write_text(code)
        write_json(self.workspace/'result.json', dict(contract=rewrite.RESULT, changedPaths=[self.path], limitations=[], behaviorEvidence=self.spec['expectedBehavior']))
        return rewrite.plan(self.workspace/'workspace.json', self.prepared['workspaceSha256'], self.case/'plan')

    def test_explicit_editor_static_body_rewrite_is_compile_only(self):
        result = self.plan_change(self.code.replace('return count;', 'return count + 1;'))
        self.assertEqual(result['status'], 'planned')
        report = json.loads(Path(result['report']).read_text())
        self.assertEqual(report['native'], 'not_run')
        self.assertEqual((self.project/self.path).read_text(), self.code)
        self.assertEqual((self.project/(self.path+'.meta')).read_text(), 'fileFormatVersion: 2\nguid: fedcba9876543210fedcba9876543210\n')

    def test_editor_static_requires_explicit_opt_in(self):
        spec = deepcopy(self.spec); spec['scripts'][0].pop('kind')
        request = self.case/'default.json'; write_json(request, spec)
        with self.assertRaises(DevelopmentError) as found:
            rewrite.prepare(self.project, request, self.case/'default-workspace', self.toolchain)
        self.assertEqual(found.exception.code, 'REWRITE_TYPE_IDENTITY')

    def test_editor_scope_and_no_native_instances_are_required(self):
        for path, instances in [('Assets/Scripts/Preview.cs', []), (self.path, [{}])]:
            with self.subTest(path=path, instances=instances):
                spec = deepcopy(self.spec); spec['scripts'][0]['path'] = path; spec['instances'] = instances
                with self.assertRaises(DevelopmentError) as found: rewrite._validate(spec)
                self.assertEqual(found.exception.code, 'REWRITE_EDITOR_STATIC_SCOPE')

    def test_nonstatic_type_cannot_use_editor_contract(self):
        with self.assertRaises(DevelopmentError) as found:
            self.plan_change(self.code.replace('static partial class Preview', 'partial class Preview'))
        self.assertEqual(found.exception.code, 'REWRITE_EDITOR_STATIC_TYPE')

    def test_incomplete_type_metadata_cannot_claim_static_api_coverage(self):
        baseline = json.loads((self.root/'prepared/context/baseline.json').read_text())
        entry = next(t for row in baseline['assemblies'][0]['sourceSemantics'] if row['path'] == self.path for t in row['types'] if t['fullName'] == 'Preview')
        entry.pop('typeAttributes')
        with self.assertRaises(DevelopmentError) as found:
            rewrite._semantic_type(baseline, self.spec['scripts'][0])
        self.assertEqual(found.exception.code, 'REWRITE_EDITOR_STATIC_TYPE')

    def test_api_collection_is_bounded_and_aggregates_selected_partial_type(self):
        baseline = json.loads((self.root/'prepared/context/baseline.json').read_text())
        rows = baseline['assemblies'][0]['sourceSemantics']
        selected = rewrite._semantic_type(baseline, self.spec['scripts'][0])
        self.assertTrue(selected['publicStaticApiCollected'])
        self.assertIn('OtherPart', [m['name'] for m in selected['publicStaticMembers']])
        other = [t for row in rows for t in row['types'] if row['path'] != self.path]
        self.assertGreater(len(other), 20)
        self.assertTrue(all(t['publicStaticApiCollected'] is False and t['publicStaticMembers'] == [] for t in other))
        # The existing bounded reader must accept the whole real compiler report.
        from grea.kernel.io import load
        load(encoded(baseline), max_nodes=1_000_000, max_depth=128)

    def test_uncollected_api_cannot_be_mistaken_for_an_empty_verified_api(self):
        for collected in (False, None):
            baseline = json.loads((self.root/'prepared/context/baseline.json').read_text())
            entry = next(t for row in baseline['assemblies'][0]['sourceSemantics'] if row['path'] == self.path for t in row['types'] if t['fullName'] == 'Preview')
            entry['publicStaticMembers'] = []
            if collected is None: entry.pop('publicStaticApiCollected')
            else: entry['publicStaticApiCollected'] = collected
            with self.subTest(collected=collected), self.assertRaises(DevelopmentError) as found:
                rewrite._semantic_type(baseline, self.spec['scripts'][0])
            self.assertEqual(found.exception.code, 'REWRITE_EDITOR_STATIC_TYPE')

    def test_static_api_scope_rejects_unbounded_or_invalid_requests(self):
        from grea.development import csharp
        for scope in ({}, [{'assembly': 'A', 'path': 'B', 'fullType': 'C'}] * 17, [{}]):
            with self.subTest(scope=scope), self.assertRaises(DevelopmentError) as found:
                csharp._run_semantic(self.project, 'inspect', [], {}, public_static_api=scope)
            self.assertEqual(found.exception.code, 'CSHARP_STATIC_API_SCOPE')

    def test_normal_inspect_keeps_full_context_without_collecting_static_api(self):
        from grea.development import csharp
        assemblies = csharp._compile_inputs(self.project, self.toolchain)
        report, _ = csharp._run_semantic(self.project, 'inspect', assemblies, csharp._resolve_toolchain(self.toolchain))
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['assemblies'][0]['sourceCount'], 22)
        types = [t for row in report['assemblies'][0]['sourceSemantics'] for t in row['types']]
        self.assertTrue(all(t['publicStaticApiCollected'] is False and t['publicStaticMembers'] == [] for t in types))
        self.assertTrue(any(t['fullName'] == 'Catalog+Row19' and len(t['fields']) == 40 for t in types))

    def test_complete_public_static_api_is_preserved(self):
        cases = [('method', 'Render<T>', 'Other<T>'), ('default', 'count = 3', 'count = 4'),
                 ('class-attribute', 'public static partial class Preview', '[Obsolete("retired", true)] public static partial class Preview'),
                 ('class-accessibility', 'public static partial class Preview', 'internal static partial class Preview'),
                 ('constraint', 'where T : class', 'where T : class, new()'),
                 ('setter', 'get; set;', 'get; private set;'), ('event', 'event Action Changed', 'event Action<int> Changed'),
                 ('constant', 'Capacity = 8', 'Capacity = 9'), ('nested-field', 'int count;', 'long count;'),
                 ('nested-default-constructor', 'public int count;', 'public int count; private Data() {}')]
        for name, before, after in cases:
            with self.subTest(name=name):
                case = Path(tempfile.mkdtemp(dir=self.root)); self.case = case; self.workspace = case/'work'
                shutil.copytree(self.root/'prepared', self.workspace)
                with self.assertRaises(DevelopmentError) as found: self.plan_change(self.code.replace(before, after))
                self.assertEqual(found.exception.code, 'REWRITE_STATIC_API')
                self.assertEqual((self.project/self.path).read_text(), self.code)


class NativeReceiptTests(unittest.TestCase):
    def setUp(self):
        self.instance=dict(prefabPath='Assets/Widget.prefab',prefabGuid='1'*32,nodeLocalId=11,componentLocalId=-12,fullType='Widget',sourceIdField='sourceId',sourceId='original#2')
        self.script=dict(path='Assets/Widget.cs',fullType='Widget',assembly='Assembly-CSharp',guid='2'*32)
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp).resolve()
        self.data=dict(projectRoot=str(project),instances=[self.instance],compatibility=[self.script],fileEdits=[dict(path='Assets/Widget.cs',sha256='b'*64)],pins=[dict(path=str(project/'Assets/Widget.cs'),sha256='a'*64)])
        row=dict(prefabPath='Assets/Widget.prefab',prefabGuid='1'*32,nodeLocalId=11,componentLocalId=-12,fullType='Widget',nodePath='Root/Widget',assembly='Assembly-CSharp',scriptGuid='2'*32,scriptPath='Assets/Widget.cs',scriptSha256='a'*64,getClassVerified=True,enabled=False,properties=[dict(path='sourceId',kind='String',type='string',value='original#2'),dict(path='onClick.m_PersistentCalls.m_Calls.Array.data[0].m_Target',kind='ObjectReference',type='PPtr',value='3'*32+'#100|Widget@Assembly-CSharp')])
        self.before=dict(scriptCoverage=[dict(fullType='Widget',prefabPaths=['Assets/Widget.prefab'],instanceCount=1,scannedPrefabs=1,complete=True)],scriptInstances=[row],prefabs=[dict(path='Assets/Widget.prefab',guid='1'*32,contentSha256='c'*64,serializedTreeSha256='d'*64,nodes=[],missingScripts=0)])
        self.after=deepcopy(self.before);self.after['scriptInstances'][0]['scriptSha256']='b'*64

    def test_changed_source_with_same_native_instances_passes(self):
        rewrite._instances(self.before,self.data,False);rewrite._instances(self.after,self.data,True)
        rewrite._compare_native(self.before,self.after)

    def test_wrong_node_refused(self):
        self.after['scriptInstances'][0]['nodeLocalId']=99
        with self.assertRaises(DevelopmentError) as found:rewrite._instances(self.after,self.data,True)
        self.assertEqual(found.exception.code,'REWRITE_INSTANCE_IDENTITY')

    def test_event_target_refused(self):
        self.after['scriptInstances'][0]['properties'][-1]['value']='null'
        with self.assertRaises(DevelopmentError) as found:rewrite._compare_native(self.before,self.after)
        self.assertEqual(found.exception.code,'REWRITE_NATIVE_VALUES')

    def test_color_fields_are_exact_native_values(self):
        # Nested HDR/negative channels are serialized values, not display colors.
        color=dict(path='variants.Array.data[0].outlineColor',kind='Color',type='ColorRGBA',value='-0.125,1.75,0.333333343,0.0123456791')
        self.before['scriptInstances'][0]['properties'].append(deepcopy(color))
        self.after['scriptInstances'][0]['properties'].append(deepcopy(color))
        rewrite._compare_native(self.before,self.after)
        self.after['scriptInstances'][0]['properties'][-1]['value']='-0.125,1.75,0.333333343,0.01234568'
        with self.assertRaises(DevelopmentError) as found:rewrite._compare_native(self.before,self.after)
        self.assertEqual(found.exception.code,'REWRITE_NATIVE_VALUES')

    def test_duplicate_instance_refused(self):
        self.after['scriptInstances'].append(deepcopy(self.after['scriptInstances'][0]))
        with self.assertRaises(DevelopmentError) as found:rewrite._instances(self.after,self.data,True)
        self.assertEqual(found.exception.code,'REWRITE_INSTANCE_COUNT')

    def test_incomplete_project_consumer_coverage_refused(self):
        self.after['scriptCoverage'][0]['instanceCount']=2
        with self.assertRaises(DevelopmentError) as found:rewrite._instances(self.after,self.data,True)
        self.assertEqual(found.exception.code,'REWRITE_INSTANCE_COVERAGE')
