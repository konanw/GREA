"""Portable target identity/projection tests; native execution lives in Windows CI."""
import hashlib,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'scripts'))
import plugin_targets,plugin_bundle,build_plugin,product_projection
import repository.test_plugin_bundle as fixtures

class TargetTests(unittest.TestCase):
 def test_same_python_manifest_for_every_host(self):
  for client in ('codex','claude'):
   spec=plugin_targets.client_launch(client)
   self.assertEqual(spec['command'],'uv')
   self.assertTrue(spec['args'][-2].endswith('/launch.py'))
   self.assertEqual(spec['args'][-1],'mcp')

 def test_projection_excludes_process_history_and_rewrites_external_links(self):
  source={'README.md':(b'[report](validation/releases/report.json) [guide](docs/usage.md)',0o100644),
          'validation/releases/report.json':(b'{}',0o100644),'docs/usage.md':(b'Guide',0o100644),
          'proposals/design/plan.md':(b'Old process',0o100644),'tests/unity/reference-project/keep':(b'x',0o100644),'tests/test_old.py':(b'x',0o100644)}
  files=product_projection.project(source,'a'*40)
  self.assertNotIn('validation/releases/report.json',files);self.assertNotIn('proposals/design/plan.md',files)
  self.assertIn('tests/unity/reference-project/keep',files);self.assertNotIn('tests/test_old.py',files)
  self.assertIn(b'https://github.com/konanw/GREA/blob/'+b'a'*40,files['README.md'][0])
 def test_internal_sources_do_not_enter_a_public_projection(self):
  from audit_public_tree import inspect
  from product_projection import project
  source = {'LICENSE': (b'license',0o100644)}
  private = ('src/grea/recovery/convert.py','src/grea/development/targets/Intake.cs',
             'src/grea/features/asset/decoder.py','docs/history/recovery/old.md')
  source.update({name:(b'internal implementation',0o100644) for name in private})
  self.assertEqual(set(project(source,'a'*40)),{'LICENSE'})
  for name in private:
   self.assertIn('internal_implementation',{row['code'] for row in inspect(name,b'private')})
 def test_windows_unsafe_names_are_rejected(self):
  for name in ('grea/CON','grea/a./x','grea/Lpt1.json','grea/ok:stream','grea/a?/b','grea/trailing '):
   with self.subTest(name=name),self.assertRaises(ValueError):plugin_bundle.safe_name(name)

 def test_bundled_projection_keeps_runtime_resources_and_audits_their_bytes(self):
  from audit_public_tree import inspect
  runtime = ('src/grea/features/asset/decoder.py', 'src/grea/recovery/targets/Editor.cs',
             'src/grea/kernel/io.py', 'src/grea/development/seed/.gitignore', 'schemas/development/spec.json')
  omitted = ('tests/recovery/test_decoder.py', 'scripts/development/repair.py', 'docs/history/old.md')
  source = {name: (b'sample', 0o100644) for name in (*runtime, *omitted)}
  self.assertEqual(set(product_projection.project(source, 'a'*40, bundle_runtime=True)), set(runtime))
  token = ('gh' + 'p_' + 'a'*36).encode()
  self.assertEqual([issue['code'] for issue in inspect(runtime[0], token, bundle_runtime=True)], ['access_token'])
  self.assertTrue(inspect('src/grea/features/accidental.dll', b'\x00', bundle_runtime=True))

 def test_case_and_unicode_parent_collisions_are_refused(self):
  for names in (['grea/A/x','grea/a/y'],['grea/é/a','grea/e\u0301/b']):
   with self.assertRaises(ValueError):plugin_bundle.portable_names(names)

 def test_complete_product_keeps_current_skills_sync_and_document_closure(self):
  import check_docs
  for bundled in (False, True):
   with self.subTest(bundled=bundled), tempfile.TemporaryDirectory() as tmp:
    source,_=plugin_bundle.read_source(ROOT,worktree=True,bundle_runtime=bundled)
    root=Path(tmp)/'grea'
    build_plugin.write_product(source,root,'a'*40,bundle_runtime=bundled)
    self.assertEqual({p.parent.name for p in (root/'plugin/skills').glob('*/SKILL.md')},{p.parent.name for p in (ROOT/'plugin/skills').glob('*/SKILL.md')})
    self.assertTrue((root/'scripts/sync_skill.py').is_file())
    self.assertTrue((root/'LICENSE').is_file());self.assertTrue((root/'THIRD_PARTY.md').is_file())
    result=check_docs.check(root);self.assertTrue(result['ok'],result['errors'])
