import copy
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
import math
from grea.recovery.assets.animation import CHANNEL_TOLERANCE,module_report,normalize_clip,plan_clips,sample,verify_native
from grea.recovery.io import write_json,read,load,finish
from grea.recovery.sources.compiled import ParseError
from grea.recovery.targets import unity


def base():
    return dict(__type__='cc.AnimationClip',_name='Synthetic finite UI',_duration=1,sample=30,curveData=dict(paths={'child':dict(props={
        'x':[dict(frame=0,value=10),dict(frame=1,value=30)],
        'scale':[dict(frame=0,value=[1,1,1],curve='constant'),dict(frame=1,value=[2,3,1])],
        'opacity':[dict(frame=0,value=0),dict(frame=1,value=255)]})}),events=[dict(frame=.5,func='reward',params=['item',2])])


def ir_for(clip):
    owner='fixture:scene';root=f'{owner}#2';child=f'{owner}#3';anim=f'{root}/components/0'
    def node(sid,name,parent,children,components=None):return dict(sourceId=sid,name=name,parent=parent,children=children,components=components or [],position=[0,0,0],scale=[1,1,1],rotation=[0,0,0,1],size=[100,100],anchor=[.5,.5],active=True,color=[255]*4,opacity=255)
    c,g=normalize_clip(clip,'source:clip','fixture.anim#instances/0')
    return dict(schemaVersion=1,sourceProfile='cocos-2.4.15-project',sourceRoots={},sourceLocations={},aliases={},
        nodes=[node(root,'Root',None,[child],[anim]),node(child,'child',root,[])],assets=[],spriteFrames=[],bitmapFonts=[],materials=[],diagnostics=g,
        animationSchemaVersion=1,animationClips=[c],components=[dict(sourceId=anim,node=root,type='cc.Animation',clips=['source:clip'],enabled=True,materials=[])])


def codes(ir):
    """Diagnostic codes other than the source event contract every base() clip carries."""
    return {d['code'] for d in ir['diagnostics']}-{'ANIMATION_EVENT_BINDING_REQUIRED'}


def write_ir_fixture(root, ir, source_clip):
    """Write an owning stage manifest and a source-pinned Cocos 2.4 fixture manifest."""
    ir_dir = Path(root) / 'ir'
    ir_dir.mkdir(parents=True, exist_ok=True)
    source_root = ir_dir / 'synthetic-source'
    source_root.mkdir(exist_ok=True)
    bundle_root = str(source_root.resolve())
    clip_source = ir.setdefault('sourceNames', {}).setdefault(
        'source:clip', {'bundle': 'fixture', 'logicalPath': 'Anim/Synthetic'})
    ir['sourceRoots'] = {'fixture': bundle_root, clip_source['bundle']: bundle_root}
    scene_objects = [
        {'__type__': 'cc.SceneAsset', '_name': 'SyntheticScene', 'scene': {'__id__': 1}},
        {'__type__': 'cc.Scene', '_name': 'SyntheticScene', 'children': [{'__id__': 2}], '_active': True},
        {'__type__': 'cc.Node', '_name': 'Root', '_parent': {'__id__': 1}, '_children': [{'__id__': 3}],
         '_components': [{'__id__': 4}], '_trs': [0, 0, 0, 0, 0, 0, 1, 1, 1, 1], '_active': True},
        {'__type__': 'cc.Node', '_name': 'child', '_parent': {'__id__': 2}, '_children': [], '_components': [],
         '_trs': [0, 0, 0, 0, 0, 0, 1, 1, 1, 1], '_active': True},
        {'__type__': 'cc.Animation', '_clips': [{'__uuid__': 'synthetic-animation-uuid'}],
         '_defaultClip': None, '_playOnLoad': False, 'node': {'__id__': 2}},
    ]
    source_manifest = {
        'schemaVersion': 1, 'sourceProfile': ir['sourceProfile'], 'sourceVersion': '2.4.15',
        'sourceRoots': ir['sourceRoots'], 'bundle': 'fixture', 'sourceRoot': bundle_root,
        'assets': [
            {'sourceId': 'fixture:scene', 'bundle': 'fixture', 'key': 'synthetic-scene-uuid',
             'kind': 'cc.SceneAsset', 'logicalPath': 'Scenes/Synthetic',
             'document': {'instances': scene_objects, 'root': 0}},
            {'sourceId': 'source:clip', 'bundle': clip_source['bundle'], 'key': 'synthetic-animation-uuid',
             'kind': 'cc.AnimationClip', 'logicalPath': clip_source['logicalPath'],
             'document': {'instances': [copy.deepcopy(source_clip)], 'root': 0}},
        ],
        'selection': ['fixture:scene', 'source:clip'], 'inputs': [], 'evidenceFiles': ir.get('evidenceFiles',[]),
    }
    source_path = ir_dir / 'source-manifest.json'
    write_json(source_path, source_manifest)
    ir['sourceManifestPath'] = str(source_path.resolve())
    ir['sourceManifestSha256'] = hashlib.sha256(read(source_path)).hexdigest()
    ir_path = ir_dir / 'ir.json'
    write_json(ir_path, ir)
    finish(ir_dir, dict(schemaVersion=1, diagnostics=[]))
    return ir_path



