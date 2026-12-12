from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from grea.kernel.errors import DevelopmentError
from grea.kernel.io import encoded, load, read, sha, write_json
from grea.development.unity import apply, plan, validate_spec
from grea.development.unity_move_inspection import inspect_move
from .test_adoption import candidate


def unity_project(root):
    project=candidate(root)
    folders=(
        'Assets/Game',
        'Assets/Game/Content',
        'Assets/Game/Content/Data',
        'Assets/Game/Content/Data/Test',
    )
    for index,folder in enumerate(folders,1):
        (project/(folder+'.meta')).write_text(
            'fileFormatVersion: 2\nfolderAsset: yes\nguid: '+format(index,'032x')+'\n',
            encoding='utf-8')
    return project


class FolderMoveTests(unittest.TestCase):
    def test_plan_binds_complete_subtree_paths_hashes_and_folder_metas(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project=unity_project(root/'Unity');spec=root/'move.json'
            write_json(spec,dict(schemaVersion=1,operation='assets.move',directoryMoves=[dict(
                source='Assets/Game/Content/Data',target='Assets/Game/Scripts/Domain/Data')]))
            result=plan(project,spec,root/'preview')
            document=load(read(Path(result['report'])))
            rows=document['folderMoveManifest'][0]['entries']
            mapping={row['source']:row['target'] for row in rows}
            self.assertEqual(mapping['Assets/Game/Content/Data.meta'],'Assets/Game/Scripts/Domain/Data.meta')
            self.assertEqual(mapping['Assets/Game/Content/Data/Test/A.txt'],'Assets/Game/Scripts/Domain/Data/Test/A.txt')
            self.assertEqual(mapping['Assets/Game/Content/Data/Test/A.txt.meta'],'Assets/Game/Scripts/Domain/Data/Test/A.txt.meta')
            self.assertEqual(mapping['Assets/Game/Content/Data/Test'],'Assets/Game/Scripts/Domain/Data/Test')
            self.assertTrue(all(row.get('sha256') for row in rows if row['kind']!='folder'))
            self.assertEqual(result['status'],'planned')

    def test_rejects_occupied_targets_incomplete_subtree_meta_and_nested_moves(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project=unity_project(root/'Unity');spec=root/'move.json'
            write_json(spec,dict(schemaVersion=1,operation='assets.move',directoryMoves=[dict(
                source='Assets/Game/Content/Data',target='Assets/Game/Scripts/Domain/Data')]))
            occupied=project/'Assets/Game/Scripts/Domain/Data';occupied.mkdir(parents=True)
            with self.assertRaises(DevelopmentError) as error:plan(project,spec,root/'occupied')
            self.assertEqual(error.exception.code,'ASSET_MOVE_DESTINATION')
            occupied.rmdir();(project/'Assets/Game/Content/Data/Test.meta').unlink()
            with self.assertRaises(DevelopmentError) as error:plan(project,spec,root/'missing-meta')
            self.assertEqual(error.exception.code,'ASSET_MOVE_INCOMPLETE_META')
            (project/'Assets/Game/Content/Data/Test.meta').write_text(
                'fileFormatVersion: 2\nfolderAsset: yes\nguid: '+'0'*32+'\n',encoding='utf-8')
            write_json(spec,dict(schemaVersion=1,operation='assets.move',directoryMoves=[dict(
                source='Assets/Game/Content/Data',target='Assets/game/Domain/Data')]))
            with self.assertRaises(DevelopmentError) as error:plan(project,spec,root/'case-collision')
            self.assertEqual(error.exception.code,'ASSET_MOVE_CASE_COLLISION')
            with self.assertRaises(DevelopmentError):validate_spec(dict(schemaVersion=1,operation='assets.move',directoryMoves=[
                dict(source='Assets/Game/Content',target='Assets/Game/Archive'),
                dict(source='Assets/Game/Content/Data',target='Assets/Game/Other')]))

    def test_explicit_budget_is_bounded_and_applies_to_whole_manifest(self):
        from grea.development.unity import move_limits
        self.assertEqual(move_limits({}), (10000, 256*1024**2))
        for budget in ({'maxBytes':True}, {'maxEntries':100001}, {'maxBytes':4*1024**3+1}, {'other':1}):
            with self.assertRaises(DevelopmentError):
                validate_spec(dict(schemaVersion=1,operation='assets.move',moveBudget=budget,
                    directoryMoves=[dict(source='Assets/Old',target='Assets/New')]))
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project=unity_project(root/'Unity');spec=root/'move.json'
            document=dict(schemaVersion=1,operation='assets.move',moveBudget={'maxEntries':1},
                directoryMoves=[dict(source='Assets/Game/Content/Data',target='Assets/Game/Scripts/Domain/Data')])
            write_json(spec,document)
            with self.assertRaises(DevelopmentError) as error:plan(project,spec,root/'tiny')
            self.assertEqual(error.exception.code,'ASSET_MOVE_BUDGET')
            document['moveBudget']={'maxEntries':50000,'maxBytes':2*1024**3};write_json(spec,document)
            self.assertEqual(plan(project,spec,root/'large')['status'],'planned')

    def test_folder_scene_move_pins_build_settings_postimage(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project=unity_project(root/'Unity');spec=root/'move.json'
            scene=project/'Assets/Game/Content/Data/Test/Entry.unity';scene.write_text('scene')
            Path(str(scene)+'.meta').write_text('fileFormatVersion: 2\nguid: '+'a'*32+'\n')
            settings=project/'ProjectSettings/EditorBuildSettings.asset'
            settings.write_text('%YAML 1.1\nEditorBuildSettings:\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Game/Content/Data/Test/Entry.unity\n    guid: '+'a'*32+'\n  m_configObjects: {}\n')
            write_json(spec,dict(schemaVersion=1,operation='assets.move',directoryMoves=[dict(
                source='Assets/Game/Content/Data',target='Assets/Game/Scenes')]))
            result=plan(project,spec,root/'plan');data=load(read(Path(result['report'])))
            expected=settings.read_bytes().replace(b'Assets/Game/Content/Data/',b'Assets/Game/Scenes/')
            self.assertEqual(data['sceneSettings']['expectedAfterSha256'],sha(expected))
            self.assertIn('ProjectSettings/EditorBuildSettings.asset',data['writableRoots'])
            self.assertEqual(data['sceneSettings']['moves'][0]['guid'],'a'*32)

    def test_apply_checkpoints_verified_before_images_before_native_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();project=unity_project(root/'Unity');spec=root/'move.json'
            write_json(spec,dict(schemaVersion=1,operation='assets.move',directoryMoves=[dict(
                source='Assets/Game/Content/Data',target='Assets/Game/Scripts/Domain/Data')]))
            result=plan(project,spec,root/'preview')
            plan_data=load(read(Path(result['report'])))
            observed=[]

            def native_run(editor, target, stage, mode, native_plan, timeout):
                journal=load(read(stage/'journal.json'))
                observed.append((mode,journal.get('status'),journal.get('checkpoint')))
                self.assertEqual(journal.get('checkpoint'),'source-bytes-verified')
                if mode=='apply':
                    self.assertEqual(journal.get('status'),'before-images-complete')
                    source=target/'Assets/Game/Content/Data';destination=target/'Assets/Game/Scripts/Domain/Data'
                    destination.parent.mkdir(parents=True);shutil.move(str(source),str(destination))
                    shutil.move(str(target/'Assets/Game/Content/Data.meta'),str(target/'Assets/Game/Scripts/Domain/Data.meta'))
                else:
                    self.assertEqual(journal.get('status'),'native-apply-complete-pending-reopen')
                return dict(status='verified',planSha256=sha(encoded(native_plan)),moves=[],moveIdentities=[])

            with patch('grea.development.unity.editor_path',return_value=root/'UnityEditor'), \
                 patch('grea.development.unity.native_lock'), patch('grea.development.unity.run',side_effect=native_run):
                applied=apply(result['report'],root/'transaction',root/'UnityEditor',result['planSha256'])
            before=Path(applied['transaction'])/'before/Assets/Game/Content/Data/Test/A.txt'
            self.assertEqual(before.read_bytes(),b'old')
            self.assertEqual(observed,[('apply','before-images-complete','source-bytes-verified'),
                                       ('verify','native-apply-complete-pending-reopen','source-bytes-verified')])
            self.assertEqual(applied['status'],'verified')
            inspection = inspect_move(applied['transaction'], result['planSha256'])
            self.assertEqual(inspection['classification'], 'matches_completed_move')

    def test_interrupted_move_inspects_verified_images_before_replan(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            project = unity_project(root / 'Unity')
            source = 'Assets/Game/Content/Data/Test/A.txt'
            target = 'Assets/Game/Scripts/A.txt'
            spec = root / 'move.json'
            write_json(spec, dict(schemaVersion=1, operation='assets.move',
                                  moves=[dict(source=source, target=target)]))
            planned = plan(project, spec, root / 'preview')
            transaction = root / 'transaction'
            with patch('grea.development.unity.editor_path', return_value=root / 'UnityEditor'), \
                 patch('grea.development.unity.native_lock'), \
                 patch('grea.development.unity.run', side_effect=RuntimeError('interrupted before moving')):
                with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                    apply(planned['report'], transaction, root / 'UnityEditor', planned['planSha256'])

            journal = (transaction / 'journal.json').read_bytes()
            report = inspect_move(transaction, planned['planSha256'])
            self.assertEqual(report['classification'], 'safe_to_replan')
            self.assertEqual(report['beforeImageCount'], 2)
            self.assertEqual((transaction / 'journal.json').read_bytes(), journal)
            self.assertFalse((project / target).exists())

            (project / target).parent.mkdir(exist_ok=True)
            (project / source).rename(project / target)
            report = inspect_move(transaction, planned['planSha256'])
            self.assertEqual(report['classification'], 'review_required')
            self.assertEqual(report['changedPaths'], [source, target])
            self.assertTrue((project / (source + '.meta')).is_file())

            (transaction / 'before' / (source + '.meta')).write_text('changed')
            report = inspect_move(transaction, planned['planSha256'])
            self.assertEqual(report['invalidBeforeImages'], [source + '.meta'])
            with self.assertRaises(DevelopmentError) as error:
                inspect_move(transaction, '0' * 64)
            self.assertEqual(error.exception.code, 'UNITY_MOVE_INSPECTION_PLAN')


if __name__=='__main__':unittest.main()
