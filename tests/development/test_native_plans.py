from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from grea.kernel.io import write_json
from grea.kernel.errors import DevelopmentError
from grea.development.unity import plan, apply
from grea.development.codecheck import inspect_code
from .test_adoption import candidate


class NativePlanTests(unittest.TestCase):
    def test_native_plan_rejects_paths_unknown_fields_and_drift_before_editor(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project=candidate(root/'project')
            spec=root/'spec.json'
            write_json(spec,dict(schemaVersion=1,operation='prefab.inspect',prefabPath='Assets/../Escape.prefab'))
            with self.assertRaises(DevelopmentError):plan(project,spec,root/'unsafe')
            asset=project/'Assets/Test.prefab';asset.write_text('synthetic plan input')
            write_json(spec,dict(schemaVersion=1,operation='prefab.inspect',prefabPath='Assets/Test.prefab'))
            result=plan(project,spec,root/'preview')
            asset.write_text('human-later')
            with patch('grea.development.unity.editor_path',return_value=root/'Unity'),patch('grea.development.unity.native_lock'):
                with self.assertRaises(DevelopmentError) as error:
                    apply(result['report'],root/'transaction',root/'Unity',result['planSha256'])
            self.assertEqual(error.exception.code,'UNITY_SOURCE_DRIFT')
            self.assertFalse((project/'Assets/GreaDevelopmentTools').exists())

    def test_asmdef_unknown_dependency_is_partial_instead_of_compile_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            project=candidate(Path(temp).resolve()/'project')
            write_json(project/'Assets/Example.asmdef',dict(name='Example',references=['Missing.Assembly']))
            result=inspect_code(project)
            self.assertEqual(result['status'],'partial')
            self.assertEqual(result['nativeCompilation'],'not_run')
            self.assertEqual(result['diagnostics'][0]['code'],'UNRESOLVED_ASMDEF_REFERENCE')

    def test_a_project_without_scripts_is_not_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            project=candidate(Path(temp).resolve()/'project')
            for path in project.rglob('*.cs'):path.unlink()
            result=inspect_code(project)
            self.assertEqual((result['status'],result['sources']),('not_checked',[]))
            write_json(project/'Assets/Example.asmdef',dict(name='Example',references=['Missing.Assembly']))
            self.assertEqual(inspect_code(project)['status'],'partial')

    def test_code_inventory_reports_declared_scopes_and_resolved_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            project=candidate(Path(temp).resolve()/'project')
            guid='a'*32
            asmdef=project/'Assets/Rules/Rules.asmdef'
            write_json(asmdef,dict(name='Game.Rules',noEngineReferences=True))
            asmdef.with_suffix('.asmdef.meta').write_text(f'guid: {guid}\n')
            write_json(project/'Assets/Display/View.asmdef',dict(name='Game.View',references=['GUID:'+guid]))
            write_json(project/'Assets/Display/Port/Port.asmref',dict(reference='GUID:'+guid))
            for script in ('Display/View.cs','Display/Port/Rules.cs','Unscoped.cs'):
                (project/'Assets'/script).write_text('class Example {}')

            result=inspect_code(project)
            self.assertEqual(result['status'],'ok')
            definitions={row['name']:row for row in result['assemblyDefinitions']}
            self.assertTrue(definitions['Game.Rules']['noEngineReferences'])
            self.assertEqual(definitions['Game.View']['resolvedReferences'],['Game.Rules'])
            scopes={row['path']:row['compileScope'] for row in result['sources']}
            self.assertEqual(scopes['Assets/Display/View.cs']['assembly'],'Game.View')
            self.assertEqual(scopes['Assets/Display/Port/Rules.cs'],
                             dict(assembly='Game.Rules',declaration='Assets/Display/Port/Port.asmref',scope='declared'))
            self.assertEqual(scopes['Assets/Unscoped.cs']['scope'],'predefined')
