from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io
import json
from grea.development.batch import plan,apply,recover,state,text_changes,_scene_settings_guard,_native_job
from grea.compat.develop_cli import main
from grea.kernel.io import write_json, encoded, sha
from grea.kernel.errors import DevelopmentError
from .test_adoption import candidate


class BatchTests(unittest.TestCase):
    def test_animation_and_binary_inspection_keep_closed_asset_types(self):
        from grea.development.batch import validate
        for path in ('Assets/Game/Content/Animations/Effect.anim','Assets/Game/Content/Spine/Skeleton.bytes'):
            with self.subTest(path=path):validate(dict(schemaVersion=2,operation='batch',steps=[dict(kind='asset.inspect',assetPath=path)]))
        for path in ('Assets/Game/Code.dll','Assets/Game/Window.prefab','../Outside.bytes'):
            with self.subTest(path=path),self.assertRaises(DevelopmentError):validate(dict(schemaVersion=2,operation='batch',steps=[dict(kind='asset.inspect',assetPath=path)]))

    def recovery_fixture(self,root):
        project,spec=self.fixture(root);result=plan(project,spec,root/'plan')
        data=json.loads(Path(result['report']).read_text());tx=root/'transaction';tx.mkdir();write_json(tx/'batch-plan.json',data)
        before={p:data['before'][p] for p in data['writeSet']}
        for p,v in before.items():
            if v:
                dst=tx/'before'/p;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes((project/p).read_bytes())
        (project/'Assets/Window.prefab').write_bytes(b'witnessed failed native after-image')
        after=state(project,data['writeSet'])
        rows=[dict(path=p,exists=v is not None,sha256=v['sha256'] if v else '',bytes=v['bytes'] if v else 0) for p,v in after.items()]
        write_json(tx/'journal.json',dict(contract='grea-development-batch-transaction/2',status='recovery-required',projectRoot=str(project),
            planSha256=result['planSha256'],implementationSha256=data['implementationSha256'],writeSet=data['writeSet'],before=before,after=after,
            unplannedPaths=[],native=dict(planSha256=result['planSha256'],files=rows)))
        return project,tx,data

    def test_new_recovery_implementation_requires_exact_journal_and_preserves_all_guards(self):
        for case,expected in [('missing-pin','BATCH_RECOVERY_CONTRACT'),('wrong-pin','BATCH_RECOVERY_JOURNAL'),
                              ('later-edit','BATCH_LATER_EDIT'),('backup-drift','BATCH_BACKUP_DRIFT'),('plan-drift','BATCH_RECOVERY_PLAN')]:
            with self.subTest(case=case),tempfile.TemporaryDirectory() as temp:
                root=Path(temp).resolve();project,tx,data=self.recovery_fixture(root)
                pin=sha((tx/'journal.json').read_bytes())
                if case=='missing-pin':pin=None
                elif case=='wrong-pin':pin='0'*64
                elif case=='later-edit':(project/'Assets/Window.prefab').write_text('later user edit')
                elif case=='backup-drift':(tx/'before/Assets/Window.prefab').write_text('invalid before-image')
                elif case=='plan-drift':data['spec']['steps'][0]['actions'][0]['value']='tampered';write_json(tx/'batch-plan.json',data)
                with patch('grea.development.batch.identity',return_value='f'*64),patch('grea.development.batch.editor_path',return_value=root/'Unity'),patch('grea.development.batch.native_lock'),patch('grea.development.batch.launch') as launch:
                    with self.assertRaises(DevelopmentError) as error:recover(tx,root/'recovery',root/'Unity',expected_journal=pin)
                self.assertEqual(error.exception.code,expected);launch.assert_not_called()

    def test_pinned_recovery_restores_only_existing_before_images_and_records_both_implementations(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,tx,data=self.recovery_fixture(root);pin=sha((tx/'journal.json').read_bytes());jobs=[]
            def native_restore(editor,native_project,stage,job,timeout):
                jobs.append(job);self.assertEqual(job['mode'],'recover')
                for row in job['restores']:
                    if row['exists']:(native_project/row['path']).write_bytes(Path(row['source']).read_bytes())
                return 0,dict(status='verified')
            with patch('grea.development.batch.identity',return_value='f'*64),patch('grea.development.batch.editor_path',return_value=root/'Unity'),patch('grea.development.batch.native_lock'),patch('grea.development.batch.launch',side_effect=native_restore):
                result=recover(tx,root/'recovery',root/'Unity',expected_journal=pin)
            self.assertEqual(len(jobs),1);self.assertEqual(state(project,data['writeSet']),{p:data['before'][p] for p in data['writeSet']})
            self.assertEqual(result['sourceJournalSha256'],pin);self.assertEqual(result['sourceImplementationSha256'],data['implementationSha256'])
            self.assertEqual(result['recoveryImplementationSha256'],'f'*64)
            self.assertEqual(json.loads((tx/'batch-plan.json').read_text()),data)

    def test_editor_exit_record_preserves_launch_identity_and_start_time(self):
        from grea.development.batch import launch
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();stage=root/'run';stage.mkdir();seen=[]
            proc=Mock(pid=123,returncode=0)
            def wait(**kwargs):
                seen.append(json.loads((stage/'process.json').read_text()));return 0
            proc.wait.side_effect=wait
            write_json(stage/'native-result.json',dict(status='verified'))
            with patch('grea.development.batch.subprocess.Popen',return_value=proc):
                code,report=launch(root/'Unity',root,stage,{},10)
            final=json.loads((stage/'process.json').read_text())
            self.assertEqual(code,0);self.assertEqual(report['status'],'verified')
            self.assertFalse(seen[0]['exited']);self.assertTrue(final['exited'])
            for field in ('startedUtc','pid','executable','launchArguments'):
                self.assertEqual(final[field],seen[0][field])
            self.assertEqual(final['launchArguments'][0],str(root/'Unity'))
            self.assertEqual(final['exitCode'],0)

    def fixture(self,root):
        project=candidate(root/'project')
        p=project/'Assets/Window.prefab';p.write_text('%YAML 1.1\n--- !u!1 &1\nGameObject: {}\n')
        (project/'Assets/Window.prefab.meta').write_text('guid: '+'a'*32+'\n')
        (project/'Assets/Unrelated.png').write_bytes(b'unrelated-large-resource')
        spec=root/'spec.json';write_json(spec,dict(schemaVersion=2,operation='batch',steps=[dict(kind='prefab.patch',assetPath='Assets/Window.prefab',actions=[dict(kind='property.set',path='',component='Example',property='text',mode='string',value='new')])]))
        return project,spec

    def test_incremental_scope_hashes_write_dependencies_not_unrelated_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec=self.fixture(root);result=plan(project,spec,root/'plan')
            data=json.loads(Path(result['report']).read_text())
            self.assertNotIn('Assets/Unrelated.png',data['before'])
            self.assertNotIn('sceneSettings',data)
            self.assertEqual(data['before']['Assets/Window.prefab']['sha256'],sha((project/'Assets/Window.prefab').read_bytes()))
            self.assertEqual(result['metrics']['editorStarts'],0)
            (project/'Assets/Window.prefab').write_text('later manual')
            with patch('grea.development.batch.editor_path',return_value=root/'Unity'),patch('grea.development.batch.native_lock'):
                with self.assertRaises(DevelopmentError) as e:apply(result['report'],root/'run',root/'Unity',result['planSha256'])
            self.assertEqual(e.exception.code,'BATCH_SOURCE_DRIFT')

    def scene_fixture(self,root,wrong_guid=False):
        project=candidate(root/'project')
        moves=[('Assets/Product/Scenes/Entry.unity','Assets/Game/Scenes/Entry.unity','a'*32),
               ('Assets/SourceRecovery/Practice/Bootstrap.unity','Assets/Game/Scenes/Bootstrap.unity','b'*32)]
        rows=[]
        for source,target,guid in moves:
            asset=project/source;asset.parent.mkdir(parents=True,exist_ok=True);asset.write_bytes(b'%YAML 1.1\nScene: {}\n')
            Path(str(asset)+'.meta').write_text('fileFormatVersion: 2\nguid: '+guid+'\n')
            rows.append((source,target,guid))
        settings=project/'ProjectSettings/EditorBuildSettings.asset'
        settings.write_text(f'''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1045 &1
EditorBuildSettings:
  m_ObjectHideFlags: 0
  serializedVersion: 2
  m_Scenes:
  - enabled: 1
    path: {rows[0][0]}
    guid: {'f'*32 if wrong_guid else rows[0][2]}
  - enabled: 1
    path: {rows[1][0]}
    guid: {rows[1][2]}
  - enabled: 0
    path: Assets/Scenes/Disabled.unity
    guid: {'c'*32}
  m_configObjects: {{}}
''')
        spec=root/'scene-spec.json';write_json(spec,dict(schemaVersion=2,operation='batch',steps=[dict(kind='asset.move',source=s,target=t) for s,t,_ in rows]))
        return project,spec,settings,rows

    def test_scene_moves_bind_derived_buildsettings_postimage_and_write_set(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec,settings,moves=self.scene_fixture(root)
            before=settings.read_bytes();result=plan(project,spec,root/'plan');data=json.loads(Path(result['report']).read_text())
            self.assertIn('ProjectSettings/EditorBuildSettings.asset',data['writeSet'])
            self.assertEqual(data['before']['ProjectSettings/EditorBuildSettings.asset']['sha256'],sha(before))
            bound=data['sceneSettings'];self.assertEqual(bound['beforeSha256'],sha(before))
            expected=before
            for source,target,_ in moves:expected=expected.replace(('path: '+source).encode(),('path: '+target).encode())
            self.assertEqual(bound['expectedAfterSha256'],sha(expected))
            self.assertEqual(bound['expectedAfterBytes'],len(expected))
            self.assertEqual([(x['source'],x['target'],x['guid']) for x in bound['moves']],moves)

    def test_scene_buildsettings_guid_mismatch_refuses_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec,settings,moves=self.scene_fixture(root,wrong_guid=True)
            with self.assertRaises(DevelopmentError) as error:plan(project,spec,root/'plan')
            self.assertEqual(error.exception.code,'BATCH_SCENE_SETTINGS_GUID')

    def test_scene_buildsettings_guid_at_wrong_path_refuses_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec,settings,moves=self.scene_fixture(root)
            raw=settings.read_text().replace(moves[0][0], 'Assets/Old/Entry.unity', 1)
            settings.write_text(raw)
            with self.assertRaises(DevelopmentError) as error:plan(project,spec,root/'plan')
            self.assertEqual(error.exception.code,'BATCH_SCENE_SETTINGS_GUID')

    def test_duplicate_scene_guid_at_another_path_refuses_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec,settings,moves=self.scene_fixture(root)
            raw=settings.read_text().replace('  m_configObjects:',f'''  - enabled: 0
    path: Assets/Scenes/Another.unity
    guid: {moves[0][2]}
  m_configObjects:''')
            settings.write_text(raw)
            with self.assertRaises(DevelopmentError) as error:plan(project,spec,root/'plan')
            self.assertEqual(error.exception.code,'BATCH_SCENE_SETTINGS_GUID')

    def test_native_job_explicitly_maps_scene_settings_presence_for_apply_and_recover(self):
        common=dict(project_root='/project',stage='/stage',plan_sha='a'*64,writes=[],preconditions=[])
        ordinary=_native_job(**common,mode='apply',spec={'steps':[]})
        self.assertIs(ordinary['hasSceneSettings'],False)
        self.assertNotIn('sceneSettings',ordinary)
        expectation=dict(path='ProjectSettings/EditorBuildSettings.asset',moves=[dict(source='a',target='b',guid='c'*32)])
        scene=_native_job(**common,mode='recover',scene_settings=expectation,spec={'steps':[]})
        self.assertIs(scene['hasSceneSettings'],True)
        self.assertEqual(scene['sceneSettings'],expectation)

    def test_scene_settings_preimage_change_blocks_apply_before_editor(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec,settings,moves=self.scene_fixture(root)
            result=plan(project,spec,root/'plan');settings.write_bytes(settings.read_bytes()+b'# later edit\n')
            with patch('grea.development.batch.editor_path',return_value=root/'Unity'),patch('grea.development.batch.native_lock'),patch('grea.development.batch.launch') as launch:
                with self.assertRaises(DevelopmentError) as error:apply(result['report'],root/'run',root/'Unity',result['planSha256'])
            self.assertEqual(error.exception.code,'BATCH_SOURCE_DRIFT');launch.assert_not_called()

    def test_scene_apply_reopens_editor_and_verifies_saved_postimage(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec,settings,moves=self.scene_fixture(root)
            source,target,guid=moves[0]
            write_json(spec,dict(schemaVersion=2,operation='batch',steps=[dict(kind='asset.move',source=source,target='Assets/Product/Scenes/EntryMoved.unity')]))
            result=plan(project,spec,root/'plan');data=json.loads(Path(result['report']).read_text())
            source_path=project/source;target_path=project/'Assets/Product/Scenes/EntryMoved.unity'
            expected_settings=settings.read_bytes().replace(('path: '+source).encode(),('path: '+target_path.relative_to(project).as_posix()).encode(),1)
            calls=[]

            def native_launch(editor,project_arg,stage,job,timeout):
                calls.append(job)
                if job['mode']=='apply':
                    target_path.write_bytes(source_path.read_bytes());source_path.unlink()
                    Path(str(target_path)+'.meta').write_bytes(Path(str(source_path)+'.meta').read_bytes())
                    Path(str(source_path)+'.meta').unlink()
                    settings.write_bytes(expected_settings)
                    observed=state(project,data['writeSet'])
                    rows=[dict(path=p,exists=v is not None,sha256=v['sha256'] if v else '',bytes=v['bytes'] if v else 0) for p,v in observed.items()]
                    return 0,dict(status='pending_editor_reopen',planSha256=result['planSha256'],files=rows)
                self.assertEqual(job['mode'],'verify')
                expected_preconditions={p:dict(path=p,exists=v is not None,sha256=v['sha256'] if v else '')
                    for p,v in {**{p:v for p,v in data['before'].items() if p not in data['writeSet']},**state(project,data['writeSet'])}.items()}
                self.assertEqual({row['path']:row for row in job['preconditions']},expected_preconditions)
                self.assertEqual(expected_preconditions[data['sceneSettings']['path']]['sha256'],data['sceneSettings']['expectedAfterSha256'])
                observed=state(project,data['writeSet'])
                rows=[dict(path=p,exists=v is not None,sha256=v['sha256'] if v else '',bytes=v['bytes'] if v else 0) for p,v in observed.items()]
                bound=data['sceneSettings'];expected=bound['expectedAfterSha256']
                readback=dict(path=bound['path'],status='verified',expectedSha256=expected,observedSha256=sha(settings.read_bytes()),movesVerified=True,moves=bound['moves'])
                return 0,dict(status='verified',planSha256=result['planSha256'],files=rows,sceneSettingsReadback=readback)

            with patch('grea.development.batch.editor_path',return_value=root/'Unity'),patch('grea.development.batch.native_lock'),patch('grea.development.batch.launch',side_effect=native_launch):
                applied=apply(result['report'],root/'run',root/'Unity',result['planSha256'])
            self.assertEqual(applied['status'],'verified')
            self.assertEqual(len(calls),2)
            self.assertTrue(calls[0]['hasSceneSettings']);self.assertTrue(calls[0]['requiresReopen'])
            self.assertEqual(calls[1]['mode'],'verify')
            self.assertEqual(applied['metrics']['editorStarts'],2)
            journal=json.loads(Path(applied['report']).read_text())
            self.assertTrue(journal['sceneSettingsGuardMatches'])

    def test_scene_postimage_and_recovery_guards_reject_extra_settings_changes(self):
        moves=[dict(source='Assets/Old/Start.unity',target='Assets/Game/Scenes/Start.unity',guid='a'*32)]
        expectation=dict(path='ProjectSettings/EditorBuildSettings.asset',beforeSha256='a'*64,
                         expectedAfterSha256='b'*64,moves=moves)
        native_after=dict(sceneSettingsReadback=dict(path=expectation['path'],status='verified',
                           expectedSha256='b'*64,observedSha256='b'*64,movesVerified=True,moves=moves))
        self.assertTrue(_scene_settings_guard(expectation,native_after,{expectation['path']:{'sha256':'b'*64}},'after'))
        self.assertFalse(_scene_settings_guard(expectation,native_after,{expectation['path']:{'sha256':'c'*64}},'after'))
        native_before=dict(sceneSettingsReadback=dict(path=expectation['path'],status='verified',
                            expectedSha256='a'*64,observedSha256='a'*64,movesVerified=True,moves=moves))
        self.assertTrue(_scene_settings_guard(expectation,native_before,{expectation['path']:{'sha256':'a'*64}},'before'))
        self.assertFalse(_scene_settings_guard(expectation,native_before,{expectation['path']:{'sha256':'d'*64}},'before'))

    def test_recovery_rejects_later_edit_before_any_editor_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project,spec=self.fixture(root);result=plan(project,spec,root/'plan')
            data=json.loads(Path(result['report']).read_text());tx=root/'tx';tx.mkdir();write_json(tx/'batch-plan.json',data)
            before={p:data['before'][p] for p in data['writeSet']}
            for p,v in before.items():
                if v:
                    dest=tx/'before'/p;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes((project/p).read_bytes())
            witnessed=state(project,data['writeSet']);rows=[dict(path=p,exists=v is not None,sha256=v['sha256'] if v else '',bytes=v['bytes'] if v else 0) for p,v in witnessed.items()]
            from grea.development.unity import identity
            write_json(tx/'journal.json',dict(contract='grea-development-batch-transaction/2',status='complete',projectRoot=str(project),planSha256=result['planSha256'],implementationSha256=identity(),writeSet=data['writeSet'],before=before,after=witnessed,unplannedPaths=[],native=dict(planSha256=result['planSha256'],files=rows)))
            (project/'Assets/Window.prefab').write_text('later user work')
            with patch('grea.development.batch.editor_path',return_value=root/'Unity'),patch('grea.development.batch.native_lock'),patch('grea.development.batch.launch') as launch:
                with self.assertRaises(DevelopmentError) as e:recover(tx,root/'recovery',root/'Unity')
            self.assertEqual(e.exception.code,'BATCH_LATER_EDIT');launch.assert_not_called()

    def test_json_exact_pointer_and_status_exit_contract(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();(root/'Assets').mkdir();write_json(root/'Assets/Keys.json',{'key':'old','description':'old'})
            step=dict(kind='text.key',assetPath='Assets/Keys.json',format='json-pointer',pointer='/key',before='old',after='new')
            data=json.loads(text_changes(root,dict(steps=[step]))['Assets/Keys.json'])
            self.assertEqual(data,dict(key='new',description='old'))
        stream=io.StringIO()
        with contextlib.redirect_stdout(stream):code=main(['nonsense'])
        self.assertEqual(code,3);self.assertEqual(json.loads(stream.getvalue())['status'],'blocked')
        with patch('grea.compat.develop_cli.dispatch',side_effect=DevelopmentError('NATIVE_FAILED','fixture','failed')):
            stream=io.StringIO()
            with contextlib.redirect_stdout(stream):code=main(['version'])
        self.assertEqual(code,2);self.assertEqual(json.loads(stream.getvalue())['status'],'failed')

    def test_unity_artifact_budget_is_explicit_and_keeps_regular_payload_limit(self):
        from grea.development.payload import verify_manifest
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();(root/'player').mkdir();raw=b'123456';(root/'player/data').write_bytes(raw)
            manifest=root/'artifact-manifest.json';write_json(manifest,dict(schemaVersion=1,artifactPolicy='grea-development-unity-build/2',files=[dict(path='player/data',bytes=6,sha256=sha(raw))]))
            with patch('grea.development.payload.FILE_BYTES',4),patch('grea.development.payload.BUILD_FILE_BYTES',8):
                with self.assertRaises(DevelopmentError):verify_manifest(root,manifest,'player')
                self.assertEqual(verify_manifest(root,manifest,'player',artifact=True)['bytes'],6)
                (root/'player/data').write_bytes(b'12345x')
                with self.assertRaises(DevelopmentError) as error:verify_manifest(root,manifest,'player',artifact=True)
                self.assertEqual(error.exception.code,'PAYLOAD_DRIFT')
