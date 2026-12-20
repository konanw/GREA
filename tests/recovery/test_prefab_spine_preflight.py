import tempfile
import unittest
from pathlib import Path
from io import BytesIO
from PIL import Image
from grea.recovery.assets.spine import binary_version,atlas_pages,recover_closures,link_source_inputs
from grea.recovery.targets.prefabs import plan_prefabs
from grea.recovery.editor.preflight import classify_log, validate_progress
from grea.recovery.io import sha
from grea.recovery.sources.compiled import ParseError


class BoundaryTests(unittest.TestCase):
    def test_prefab_roots_and_cross_graph_node_reference(self):
        nodes=[dict(sourceId='a#1',parent=None),dict(sourceId='a#2',parent='a#1'),
               dict(sourceId='b#1',parent=None),dict(sourceId='scene#1',parent=None,sourceType='cc.Scene')]
        plans,gaps=plan_prefabs(dict(nodes=nodes),[])
        self.assertEqual([p['sourceId'] for p in plans],['a','b']);self.assertEqual(plans[0]['nodeCount'],2)
        plans,gaps=plan_prefabs(dict(nodes=nodes),[dict(sourceId='a#3',node='a#2',target='b#1')])
        self.assertEqual([p['sourceId'] for p in plans],['b']);self.assertEqual(gaps[0]['code'],'PREFAB_EXTERNAL_NODE_REFERENCE')
        nodes.append(dict(sourceId='b#4',parent=None));plans,gaps=plan_prefabs(dict(nodes=nodes),[])
        self.assertEqual(gaps[0]['code'],'PREFAB_ROOT_BOUNDARY')

    def test_unity_project_revision_normalization_is_exact(self):
        from grea.recovery.targets.common import normalized_unity_version
        raw=b'm_EditorVersion: 6000.7.1f1\nm_EditorVersionWithRevision: 6000.7.1f1 (770e33f6875c)\n'
        self.assertTrue(normalized_unity_version(raw,'6000.7.1f1'))
        self.assertFalse(normalized_unity_version(raw.replace(b'6000.7.1f1',b'6000.5.0f1'),'6000.7.1f1'))
        self.assertFalse(normalized_unity_version(raw+b'unknown: edit\n','6000.7.1f1'))
        self.assertFalse(normalized_unity_version(raw+b'm_EditorVersion: 6000.7.1f1\n','6000.7.1f1'))

    def test_settings_the_editor_completes_must_keep_what_the_project_chose(self):
        from grea.recovery.targets.common import completed_player_settings
        raw=(b'%YAML 1.1\nPlayerSettings:\n  companyName: GreaRecovery\n  productName: Recovered-main\n  defaultScreenWidth: 1920\n'
             b'  apiCompatibilityLevelPerPlatform:\n    Android: 6\n    Standalone: 3\n  activeInputHandler: 0\n')
        self.assertTrue(completed_player_settings(raw))
        for kept,changed in [(b'Standalone: 3',b'Standalone: 6'),(b'activeInputHandler: 0',b'activeInputHandler: 1'),
                             (b'GreaRecovery',b'Someone'),(b'Recovered-main',b'Renamed')]:
            self.assertFalse(completed_player_settings(raw.replace(kept,changed)),changed)
        self.assertFalse(completed_player_settings(b'\xff'))

    def test_multiple_source_layouts_are_both_handoff_without_axis_guess(self):
        from grea.recovery.targets.common import reject_layout_conflicts
        rows=[dict(sourceId='a#1',node='a#0',type='cc.Layout',layoutType=2,convertible=True,nativeType='cc.Layout'),
              dict(sourceId='a#2',node='a#0',type='cc.Layout',layoutType=1,convertible=True,nativeType='cc.Layout'),
              dict(sourceId='b#1',node='b#0',type='cc.Layout',layoutType=3,convertible=True,nativeType='cc.Layout')]
        gaps=reject_layout_conflicts(rows)
        self.assertEqual({g['sourceId'] for g in gaps},{'a#1','a#2'})
        self.assertFalse(rows[0]['convertible']);self.assertFalse(rows[1]['convertible'])
        self.assertTrue(rows[2]['convertible'])
        self.assertEqual([r['layoutType'] for r in rows],[2,1,3])

    def test_creator38_skeleton_page_is_found_behind_its_texture_and_in_another_bundle(self):
        """In Creator 3.8 a texture names a picture, and the bundle that shares it may not be the one that ships it."""
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();folders={name:root/name for name in ('main','shared')}
            for folder in folders.values():folder.mkdir()
            (folders['main']/'s.bin').write_bytes(b'\x02h\x073.8.99'+b'original-skeleton-body')
            for folder,color in [('main',(4,7,8,255)),('shared',(4,7,8,255))]:
                png=BytesIO();Image.new('RGBA',(2,2),color).save(png,format='PNG');(folders[folder]/'p.png').write_bytes(png.getvalue())
            atlas='\npage.png\nsize: 2,2\nformat: RGBA8888\nregion\n  rotate: false\n'
            texture=dict(root=0,instances=[dict(__type__='cc.Texture2D',data=dict(image={'__uuid__':'p'}))])
            def closed(*assets):
                manifest=dict(bundle='main',sourceProfile='cocos-3.8.7-bundle',sourceRoots={k:str(v) for k,v in folders.items()},
                    assets=[dict(sourceId='main:s',bundle='main',key='s',kind='sp.SkeletonData',native='s.bin',document=dict(instances=[
                        dict(__type__='sp.SkeletonData',_atlasText=atlas,textureNames=['page.png'],textures=[{'__uuid__':'t'}])])),*assets],
                    inputs=[dict(bundle=name,path=p.name,sha256=sha(p.read_bytes())) for name,folder in folders.items() for p in folder.iterdir()])
                return recover_closures(manifest,Path(tempfile.mkdtemp(dir=root))/'out')['skeletons'][0]
            page=dict(sourceId='main:t',bundle='main',key='t',kind='cc.Texture2D',native=None,document=texture)
            listed=dict(sourceId='main:p',bundle='main',key='p',kind=None,native=None,document=None)
            image=lambda bundle,native='p.png',key='p':dict(sourceId=bundle+':'+key,bundle=bundle,key=key,kind='cc.ImageAsset',native=native,document={})
            self.assertEqual(closed(page,image('main'))['status'],'closure_recovered')
            self.assertEqual(closed(page,listed,image('shared'))['status'],'closure_recovered')
            self.assertEqual(closed(page,listed)['reason'],'COCOS3_IMAGE_EDGE')
            # A texture stored outside a pack lists its levels; only one level is one picture.
            levels=lambda *names:dict(page,document=dict(root=0,instances=[dict(__type__='cc.Texture2D',data=dict(base='2,2,0,0,0,0',mipmaps=list(names)))]))
            packed='1a2b3c4d5'
            self.assertEqual(closed(levels(packed),image('main',key=packed))['status'],'closure_recovered')
            self.assertEqual(closed(levels(packed,packed),image('main',key=packed))['reason'],'COCOS3_IMAGE_EDGE')
            # Two bundles ship different files for it: neither is picked.
            self.assertEqual(closed(page,listed,image('shared'),dict(image('other'),native='q.png'))['reason'],'COCOS3_IMAGE_EDGE')

    def test_spine_explicit_page_closure_and_missing_texture(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source=root/'source';source.mkdir()
            binary=b'\x02h\x073.8.99'+b'original-skeleton-body';(source/'s.bin').write_bytes(binary)
            png=BytesIO();Image.new('RGBA',(2,2),(4,7,8,255)).save(png,format='PNG');(source/'t.png').write_bytes(png.getvalue())
            atlas='\npage.png\nsize: 2,2\nformat: RGBA8888\nregion\n  rotate: false\n'
            self.assertEqual(binary_version(binary),'3.8.99');self.assertIsNone(binary_version(b'bad'))
            with self.assertRaises(ParseError):atlas_pages('../page.png\nsize: 2,2')
            skeleton=dict(sourceId='main:s',bundle='main',kind='sp.SkeletonData',native='s.bin',document=dict(instances=[
                dict(__type__='sp.SkeletonData',_atlasText=atlas,textureNames=['page.png'],textures=[{'__uuid__':'t'}])]))
            texture=dict(sourceId='main:t',bundle='main',kind='cc.Texture2D',native='t.png')
            manifest=dict(bundle='main',sourceRoots={'main':str(source)},assets=[skeleton,texture],inputs=[
                dict(bundle='main',path=p.name,sha256=sha(p.read_bytes())) for p in source.iterdir()])
            result=recover_closures(manifest,root/'out');self.assertEqual(result['closed'],1)
            row=result['skeletons'][0];self.assertEqual(row['runtime'],'not_installed')
            self.assertTrue(all(f['path'].startswith('Assets/Game/Content/Spine/') for f in row['files']),row['files'])
            files={Path(f['path']).name:root/'out'/f['path'] for f in row['files']}
            self.assertEqual(next(p for n,p in files.items() if n.endswith('.skel38.bytes')).read_bytes(),binary);self.assertEqual(next(p for n,p in files.items() if n.endswith('.atlas.bytes')).read_text(),atlas)
            inputs=[dict(path='native/s.bin',suffix='.bin',sha256=sha(binary),disposition='unconverted'),
                    dict(path='native/a.atlas',suffix='.atlas',sha256=sha(atlas.encode()),disposition='unconverted'),
                    dict(path='native/other.bin',suffix='.bin',sha256=sha(b'other'),disposition='unconverted')]
            coverage=link_source_inputs(inputs,result)
            self.assertEqual(coverage['sourceInputsMatched'],2)
            self.assertEqual(coverage['sourceInputsByRole'],{'atlas':1,'skeleton':1})
            self.assertEqual(coverage['sourceInputsByDisposition'],{'unconverted':2})
            self.assertEqual(coverage['nativeValidation'],'not_run')
            self.assertEqual([x['disposition'] for x in inputs],['unconverted']*3)
            for item in inputs[:2]:
                link,=item['spineClosureRepresentations'];path=root/'out'/link['path']
                self.assertEqual(sha(path.read_bytes()),link['sha256'])
                self.assertEqual(link['match'],'source-byte-sha256')
            self.assertNotIn('spineClosureRepresentations',inputs[2])
            incomplete={'skeletons':[dict(row,status='needs_action')]}
            unmatched=[dict(suffix='.bin',sha256=sha(binary))]
            self.assertEqual(link_source_inputs(unmatched,incomplete)['sourceInputsMatched'],0)
            self.assertNotIn('spineClosureRepresentations',unmatched[0])
            inline={'skeleton':{'spine':'3.8-from-4.2.43'},'bones':[{'name':'root'}],'slots':[],'skins':{},'animations':{}}
            skeleton['native']=None;skeleton['document']['instances'][0]['_skeletonJson']=inline
            result=recover_closures(manifest,root/'inline')
            self.assertEqual(result['closed'],1);row=result['skeletons'][0]
            self.assertEqual(row['skeletonVersion'],'3.8-from-4.2.43')
            self.assertEqual(row['runtimeCompatibility'],'not_validated');self.assertIsNone(row['sourceNativeSha256'])
            path=next(f['path'] for f in row['files'] if f['path'].endswith('.json38.bytes'))
            import json
            self.assertEqual(json.loads((root/'inline'/path).read_text()),inline)
            from grea.recovery.io import finish
            from unittest.mock import patch
            finish(root/'inline',dict(schemaVersion=1,diagnostics=[]))
            with patch('grea.recovery.assets.spine.open_texture',side_effect=AssertionError('pixel decode repeated')):
                reused=recover_closures(manifest,root/'reused',previous=(root/'inline',sha((root/'inline/manifest.json').read_bytes())))
            self.assertEqual(reused['closed'],1,reused);self.assertEqual(reused['decodedPages'],0);self.assertEqual(reused['reusedPages'],1)
            obj=skeleton['document']['instances'][0]
            obj['_atlasText']=atlas.replace('page.png','鹅.png').replace('region','中文区域')
            obj['textureNames']=['鹅.png'];skeleton['logicalPath']='Spine/木板'
            chinese=recover_closures(manifest,root/'pinyin');self.assertEqual(chinese['closed'],1)
            paths=[f['path'] for f in chinese['skeletons'][0]['files']]
            from grea.recovery.layout.casing import HAN
            self.assertFalse(any(HAN.search(p) for p in paths))
            atlas_path=next(p for p in paths if p.endswith('.atlas.bytes'))
            atlas_text=(root/'pinyin'/atlas_path).read_text()
            self.assertIn('中文区域',atlas_text)
            self.assertEqual(atlas_pages(atlas_text),['E.png'])
            self.assertTrue((root/'pinyin'/Path(atlas_path).parent/'E.png').is_file())
            changed=[dict(suffix='.atlas',sha256=sha(obj['_atlasText'].encode()))]
            self.assertEqual(link_source_inputs(changed,chinese)['sourceInputsMatched'],1)
            exported,=changed[0]['spineClosureRepresentations']
            self.assertEqual(exported['sha256'],sha((root/'pinyin'/atlas_path).read_bytes()))
            self.assertNotEqual(exported['sha256'],changed[0]['sha256'])
            finish(root/'pinyin',dict(schemaVersion=1,diagnostics=[]))
            with patch('grea.recovery.assets.spine.open_texture',side_effect=AssertionError('pixel decode repeated')):
                chinese_reuse=recover_closures(manifest,root/'pinyin-reuse',previous=(root/'pinyin',sha((root/'pinyin/manifest.json').read_bytes())))
            self.assertEqual(chinese_reuse['closed'],1,chinese_reuse)
            manifest['assets']=[skeleton];result=recover_closures(manifest,root/'missing')
            self.assertEqual(result['unresolved'],1);self.assertEqual(result['skeletons'][0]['reason'],'SPINE_TEXTURE_MISSING')

    def test_startup_access_warning_does_not_claim_license_failure(self):
        result=classify_log('attempt to write a readonly database\nConnection invalid\nAccess token is unavailable\nSuccessfully resolved entitlement details')
        self.assertEqual(result['findings'][0]['code'],'HOST_CACHE_OR_IPC_ACCESS_SUSPECTED')
        self.assertEqual(result['findings'][0]['confidence'],'inference');self.assertFalse(result['engineInitialized'])
        self.assertNotIn('LICENSE_ENTITLEMENT_NOT_CONFIRMED',[r['code'] for r in result['findings']])
        good=classify_log('Initialize engine version: 6000.7.1f1\nSuccessfully resolved entitlement details')
        self.assertEqual(good['findings'],[])
        error=classify_log('TMP_ESSENTIAL_IMPORT_INCOMPLETE: required files absent')
        self.assertEqual(error['findings'][0]['code'],'TMP_ESSENTIAL_IMPORT_INCOMPLETE')

    def test_progress_is_bound_to_exact_plan_and_never_authorizes_resume(self):
        progress=dict(schemaVersion=1,phase='textures',status='budget_exhausted',planSha256='a'*64,
                      processed=128,total=5179,elapsedSeconds=5.2,nativeResumeSupported=False)
        self.assertEqual(validate_progress(progress,'a'*64)['status'],'budget_exhausted')
        self.assertEqual(validate_progress(dict(progress,phase='texture-metadata',status='running'),'a'*64)['phase'],'texture-metadata')
        with self.assertRaises(ValueError):validate_progress(dict(progress,phase='invented-phase'),'a'*64)
        for change in [dict(planSha256='b'*64),dict(processed=5180),dict(elapsedSeconds=float('inf')),
                       dict(schemaVersion=True),dict(nativeResumeSupported=True),dict(phase='unknown')]:
            with self.assertRaises(ValueError):validate_progress(dict(progress,**change),'a'*64)
        observed=classify_log("Initialize engine version: 6000.7.1f1\nImported 'GUID: a'\n")
        self.assertEqual(observed['findings'][0]['code'],'NATIVE_IMPORT_COMPLETION_NOT_RECORDED')
        self.assertFalse(observed['converterCompletionRecorded'])


if __name__=='__main__':unittest.main()