class AnimationTests(unittest.TestCase):
    def test_creator24_single_pose_clips_keep_frame_zero_bindings(self):
        for duration in ({}, {'_duration': 0}):
            with self.subTest(duration=duration):
                clip = dict(
                    __type__='cc.AnimationClip', _name='Single pose', sample=24, **duration,
                    curveData={'paths': {'child': {'props': {
                        'active': [{'frame': 0, 'value': False}],
                        'opacity': [{'frame': 0, 'value': 128}],
                        'position': [{'frame': 0, 'value': [10, -150, 0]}],
                    }}}})
                ir = ir_for(clip)
                self.assertEqual(ir['diagnostics'], [])
                motions, gaps = plan_clips(ir, 'fixture', unity.PROFILE)
                self.assertEqual(gaps, [])
                motion, = motions
                self.assertTrue(motion['convertible'])
                self.assertEqual(motion['duration'], 0)
                tracks = {track['nativeProperty']: track for track in motion['tracks']}
                self.assertEqual(tracks['m_IsActive']['probes'], [{'time': 0, 'value': 0}])
                self.assertEqual(tracks['m_Alpha']['probes'], [{'time': 0, 'value': 128 / 255}])
                self.assertEqual(tracks['m_AnchoredPosition.y']['probes'], [{'time': 0, 'value': -150}])

    def test_complete_position_vectors_keep_creator_parent_pivot_space(self):
        from grea.recovery.prefab.static.prefab_static_animation import plan_source_asset_animation_clips

        clip = base()
        props = clip['curveData']['paths']['child']['props']
        props['position'] = [dict(frame=0, value=[10, 42, 0]), dict(frame=1, value=[30, 58, 4])]
        del props['x']
        clip['curveData']['paths']['other'] = dict(props={'y': [dict(frame=0, value=5), dict(frame=1, value=20)]})
        ir = ir_for(clip)
        extra = dict(ir['nodes'][1], name='other', sourceId='fixture:scene#4')
        ir['nodes'].append(extra)
        ir['nodes'][0]['children'].append(extra['sourceId'])
        owned, gaps = plan_clips(ir, 'fixture', unity.PROFILE)
        self.assertEqual(gaps, [])
        asset = plan_source_asset_animation_clips(ir, ['source:clip'], unity.PROFILE)
        for spec in (owned[0], asset['clips'][0]):
            tracks = {(track['path'], track['property']): track for track in spec['tracks']}
            for axis in 'xyz':
                track = tracks['child', 'position.' + axis]
                self.assertEqual((track['nativeType'], track['nativeProperty']), ('Transform', 'm_LocalPosition.' + axis))
            self.assertEqual(sample(tracks['child', 'position.y']['keys'], .5), 50)
            scalar = tracks['other', 'position.y']
            self.assertEqual((scalar['nativeType'], scalar['nativeProperty']), ('RectTransform', 'm_AnchoredPosition.y'))

    def test_real_semantic_intervals_scale_step_opacity_units_and_event_contract(self):
        ir=ir_for(base());a,_=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertEqual(len(a[0]['tracks']),5)
        x=next(t for t in a[0]['tracks'] if t['property']=='position.x');self.assertEqual(sample(x['keys'],.25),15)
        scale=next(t for t in a[0]['tracks'] if t['property']=='scale.x');self.assertEqual(sample(scale['keys'],.999),1);self.assertEqual(sample(scale['keys'],1),2)
        alpha=next(t for t in a[0]['tracks'] if t['property']=='opacity');self.assertEqual(alpha['keys'][-1]['value'],1)
        self.assertFalse(a[0]['autoPlay']);self.assertEqual(a[0]['events'][0]['binding'],'manual-only');self.assertFalse(a[0]['events'][0]['executed'])

    def test_unknown_easing_loop_keytime_and_property_never_silently_linearized(self):
        doc=base();doc['wrapMode']=22;doc['curveData']['paths']['child']['props']['x'][0]['curve']='bounceOut'
        doc['curveData']['paths']['child']['props']['skewX']=[dict(frame=0,value=90)]
        ir=ir_for(doc);a,g=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertFalse(a[0]['convertible']);self.assertNotIn('position.x',[t['property'] for t in a[0]['tracks']])
        self.assertTrue({'ANIMATION_TIMING_UNSUPPORTED','ANIMATION_INTERPOLATION_UNSUPPORTED','ANIMATION_PROPERTY_UNSUPPORTED'}<={d['code'] for d in ir['diagnostics']})
        for times in [[0,0],[.5,.4],[0,2]]:
            doc=base();doc['curveData']['paths']['child']['props']['x']=[dict(frame=t,value=0) for t in times]
            ir=ir_for(doc);self.assertFalse(any(t['property']=='position.x' for t in ir['animationClips'][0]['tracks']))

    def test_native_node_visibility_tracks_hold_and_reject_non_booleans(self):
        doc=base()
        child=doc['curveData']['paths']['child']['props']
        child['active']=[dict(frame=.25,value=False),dict(frame=.5,value=True),dict(frame=.75,value=False)]
        ir=ir_for(doc)
        u,_=plan_clips(ir,'fixture',unity.PROFILE)
        for plan,kind,prop in ((u,'GameObject','m_IsActive'),):
            track=next(t for t in plan[0]['tracks'] if t['property']=='active')
            self.assertEqual((track['nativeType'],track['nativeProperty']),(kind,prop))
            self.assertEqual([sample(track['keys'],t) for t in (0,.49,.5,.6,.75,1)],[0,0,1,1,0,0])
            self.assertTrue(all(k['interpolation']=='step' for k in track['keys']))
        child['active'][0]['value']=0
        bad=ir_for(doc)
        self.assertIn('ANIMATION_INVALID_BOOLEAN',[gap['code'] for gap in bad['diagnostics']])
        self.assertFalse(any(t['property']=='active' for t in bad['animationClips'][0]['tracks']))

    def test_delayed_opacity_and_scale_hold_source_value_before_first_key(self):
        clip = base()
        child = clip['curveData']['paths']['child']['props']
        child['opacity'] = [dict(frame=.25, value=0), dict(frame=.75, value=255)]
        child['scale'] = [dict(frame=.25, value=[.5, .5, 1], curve='sineOut'),
                          dict(frame=.75, value=[1, 1, 1])]
        ir = ir_for(clip)
        motions, gaps = plan_clips(ir, 'fixture', unity.PROFILE)
        self.assertEqual(gaps, [])
        self.assertNotIn('ANIMATION_START_UNSUPPORTED', [gap['code'] for gap in ir['diagnostics']])
        tracks = {t['property']: t['keys'] for t in motions[0]['tracks']}
        self.assertEqual([sample(tracks['opacity'], t) for t in (0, .2, .5, .75, 1)], [0, 0, .5, 1, 1])
        self.assertEqual([sample(tracks['scale.x'], t) for t in (0, .2, .75, 1)], [.5, .5, 1, 1])
        self.assertAlmostEqual(sample(tracks['scale.x'], .5), .85355339, delta=.001)
        self.assertTrue(tracks['scale.x'][0]['generated'])

    def test_missing_ambiguous_targets_overlapping_channels_and_layout_conflicts(self):
        from grea.recovery.assets.animation import handoff_task
        ownerless=ir_for(base());ownerless['components']=[]
        motions,gaps=plan_clips(ownerless,'fixture',unity.PROFILE)
        self.assertTrue(motions[0]['assetOnly'] and motions[0]['convertible'])
        self.assertEqual(handoff_task(motions,gaps)['sourceRefs'],['source:clip@source-asset'])
        self.assertEqual([g['code'] for g in gaps],['ANIMATION_OWNER_MISSING'])
        ir=ir_for(base());ir['nodes'][1]['name']='different';a,g=plan_clips(ir,'fixture',unity.PROFILE);self.assertFalse(a[0]['convertible']);self.assertTrue(g)
        ir=ir_for(base());owner=ir['nodes'][0]['sourceId'].split('#',1)[0];other=f'{owner}#4'
        ir['nodes'][0]['children']=[ir['nodes'][1]['sourceId'],other]
        n=dict(ir['nodes'][1],sourceId=other);ir['nodes'].append(n)
        a,g=plan_clips(ir,'fixture',unity.PROFILE);self.assertFalse(a[0]['convertible'])
        doc=base();doc['curveData']['paths']['child']['props']['position']=[dict(frame=0,value=[0,0,0]),dict(frame=1,value=[1,1,0])]
        a,g=plan_clips(ir_for(doc),'fixture',unity.PROFILE);self.assertTrue(any(d['code']=='ANIMATION_CHANNEL_COLLISION' for d in g))

    def test_layout_and_widget_override_only_the_axes_creator_overrides(self):
        def plan(component):
            ir=ir_for(base());ir['components'].append(dict(sourceId='fixture:scene#2/components/1',enabled=True,**component))
            motions,gaps=plan_clips(ir,'fixture',unity.PROFILE)
            return next((t for t in motions[0]['tracks'] if t['property']=='position.x'),None),[g['code'] for g in gaps]
        root,child='fixture:scene#2','fixture:scene#3'
        # A horizontal Layout re-lays out x on every child POSITION_CHANGED; ALWAYS widgets align every frame.
        for overriding in (dict(type='cc.Layout',node=root,layoutType=1),dict(type='cc.Layout',node=root,layoutType=2,alignCross=True),
                           dict(type='cc.Widget',node=child,flags=8,alignMode=2)):
            track,codes=plan(overriding)
            self.assertIsNone(track,overriding);self.assertIn('ANIMATION_LAYOUT_CONFLICT',codes)
        # Other axes, Layout type NONE and once/on-resize widgets keep the clip, measured against their anchors.
        for aligned in (dict(type='cc.Layout',node=root,layoutType=2),dict(type='cc.Layout',node=root,layoutType=0),
                        dict(type='cc.Widget',node=child,flags=8,alignMode=1),dict(type='cc.Widget',node=child,flags=1,alignMode=2)):
            track,codes=plan(aligned)
            self.assertEqual((track['nativeType'],track['nativeProperty']),('RectTransform','m_AnchoredPosition.x'),aligned)
            self.assertTrue(track['anchorOffset']);self.assertNotIn('ANIMATION_LAYOUT_CONFLICT',codes)
        track,_=plan(dict(type='cc.Layout',node='fixture:scene#9',layoutType=1))
        self.assertNotIn('anchorOffset',track)

    def test_anchor_offset_readback_shifts_expected_values_only_where_measured(self):
        ir=ir_for(base());ir['components'].append(dict(sourceId='fixture:scene#2/components/1',type='cc.Layout',node='fixture:scene#2',layoutType=2,enabled=True))
        a,_=plan_clips(ir,'fixture',unity.PROFILE);s=a[0]
        def result(offset):
            tracks=[]
            for t in s['tracks']:
                shift=offset if t.get('anchorOffset') else 0
                tracks.append(dict(path=t['path'],property=t['nativeProperty'],nativeType=t['nativeType'],offset=shift,times=[k['time'] for k in t['keys']],
                    values=[k['value']+shift for k in t['keys']],interpolations=[k['interpolation'] for k in t['keys']],
                    probeTimes=[p['time'] for p in t['probes']],probeValues=[p['value']+shift for p in t['probes']]))
            return dict(id=s['id'],path=s['path'],guid='native-guid',duration=1,wrap='normal',eventCount=0,curveCount=len(tracks),tracks=tracks)
        self.assertFalse(verify_native(a,[result(-187.5)],{s['path']:'hash'}))
        unmeasured=result(-187.5)
        for track in unmeasured['tracks']:track['offset']=0
        self.assertTrue(verify_native(a,[unmeasured],{s['path']:'hash'}))
        foreign=result(0);foreign['tracks'][-1]['offset']=3
        self.assertTrue(verify_native(a,[foreign],{s['path']:'hash'}))

    def test_angle_rotation_and_delayed_position_keys_convert(self):
        doc=base();props=doc['curveData']['paths']['child']['props']
        props['x']=[dict(frame=.25,value=10,curve='sineIn'),dict(frame=.75,value=30)]
        props['angle']=[dict(frame=0,value=0,curve='sineOut'),dict(frame=1,value=720)]
        ir=ir_for(doc);motions,gaps=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertEqual(gaps,[]);self.assertEqual(codes(ir),set())
        tracks={t['property']:t for t in motions[0]['tracks']}
        x=tracks['position.x']['keys'];self.assertEqual([sample(x,t) for t in (0,.25,.75,1)],[10,10,30,30])
        angle=tracks['rotation.z']
        self.assertEqual((angle['nativeType'],angle['nativeProperty']),('Transform','localEulerAnglesRaw.z'))
        self.assertEqual(angle['keys'][-1]['value'],720)
        self.assertAlmostEqual(sample(angle['keys'],.5),720*math.sin(math.pi/4),delta=CHANNEL_TOLERANCE['rotation']+1e-9)
        doc=base();doc['curveData']['paths']['child']['props']['rotation']=[dict(frame=0,value=0),dict(frame=1,value=90)]
        motions,_=plan_clips(ir_for(doc),'fixture',unity.PROFILE)
        self.assertEqual(next(t for t in motions[0]['tracks'] if t['property']=='rotation.z')['keys'][-1]['value'],-90)
        tilted=ir_for(doc);tilted['nodes'][1]['rotation']=[.38268343,0,0,.92387953]
        motions,gaps=plan_clips(tilted,'fixture',unity.PROFILE)
        self.assertIn('ANIMATION_ROTATION_AXIS_UNSUPPORTED',[g['code'] for g in gaps])
        self.assertFalse(any(t['property']=='rotation.z' for t in motions[0]['tracks']))

    def test_motion_path_position_keys_follow_creator_arc_length_sampling(self):
        doc=base();props=doc['curveData']['paths']['child']['props'];del props['x']
        # Collinear controls: arc length is the straight segment, so samples stay on y=0 at even spacing.
        props['position']=[dict(frame=0,value=[0,0,0],motionPath=[[50,0,40,0,60,0]]),dict(frame=1,value=[100,0,0])]
        ir=ir_for(doc);motions,gaps=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertEqual(codes(ir),set());self.assertEqual(gaps,[])
        tracks={t['property']:t for t in motions[0]['tracks']}
        x=tracks['position.x']['keys']
        self.assertEqual(len(x),31);self.assertAlmostEqual(sample(x,.5),50,delta=.05)
        self.assertTrue(all(abs(k['value'])<1e-9 for k in tracks['position.y']['keys']))
        self.assertNotIn('position.z',tracks)
        # A bent path leaves the chord; an empty motionPath field is plain linear position.
        props['position']=[dict(frame=0,value=[0,0,0],motionPath=[[50,80,30,80,70,80]]),dict(frame=1,value=[100,0,0])]
        motions,_=plan_clips(ir_for(doc),'fixture',unity.PROFILE)
        y={t['property']:t for t in motions[0]['tracks']}['position.y']['keys']
        self.assertGreater(sample(y,.5),70)
        props['position']=[dict(frame=0,value=[0,0,0],motionPath=[]),dict(frame=1,value=[100,0,0])]
        ir=ir_for(doc);self.assertEqual(codes(ir),set())
        props['position'][0]['motionPath']=[[1,2,3]]
        ir=ir_for(doc);self.assertIn('ANIMATION_MOTION_PATH_INVALID',[g['code'] for g in ir['diagnostics']])

    def test_evidence_bound_clone_paths_keep_template_types_in_unity_plan(self):
        clip=base()
        paths=clip['curveData']['paths']
        paths['clone']=paths.pop('child')
        paths['clone']['props']['active']=[dict(frame=0,value=True)]
        paths['obsolete']=dict(props=dict(x=[dict(frame=0,value=20)]))
        ir=ir_for(clip)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            evidence=root/'clone-source.js'
            text=b'const child = cc.instantiate(template); child.name = "clone";'
            evidence.write_bytes(text)
            digest=hashlib.sha256(text).hexdigest()
            ir['evidenceFiles']=[dict(path=str(evidence),sha256=digest,bytes=len(text))]
            ir_path=write_ir_fixture(root,ir,clip)
            request=root/'bindings.json'
            write_json(request,dict(sourceManifestSha256=ir['sourceManifestSha256'],evidenceSha256=digest,
                offset=0,bytes=len(text),animationBindings=[
                    dict(clip='source:clip',root=ir['nodes'][0]['sourceId'],clones={'clone':'child'})]))
            unity.plan(ir_path,'fixture',root/'planned',request)
            report=load(read(root/'planned'/'plan.json'))
        spec,=report['animations']
        self.assertTrue(spec['convertible'])
        self.assertEqual({t['node'] for t in spec['tracks']},{ir['nodes'][1]['sourceId']})
        self.assertEqual({(t['path'],t['templatePath']) for t in spec['tracks']},{('clone','child')})
        bindings=module_report([spec])['runtimeBindings']
        self.assertEqual({b['nativeType'] for b in bindings},{'RectTransform','Transform','CanvasGroup','GameObject'})
        self.assertIn('ANIMATION_SOURCE_PATH_UNBOUND',{g['code'] for g in report['diagnostics']})
        self.assertEqual(next(t for t in spec['tracks'] if t['property']=='position.x')['probes'][1]['value'],20)

    def test_clones_use_descendant_templates_and_reject_static_ambiguity(self):
        clip=base()
        clip['curveData']['paths']['clone/nested']=clip['curveData']['paths'].pop('child')
        ir=ir_for(clip)
        child=ir['nodes'][1]
        nested=dict(child,name='nested',sourceId='fixture:scene#4',parent=child['sourceId'])
        child['children']=[nested['sourceId']]
        ir['nodes'].append(nested)
        binding=[dict(clip='source:clip',root=ir['nodes'][0]['sourceId'],clones={'clone':'child'})]
        motions,gaps=plan_clips(ir,'fixture',unity.PROFILE,runtime_bindings=binding)
        self.assertFalse(gaps)
        self.assertEqual({(t['path'],t['templatePath']) for t in motions[0]['tracks']},
                         {('clone/nested','child/nested')})
        for invalid in ({'clone':'missing'},{'child':'child'},{'clone':'child/nested'}):
            binding[0]['clones']=invalid
            with self.assertRaisesRegex(ParseError,'ANIMATION_RUNTIME_BINDING_INVALID'):
                plan_clips(ir,'fixture',unity.PROFILE,runtime_bindings=binding)

    def test_inert_z_does_not_make_native_position_vector(self):
        for props in ({'x': [dict(frame=0,value=42)], 'z': [dict(frame=0,value=0)]},
                      {'position': [dict(frame=0,value=[42,-20,0])]}):
            doc=base()
            doc['curveData']['paths']['child']['props']=props
            motion=plan_clips(ir_for(doc),'fixture',unity.PROFILE)[0][0]
            self.assertEqual(motion['ignoredTracks'][0]['reason'],'unchanged-2d-depth')
            self.assertIn('m_AnchoredPosition.x',{t['nativeProperty'] for t in motion['tracks']})
            self.assertFalse(any(t['nativeProperty'].startswith('m_LocalPosition') for t in motion['tracks']))
        props={'x':[dict(frame=0,value=42)],'z':[dict(frame=0,value=5)]}
        doc['curveData']['paths']['child']['props']=props
        motions,gaps=plan_clips(ir_for(doc),'fixture',unity.PROFILE)
        self.assertEqual([t['nativeProperty'] for t in motions[0]['tracks']],['m_AnchoredPosition.x'])
        self.assertEqual([g['code'] for g in gaps],['ANIMATION_SPARSE_POSITION_DEPTH_UNSUPPORTED'])

    def test_color_tints_the_graphic_and_size_uses_rect_dimensions(self):
        doc=base()
        props=doc['curveData']['paths']['child']['props']
        props['color']=[dict(frame=0,value={'__value_type__':4,'values':[0x10204080]}),
                        dict(frame=1,value={'__type__':'cc.Color','r':0,'g':255,'b':32,'a':0})]
        props['width']=[dict(frame=0,value=120,curve='quadIn'),dict(frame=1,value=200)]
        props['height']=[dict(frame=0,value=60)]
        ir=ir_for(doc)
        self.assertFalse(codes(ir))
        for renderer,field in [('cc.Sprite','m_Color'),('cc.Label','m_fontColor')]:
            ir['components'][1:]=[dict(node=ir['nodes'][1]['sourceId'],type=renderer)]
            motions,gaps=plan_clips(ir,'fixture',unity.PROFILE)
            self.assertFalse(gaps)
            tracks={t['nativeProperty']:t for t in motions[0]['tracks']}
            self.assertAlmostEqual(sample(tracks[field+'.r']['keys'],.5),64/255)
            self.assertNotIn(field+'.a',tracks)
            self.assertAlmostEqual(sample(tracks['m_Alpha']['keys'],.5),.5)
            self.assertAlmostEqual(sample(tracks['m_SizeDelta.x']['keys'],.5),140)
            self.assertEqual(sample(tracks['m_SizeDelta.y']['keys'],.5),60)
            self.assertTrue(tracks['m_SizeDelta.x']['sizeOffset'])
        ir['components'][1:]=[]
        _,gaps=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertEqual({g['code'] for g in gaps},{'ANIMATION_NATIVE_TARGET_UNVERIFIED'})
        ir['components'][1:]=[dict(node=ir['nodes'][1]['sourceId'],type=renderer) for renderer in ('cc.Sprite','cc.Label')]
        _,gaps=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertEqual({g['code'] for g in gaps},{'ANIMATION_NATIVE_TARGET_UNVERIFIED'})

    def test_mixed_vectors_report_depth_only_when_it_can_affect_geometry(self):
        doc=base()
        doc['curveData']['paths']['child']['props']={'position':[
            dict(frame=0,value=[0,0]),dict(frame=.5,value=[20,-10,9]),dict(frame=1,value=[60,0])]}
        ir=ir_for(doc)
        motions,gaps=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertFalse(gaps)
        self.assertEqual(motions[0]['ignoredTracks'][0]['reason'],'creator-2d-matrix-ignores-depth')
        self.assertEqual([sample(t['keys'],.75) for t in motions[0]['tracks']],[40,-5])
        ir['nodes'][1]['sourceIs3D']=True
        motions,gaps=plan_clips(ir,'fixture',unity.PROFILE)
        self.assertEqual([g['code'] for g in gaps],['ANIMATION_MIXED_VECTOR_DEPTH_UNSUPPORTED'])
        self.assertTrue(motions[0]['partial'])

    def test_native_wrong_binding_midpoint_or_callback_rejected(self):
        a,_=plan_clips(ir_for(base()),'fixture',unity.PROFILE);s=a[0]
        result=dict(id=s['id'],path=s['path'],guid='native-guid',duration=1,wrap='normal',eventCount=0,curveCount=5,tracks=[dict(path=t['path'],property=t['nativeProperty'],nativeType=t['nativeType'],times=[k['time'] for k in t['keys']],values=[k['value'] for k in t['keys']],interpolations=[k['interpolation'] for k in t['keys']],probeTimes=[p['time'] for p in t['probes']],probeValues=[p['value'] for p in t['probes']]) for t in s['tracks']])
        self.assertFalse(verify_native(a,[result],{s['path']:'hash'}))
        for change in ['event','binding','probe']:
            wrong=copy.deepcopy(result)
            if change=='event':wrong['eventCount']=1
            elif change=='binding':wrong['tracks'][0]['path']='other'
            else:wrong['tracks'][0]['probeValues'][1]+=10
            self.assertTrue(verify_native(a,[wrong],{s['path']:'hash'}))

    def test_probe_readback_accepts_only_local_float32_curve_quantization(self):
        keys=[dict(time=0.6740740999999999,value=44.28028530506723,interpolation='linear'),
              dict(time=0.6777778,value=65.99885650114278,interpolation='linear')]
        probe=dict(time=0.6759259499999999,value=55.13957090310468)
        track=dict(path='Label',nativeType='UIOpacity',nativeProperty='opacity',keys=keys,probes=[probe])
        spec=dict(id='source:curve@source:owner',path='assets/manual/float32.anim',duration=1.5,convertible=True,
                  wrap='normal',events=[],tracks=[track])
        f32=lambda value:struct.unpack('<f',struct.pack('<f',value))[0]
        q=(probe['time']-f32(keys[0]['time']))/(f32(keys[1]['time'])-f32(keys[0]['time']))
        quantized_probe=f32(f32(keys[0]['value'])+(f32(keys[1]['value'])-f32(keys[0]['value']))*q)
        actual=dict(id=spec['id'],path=spec['path'],guid='native-guid',duration=spec['duration'],wrap='normal',
                    eventCount=0,curveCount=1,tracks=[dict(path='Label',nativeType='UIOpacity',property='opacity',
                    times=[k['time'] for k in keys],values=[k['value'] for k in keys],interpolations=['linear','linear'],
                    probeTimes=[probe['time']],probeValues=[quantized_probe])])
        native={spec['path']:'hash'}
        self.assertEqual(verify_native([spec],[actual],native),[])

        large_error=copy.deepcopy(actual);large_error['tracks'][0]['probeValues'][0]+=0.001
        self.assertTrue(verify_native([spec],[large_error],native))
        wrong_binding=copy.deepcopy(actual);wrong_binding['tracks'][0]['property']='position.x'
        self.assertTrue(verify_native([spec],[wrong_binding],native))

    def test_unity_linear_tangent_float32_evaluation_gets_only_local_probe_ulp_margin(self):
        f32=lambda value:struct.unpack('<f',struct.pack('<f',value))[0]
        def unity_linear_tangent_evaluate(t0,y0,t1,y1,time):
            dt=f32(t1-t0);slope=f32(f32(y1-y0)/dt);q=f32(f32(time-t0)/dt)
            q2=f32(q*q);q3=f32(q2*q)
            h00=f32(f32(2*q3)-f32(3*q2)+1)
            h10=f32(q3-f32(2*q2)+q)
            h01=f32(-2*q3+3*q2)
            h11=f32(q3-q2)
            tangent=f32(slope*dt)
            terms=[f32(h00*y0),f32(h10*tangent),f32(h01*y1),f32(h11*tangent)]
            return f32(f32(f32(terms[0]+terms[1])+terms[2])+terms[3])

        keys=[dict(time=6.142565465487603,value=21.73685487282046,interpolation='linear'),
              dict(time=6.297160435754579,value=283.86945838762233,interpolation='linear')]
        probeTime=6.204840571145944
        probeValue=sample(keys,probeTime)
        track=dict(path='Panel',nativeType='RectTransform',nativeProperty='m_AnchoredPosition.x',keys=keys,
                   probes=[dict(time=probeTime,value=probeValue)])
        spec=dict(id='fixture:clip@fixture:owner',path='Assets/Manual/native-float32.anim',duration=2,
                  convertible=True,wrap='normal',events=[],tracks=[track])
        actualValue=unity_linear_tangent_evaluate(f32(keys[0]['time']),f32(keys[0]['value']),
            f32(keys[1]['time']),f32(keys[1]['value']),f32(probeTime))
        row=dict(id=spec['id'],path=spec['path'],guid='native-guid',duration=spec['duration'],wrap='normal',
            eventCount=0,curveCount=1,tracks=[dict(path='Panel',nativeType='RectTransform',
            property='m_AnchoredPosition.x',times=[key['time'] for key in keys],values=[key['value'] for key in keys],
            interpolations=['linear','linear'],probeTimes=[probeTime],probeValues=[actualValue])])
        native={spec['path']:'hash'}
        self.assertEqual(verify_native([spec],[row],native),[])

        wrongProbe=copy.deepcopy(row);wrongProbe['tracks'][0]['probeValues'][0]+=0.01
        self.assertTrue(verify_native([spec],[wrongProbe],native))
        wrongKey=copy.deepcopy(row);wrongKey['tracks'][0]['values'][1]+=0.001
        self.assertTrue(verify_native([spec],[wrongKey],native))
        wrongBinding=copy.deepcopy(row);wrongBinding['tracks'][0]['property']='position.x'
        self.assertTrue(verify_native([spec],[wrongBinding],native))

    def test_invalid_opacity_vectors_and_future_animation_schema_rejected(self):
        for prop,value in [('opacity',256),('scale',[1,float('nan'),1]),('position',[1])]:
            doc=base();doc['curveData']['paths']['child']['props'][prop]=[dict(frame=0,value=value)]
            ir=ir_for(doc);self.assertTrue(any(d['code'].startswith('ANIMATION_') and 'EVENT' not in d['code'] for d in ir['diagnostics']))
        ir=ir_for(base());ir['animationSchemaVersion']=2
        with self.assertRaises(ParseError):plan_clips(ir,'fixture',unity.PROFILE)
        old=ir_for(base());old.pop('animationSchemaVersion');old.pop('animationClips')
        self.assertEqual(plan_clips(old,'fixture',unity.PROFILE),([],[]))

    def test_minigame_animation_is_inside_declared_native_import_root(self):
        from grea.recovery.layout import standard
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source_clip=base();ir=ir_for(source_clip)
            ir['sourceNames']={'source:clip':dict(bundle='miniGameRes',logicalPath='Anim/Rope3d/fly')}
            ir_path=write_ir_fixture(root,ir,source_clip)
            unity.plan(ir_path,'minigame',root/'plan');unity.export(root/'plan/plan.json',root/'project')
            paths=load(read(root/'project'/standard.unity('outputPaths')))
            plan=load(read(root/'project'/standard.unity('importPlan')))
            clip=next(a for a in plan['animations'] if a['convertible'])
            self.assertIn('/MiniGames/Rope3d/',clip['path'])
            self.assertTrue(clip['path'].startswith(paths['animationsRoot']+'/'),clip['path'])

    def test_shared_ir_dual_export_no_native_files_or_callback_stubs_and_create_only(self):
        with tempfile.TemporaryDirectory() as temp:
            r=Path(temp).resolve();source_clip=base();ir=ir_for(source_clip);ir_path=write_ir_fixture(r,ir,source_clip)
            for target in [unity]:
                prefix='unity'
                target.plan(ir_path,'fixture',r/(prefix+'-plan'));target.export(r/(prefix+'-plan/plan.json'),r/prefix)
                if target is unity:
                    from grea.recovery.layout import standard
                    helper=(r/prefix/standard.unity('importer')).with_name('NativeButtonAnimations.cs')
                    self.assertEqual(helper.read_bytes(),Path(unity.__file__).with_name('UnityButtonAnimations.cs').read_bytes())
                    self.assertTrue(Path(str(helper)+'.meta').is_file())
                module=load(read(r/prefix/'Analysis/Tasks/animation-module.json'));self.assertFalse(module['callbacksGenerated']);self.assertEqual(len(module['clips']),1)
                self.assertFalse(any((r/prefix).rglob('*.anim')))
                task=next(t for t in load(read(r/prefix/'Analysis/Tasks/handoff.json'))['tasks'] if t['taskId']=='finite-ui-animation');self.assertTrue(task['gaps'])
                self.assertEqual(target.verify(r/prefix,r/(prefix+'-static'))['staticValidation'],'pass')
                with self.assertRaises(ParseError):target.export(r/(prefix+'-plan/plan.json'),r/prefix)
                (r/(prefix+'-plan/plan.json')).write_text('{}')
                with self.assertRaises(ParseError):target.export(r/(prefix+'-plan/plan.json'),r/(prefix+'-tampered'))


def test_a_step_of_microseconds_is_compared_by_its_keys_only():
    """Cubic easings end in such steps. Between their keys a 32-bit time cannot be read exactly; a wrong key is found."""
    from grea.recovery.assets.animation import verify_native
    keys = [dict(time=t, value=v, interpolation='linear') for t, v in ((0, 0), (1.16666, 240), (1.166666, 235), (2, 235.1))]
    def found(values, probe, saved):
        spec = dict(id='c', path='c.anim', convertible=True, duration=2, wrap='normal', tracks=[
            dict(path='', nativeType='T', nativeProperty='y', keys=keys, probes=[dict(time=probe, value=237.5 if probe < 1.5 else 235.05)])])
        actual = dict(id='c', path='c.anim', guid='g', duration=2, wrap='normal', eventCount=0, curveCount=1, tracks=[
            dict(path='', nativeType='T', property='y', offset=0, times=[k['time'] for k in keys], values=values,
                 interpolations=['linear'] * 4, probeTimes=[probe], probeValues=[saved])])
        return bool(verify_native([spec], [actual], {'c.anim'}))
    right = [k['value'] for k in keys]
    assert not found(right, 1.166663, 239.9) and found(right, 1.166663, 250)
    assert found([0, 240, 236, 235.1], 1.166663, 239.9)
    assert found(right, 1.58333, 235.09)  # An ordinary segment is still compared at its middle.
