import tempfile,unittest
from pathlib import Path
from .fixtures import FRAME,TEXTURE,normal
from .test_cocos38 import fixture38
from grea.recovery.io import read,load,sha,write_json
from grea.recovery.pipeline.package import convert_package
from grea.recovery.sources.cocos34 import texture,image_formats
from grea.recovery.sources.compiled import ParseError
from grea.recovery.sources.bundle import Bundle
from grea.recovery.sources.cocos34_graphs import graph


def fixture34(root):
    config=fixture38(root);c=load(read(config));c['engineVersion']='3.4.1';c['packs']['texpack']=['1'];write_json(config,c)
    write_json(root/'settings.test.json',dict(CocosEngine='3.4.1'))
    sf=root/'import'/FRAME[:2]/(FRAME+'@f9941.a.json');d=load(read(sf))
    for k in ('pivot','meshType','pixelsToUnit'):d[5][0].pop(k)
    write_json(sf,d)
    write_json(root/'import/te/texpack.a.json',dict(type='cc.Texture2D',data=[dict(base='2,2,0,0,0,0',mipmaps=[TEXTURE])]))
    return config


class Graph341LifecycleTests(unittest.TestCase):
    def test_all_null_quaternion_preserves_raw_state_and_local_matrix(self):
        quat = {'__value_type__': 3, 'values': [None]*4}
        obj = dict(__type__='cc.Node', _lrot=quat, _lscale={'__value_type__': 1, 'values': [1,1,0]})
        asset = dict(sourceId='main:sample', document=dict(root=0, instances=[obj]))
        nodes, _, gaps = graph(asset)
        self.assertEqual(nodes[0]['rotation'], [0,0,0,1])
        self.assertEqual(nodes[0]['sourceRotation'], quat)
        self.assertEqual(nodes[0]['scale'], [1,1,0])
        self.assertTrue(any('quaternion' in gap['message'] for gap in gaps))
        quat['values'][0] = 1
        with self.assertRaisesRegex(ValueError,'INVALID_GEOMETRY'):
            graph(asset)

    def test_disabled_ui_transform_keeps_geometry_and_explicit_lifecycle_state(self):
        a=dict(sourceId='main:disabled',document=dict(root=0,instances=[dict(__type__='cc.Node',_components=[dict(__type__='cc.UITransform',node={'__id__':0},_enabled=False,_contentSize=dict(width=173,height=61),_anchorPoint=dict(x=.2,y=.7))])]))
        ns,_,_=graph(a);self.assertEqual(ns[0]['size'],[173,61]);self.assertEqual(ns[0]['anchor'],[.2,.7]);self.assertIs(ns[0]['sourceUITransformEnabled'],False)


class Creator3ControlTests(unittest.TestCase):
    def controls(self, version='3.4.1'):
        from grea.recovery.sources import cocos38_graphs
        instances = [
            dict(__type__='cc.Node', _name='root', _children=[{'__id__': 1}], _components=[{'__id__': 2}, {'__id__': 3}, {'__id__': 4}, {'__id__': 5}, {'__id__': 6}]),
            dict(__type__='cc.Node', _name='bar', _parent={'__id__': 0}, _components=[{'__id__': 7}]),
            dict(__type__='cc.Button', node={'__id__': 0}, __prefab={'__type__': 'cc.CompPrefabInfo', 'fileId': 'b'}, _transition=3, _zoomScale=0.9,
                 _normalColor={'__value_type__': 4, 'values': [0xff102030]}, _target={'__id__': 1},
                 clickEvents=[dict(__type__='cc.ClickEvent', target={'__id__': 0}, _componentId='abc', handler='onTap')]),
            dict(__type__='cc.ScrollView', node={'__id__': 0}, _content={'__id__': 1}, brake=0.75, elastic=False, horizontal=False),
            dict(__type__='cc.ProgressBar', node={'__id__': 0}, _barSprite={'__id__': 7}, _totalLength=300),
            dict(__type__='cc.LabelOutline', node={'__id__': 0}, _color={'__value_type__': 4, 'values': [0xff010203]}),
            dict(__type__='cc.BlockInputEvents', node={'__id__': 0}, _enabled=False),
            dict(__type__='cc.Sprite', node={'__id__': 1}),
        ]
        asset = dict(sourceId='main:controls', document=dict(root=0, instances=instances))
        return cocos38_graphs.graph(asset, version=version) if version != '3.4.1' else graph(asset)

    def test_published_controls_use_declared_3x_fields_and_defaults(self):
        _, components, gaps = self.controls()
        by = {c['type']: c for c in components}
        button = by['cc.Button']
        self.assertEqual((button['target'], button['transition'], button['zoomScale'], button['duration'], button['interactable']),
                         ('main:controls#1', 3, 0.9, 0.1, True))
        self.assertEqual(button['sourceColors']['normalColor'], [0x30, 0x20, 0x10, 0xff])
        self.assertEqual(button['sourceColors']['hoverColor'], [211, 211, 211, 255])
        self.assertEqual(button['events'], [dict(target='main:controls#0', component='abc', handler='onTap', customData='')])
        self.assertEqual(button['sourceControlProfile']['defaults']['duration'], dict(sourceField='_duration', value=0.1))
        scroll = by['cc.ScrollView']
        self.assertEqual((scroll['content'], scroll['horizontal'], scroll['vertical'], scroll['brake'], scroll['elastic'], scroll['bounceDuration']),
                         ('main:controls#1', False, True, 0.75, False, 1))
        bar = by['cc.ProgressBar']
        # 3.x declares progress 0.1, unlike the 2.4 value of 1.
        self.assertEqual((bar['barSprite'], bar['progress'], bar['totalLength'], bar['progressMode'], bar['progressReverse']),
                         ('main:controls#7', 0.1, 300, 0, False))
        outline = by['cc.LabelOutline']
        self.assertEqual((outline['width'], outline['outlineColor']), (2, [3, 2, 1, 255]))
        self.assertIs(by['cc.BlockInputEvents']['enabled'], False)
        for typ in ('cc.Button', 'cc.ScrollView', 'cc.ProgressBar', 'cc.LabelOutline', 'cc.BlockInputEvents'):
            self.assertNotIn('supported', by[typ])
            self.assertEqual(by[typ]['sourceGeometryProfile'], 'cocos-3.4.1-node-ui-v1')
        self.assertFalse([g for g in gaps if 'separate semantic adapter' in g['message'] or 'unknown' in g['message']])

    def test_unknown_control_fields_and_sprite_transition_remain_gaps(self):
        from grea.recovery.sources.creator3_controls import project
        component, gaps = project('main:x', 0, dict(__type__='cc.Button', node={'__id__': 0}, _transition=2, _customFlag=1), '3.4.1')
        self.assertEqual(component['transition'], 2)
        self.assertTrue(any('_customFlag' in g for g in gaps))
        self.assertTrue(any('sprite transition' in g for g in gaps))
        component, gaps = project('main:x', 0, dict(__type__='cc.Button', node={'__id__': 0}, _normalSprite={}), '3.4.1')
        self.assertIsNone(component['sourceSprites']['normalSprite'])
        self.assertTrue(any('empty serialized reference' in g for g in gaps))

    def test_unity_plan_keeps_projected_controls_as_handoff_with_source_fields(self):
        from .fixtures import PREFAB
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source')
            write_json(config.parent/'import'/PREFAB[:2]/(PREFAB+'.a.json'),normal([
                dict(__type__='cc.Prefab',data={'__id__':1}),
                dict(__type__='cc.Node',_name='View',_components=[{'__id__':2},{'__id__':3},{'__id__':4},{'__id__':5}]),
                dict(__type__='cc.UITransform',node={'__id__':1},_contentSize=dict(width=50,height=20)),
                dict(__type__='cc.Button',node={'__id__':1},_transition=1,_normalColor=dict(r=9,g=8,b=7,a=255)),
                dict(__type__='cc.BlockInputEvents',node={'__id__':1}),
                dict(__type__='cc.ScrollView',node={'__id__':1},horizontal=False)]))
            report=convert_package(config.parent,'unity6',root/'out')
            self.assertNotEqual(report['structuredRecovery']['status'],'failed',report['structuredRecovery'])
            ir=load(read(root/'out/Structured/normalize/ir.json'))
            button=next(c for c in ir['components'] if c['type']=='cc.Button')
            self.assertEqual((button['transition'],button['sourceColors']['normalColor']),(1,[9,8,7,255]))
            self.assertIsNone(next(c for c in ir['components'] if c['type']=='cc.ScrollView')['content'])
            unity=load(read(root/'out/Structured/UnityProject-plan/plan.json'))
            for typ in ('cc.Button','cc.BlockInputEvents','cc.ScrollView'):
                row=next(c for c in unity['components'] if c['type']==typ)
                self.assertFalse(row['convertible'])
                self.assertTrue(any(d['sourceId']==row['sourceId'] and 'not yet verified as native Unity controls' in d['message']
                                    for d in unity['diagnostics']))

    def test_declared_defaults_match_creator_388_typescript_sources(self):
        import re
        from .fixtures import creator_engine
        from grea.recovery.sources.creator3_controls import FIELDS, BUTTON_COLORS
        root = creator_engine()/'cocos'
        literal = {'true': True, 'false': False, 'null': None, '[]': [], 'Transition.NONE': 0, 'Mode.HORIZONTAL': 0,
                   'Color.WHITE.clone()': [255, 255, 255, 255]}
        def declared(path):
            text = (root/path).read_text(encoding='utf-8')
            found = {}
            for name, value in re.findall(r'@serializable\s+(?:@[^\n]+\s+)*(?:public|protected)\s+(\w+)(?::[^=;]+)?\s*=\s*([^;]+);', text):
                value = value.strip()
                color = re.fullmatch(r'new Color\((\d+), (\d+), (\d+), (\d+)\)', value)
                found[name] = [int(x) for x in color.groups()] if color else literal[value] if value in literal else float(value)
            return found
        for typ, path in (('cc.Button', 'ui/button.ts'), ('cc.ScrollView', 'ui/scroll-view.ts'), ('cc.ProgressBar', 'ui/progress-bar.ts')):
            source = declared(path)
            for field, (_, default) in FIELDS[typ].items():
                self.assertEqual(source[field], default, typ + '.' + field)
        button = declared('ui/button.ts')
        for name, default in BUTTON_COLORS.items():
            self.assertEqual(button['_' + name], default, name)

    def test_label_system_font_defaults_match_creator_388_typescript_sources(self):
        import re
        from .fixtures import creator_engine
        from grea.recovery.prefab.prefab_font_binding import source_font_defaults
        text = (creator_engine()/'cocos/2d/components/label.ts').read_text(encoding='utf-8')
        family = re.search(r"protected _fontFamily = '([^']*)';", text).group(1)
        system = re.search(r'protected _isSystemFontUsed = (true|false);', text).group(1) == 'true'
        defaults = source_font_defaults('cocos-3.8.7-bundle')
        self.assertEqual((defaults['sourceFontFamilyDefault'], defaults['sourceSystemFontDefault']), (family, system))

    def test_system_font_labels_include_projected_label_subclasses(self):
        from grea.recovery.normalize import system_font_labels
        from grea.recovery.prefab.prefab_font_binding import source_font_defaults
        subclass = dict(sourceId='p:x#1/components/0', node='p:x#1', type='LabelSubclass', sourceData={
            '__type__': 'LabelSubclass', '_string': 'Hi', '_fontSize': 24, '_isSystemFontUsed': True,
            '_fontFamily': 'Arial', 'lanId': 'k', 'node': {'__id__': 1}})
        label = dict(sourceId='p:x#2/components/0', node='p:x#2', type='cc.Label', systemFont=True, font=None, text='A')
        ir = dict(components=[subclass, label])
        self.assertEqual([c['sourceId'] for c in system_font_labels(ir)[0]], [label['sourceId']])
        system, _ = system_font_labels(ir, ('LabelSubclass',))
        projected = next(c for c in system if c['sourceId'] == subclass['sourceId'])
        self.assertEqual((projected['type'], projected['text'], projected['fontSize'], projected['sourceScriptType']),
                         ('cc.Label', 'Hi', 24, 'LabelSubclass'))
        self.assertIsNone(source_font_defaults('cocos-3.0.0-bundle'))
        self.assertEqual(source_font_defaults('cocos-3.4.1-bundle')['sourceFontFamilyDefault'], 'Arial')

    def test_label_outline_is_serialized_only_by_3_4_1(self):
        _, components, gaps = self.controls('3.8.7')
        outline = next(c for c in components if c['type'] == 'cc.LabelOutline')
        self.assertIs(outline['supported'], False)
        self.assertTrue(any('cc.LabelOutline' in g['message'] for g in gaps))
        self.assertNotIn('supported', next(c for c in components if c['type'] == 'cc.Button'))


class Creator34Tests(unittest.TestCase):
    def test_standalone_ccon_clip_keeps_both_versioned_inputs_in_package_handoff(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            config = fixture34(root/'source')
            data = load(read(config))
            uid = '10101010-0000-4000-8000-000000000001'
            index = len(data['uuids'])
            data['uuids'].append(uid)
            data['paths'][str(index)] = ['motion/intro', len(data['types'])]
            data['types'].append('cc.AnimationClip')
            data['versions']['import'].extend([index, 'v1'])
            write_json(config, data)
            path = config.parent/'import'/uid[:2]/(uid+'.v1.json')
            document = [dict(__type__='cc.AnimationClip', _tracks=[{'__id__':1}]),
                        dict(__type__='cc.RealCurve', bytes=dict(__type__='TypedArrayRef', ctor='Uint8Array', offset=1, length=2))]
            write_json(path, dict(version=1, document=document, chunks=['.bin']))
            path.with_suffix('.bin').write_bytes(b'abcd')

            convert_package(config.parent, 'unity', root/'out')
            project = root/'out/UnityProject'
            objects = load(read(project/'Analysis/Evidence/structured-objects.json'))['objects']
            clip = next(a for a in objects if a['sourceId'] == 'main:'+uid)
            self.assertCountEqual([Path(s).name for s in clip['sourceInputs']], [path.name, path.with_suffix('.bin').name])
            evidence = load(read(project/clip['decodedEvidence']))
            self.assertEqual(evidence['document'], dict(root=0, instances=document))
            self.assertEqual(evidence['ccon']['chunk']['sha256'], sha(b'abcd'))
            self.assertEqual(evidence['ccon']['references'], [
                dict(location='$[1].bytes', offset=1, length=2, sha256=sha(b'bc'))])
            self.assertEqual(clip['state'], 'quarantined_graph')

            path.with_suffix('.bin').rename(path.with_name(uid+'.v2.bin'))
            with self.assertRaisesRegex(ParseError, 'MISSING_OR_AMBIGUOUS_FILE'):
                Bundle(config, 'cocos-3.4.1-bundle').asset(index)
            path.with_suffix('.bin').write_bytes(b'a')
            with self.assertRaisesRegex(ParseError, 'INDEX_OUT_OF_RANGE'):
                Bundle(config, 'cocos-3.4.1-bundle').asset(index)

    def test_frame_selection_follows_texture_mipmap_to_original_image(self):
        from grea.recovery.sources.bundle import inspect
        from grea.recovery.sources.cocos34 import texture_image
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); config=fixture34(root/'source')
            manifest=inspect(config,[0],root/'inspection',source_profile='cocos-3.4.1-bundle')
            assets={a['sourceId']:a for a in manifest['assets']}
            image,sampler=texture_image('main:'+TEXTURE+'@6c48a',assets,lambda sid:sid)
            self.assertEqual(image['sourceId'],'main:'+TEXTURE)
            self.assertTrue(image['native'].endswith('.b.png'))
            self.assertEqual(sampler,'2,2,0,0,0,0')

    def test_package_reads_png_variant_and_files_astc_variant_as_alternate_encoding(self):
        from .fixtures import custom
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source')
            write_json(config.parent/'import'/TEXTURE[:2]/(TEXTURE+'.a.json'),custom('cc.ImageAsset',dict(fmt='7@50_0',w=6,h=6)))
            native=config.parent/'native'/TEXTURE[:2];png=native/(TEXTURE+'.b.png')
            (native/(TEXTURE+'.b.astc')).write_bytes(b'not decoded: the PNG variant is selected')
            report=convert_package(config.parent,'unity6',root/'out')
            self.assertNotEqual(report['structuredRecovery']['status'],'failed',report['structuredRecovery'])
            ir=load(read(root/'out/Structured/normalize/ir.json'));self.assertEqual(len(ir['spriteFrames']),1)
            ledger={Path(r['localPath']).name:r for r in load(read(root/'out/UnityProject/Analysis/Ledger/resource-ledger.json'))['files']}
            astc=ledger[TEXTURE+'.b.astc']
            self.assertEqual(astc['disposition'],'filtered');self.assertEqual(astc['sourceSelection'],'alternate-native-encoding')
            self.assertEqual(astc['sourceImage'],'main:'+TEXTURE);self.assertTrue(astc['selectedVariant'].endswith(png.name))
            self.assertNotEqual(ledger[png.name]['disposition'],'filtered')

    def test_named_font_config_is_parsed_with_original_glyph_metrics(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source');c=load(read(config));font='55555555-5555-5555-5555-555555555555';index=len(c['uuids']);c['uuids'].append(font);c['types'].append('cc.BitmapFont');c['paths'][str(index)]=['font',len(c['types'])-1];c['versions']['import'] += [index,'a'];write_json(config,c)
            p=config.parent/'import'/font[:2]/(font+'.a.json');p.parent.mkdir(parents=True,exist_ok=True)
            write_json(p,normal([dict(__type__='cc.BitmapFont',fontSize=10,spriteFrame={'__uuid__':FRAME+'@f9941'},fntConfig=dict(fontSize=10,commonHeight=12,fontDefDictionary={'65':dict(rect=dict(x=0,y=0,width=1,height=1),xOffset=0,yOffset=1,xAdvance=2)},kerningDict={}))]))
            report=convert_package(config.parent,'unity6',root/'out');self.assertNotEqual(report['structuredRecovery']['status'],'failed',report['structuredRecovery'])
            ir=load(read(root/'out/Structured/normalize/ir.json'));self.assertEqual(len(ir['bitmapFonts']),1);value=ir['bitmapFonts'][0]
            self.assertEqual(value['pointSize'],10);self.assertEqual(value['glyphs'][0]['metrics'],[1,1,0,9,2]);self.assertEqual(value['kerningConvention'],'source-3.4.1-unscaled-pair-offset')

    def test_public_both_targets_keep_version_specific_resources_and_audited_graph_defaults(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source');report=convert_package(config.parent,'unity6',root/'out')
            self.assertTrue(report['completed']);self.assertNotEqual(report['structuredRecovery']['status'],'failed',report['structuredRecovery'])
            ir=load(read(root/'out/Structured/normalize/ir.json'))
            self.assertEqual(ir['sourceProfile'],'cocos-3.4.1-bundle');self.assertEqual(len(ir['spriteFrames']),1);self.assertEqual(len(ir['nodes']),1)
            self.assertEqual(ir['nodes'][0]['sourceGeometryProfile'],'cocos-3.4.1-node-ui-v1');self.assertEqual(ir['nodes'][0]['position'],[17,23,4]);self.assertEqual(ir['nodes'][0]['scale'],[1,1,1])
            self.assertEqual(ir['spriteFrames'][0]['textureRef'],'main:'+TEXTURE)
            self.assertEqual(ir['spriteFrames'][0]['sourceResourceEvidence']['resourceProfile'],'cocos-3.4.1-bundle')
            self.assertEqual(load(read(root/'out/Structured/inspect/source-manifest.json'))['sourceVersion'],'3.4.1')
            self.assertTrue((root/'out/UnityProject/manifest.json').is_file());self.assertFalse((root/'out/CocosProject').exists())

    def test_settings_proof_is_required_and_later_profile_is_not_accepted(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source');declaration=root/'inputs.json'
            write_json(declaration,dict(schemaVersion=1,sourceProfile='cocos-3.4.1-bundle',inputs=[dict(id='source',path=str(config.parent))]))
            (config.parent/'settings.test.json').unlink()
            with self.assertRaisesRegex(ParseError,'COCOS3_VERSION_EVIDENCE_REQUIRED'):convert_package(None,'unity6',root/'missing-proof',input_set_path=declaration)
            write_json(config.parent/'settings.test.json',dict(CocosEngine='3.8.7'))
            with self.assertRaisesRegex(ParseError,'COCOS3_VERSION_EVIDENCE_REQUIRED'):convert_package(None,'unity6',root/'wrong-proof',input_set_path=declaration)

    def test_mipmap_and_later_positional_layouts_are_not_silently_collapsed(self):
        self.assertEqual(texture(dict(base='2,2,0,0,0,0',mipmaps=[TEXTURE]),'test')[1],TEXTURE)
        for value in [dict(base='2,2,0,0,0,0',mipmaps=[TEXTURE,FRAME]),['2,2,0,0,0,0',[TEXTURE]],dict(base='bad',mipmaps=[TEXTURE])]:
            with self.assertRaises(ParseError):texture(value,'test')

    def test_pack_envelope_identity_is_not_decoded_as_an_extra_source_object(self):
        with tempfile.TemporaryDirectory()as temp:
            config=fixture34(Path(temp).resolve()/'source');data=load(read(config));data['uuids'].append('texpack');write_json(config,data)
            row=Bundle(config,'cocos-3.4.1-bundle').asset(len(data['uuids'])-1)
            self.assertEqual(row['kind'],'source-pack-container');self.assertIsNone(row['document'])

    def test_six_hex_subasset_suffix_preserves_the_full_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            config = fixture34(Path(temp).resolve() / 'source')
            data = load(read(config))
            existing_key = FRAME + '@f9941'
            extended_key = existing_key + 'a'
            existing_index = data['uuids'].index(existing_key)
            extended_index = len(data['uuids'])
            data['uuids'].append(extended_key)
            data['versions']['import'] += [extended_index, 'a']
            write_json(config, data)
            folder = config.parent / 'import' / FRAME[:2]
            existing_import = folder / (existing_key + '.a.json')
            extended_import = folder / (extended_key + '.a.json')
            write_json(extended_import, load(read(existing_import)))

            bundle = Bundle(config, 'cocos-3.4.1-bundle')
            existing = bundle.asset(existing_index)
            extended = bundle.asset(extended_index)
            self.assertEqual(existing['key'], existing_key)
            self.assertEqual(extended['key'], extended_key)
            self.assertEqual(extended['importPath'], extended_import.relative_to(config.parent).as_posix())

    def test_public_input_set_joins_acquired_resources_without_copying_into_original_root(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source');image=root/'source/native'/TEXTURE[:2]/(TEXTURE+'.b.png')
            moved=root/'remote/main/native'/TEXTURE[:2]/image.name;moved.parent.mkdir(parents=True);image.rename(moved)
            declaration=root/'inputs.json';write_json(declaration,dict(schemaVersion=1,sourceProfile='cocos-3.4.1-bundle',inputs=[dict(id='source',path=str(config.parent)),dict(id='remote',path=str(root/'remote'))]))
            report=convert_package(None,'unity6',root/'out',input_set_path=declaration)
            self.assertNotEqual(report['structuredRecovery']['status'],'failed',report['structuredRecovery'])
            ir=load(read(root/'out/Structured/normalize/ir.json'));self.assertEqual(len(ir['spriteFrames']),1);self.assertFalse(image.exists())
            objects=load(read(root/'out/UnityProject/Analysis/Evidence/structured-objects.json'))['objects'];source=next(a for a in objects if a['sourceId']=='main:'+TEXTURE)
            self.assertTrue(any('remote/main/native/'in x for x in source['sourceInputs']))
            self.assertFalse(any(d['code']=='INVALID_BUNDLE_TABLE'for d in report['diagnostics']))

    def test_different_bytes_for_same_acquired_version_are_an_explicit_conflict(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source');remote=root/'remote/main/native'/TEXTURE[:2]/(TEXTURE+'.b.png');remote.parent.mkdir(parents=True);remote.write_bytes(b'different bytes')
            bundle=Bundle(config,'cocos-3.4.1-bundle');bundle.provided_tree(root,[root/'source',root/'remote'])
            with self.assertRaisesRegex(ParseError,'CONFLICTING_PROVIDED_RESOURCE'):bundle.select('native',TEXTURE,'b','.png')

    def test_multiple_encodings_prefer_authored_png_and_retain_both_locations(self):
        self.assertEqual(image_formats(dict(fmt='7@93_0'),'test'),['.astc','.png'])
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();config=fixture34(root/'source');astc=root/'source/native'/TEXTURE[:2]/(TEXTURE+'.b.astc');astc.write_bytes(b'path selection only; decoder validates bytes later')
            bundle=Bundle(config,'cocos-3.4.1-bundle');entry=dict(sourceId='main:'+TEXTURE,key=TEXTURE,kind='cc.ImageAsset',document=dict(root=0,instances=[dict(data=dict(fmt='7@93_0'))]))
            selected=bundle.native_file(entry,'b');self.assertEqual(selected.suffix,'.png')
            selection=entry['nativeVariantSelection'];self.assertEqual(selection['policy'],'authored-encoding-first-available-v1')
            self.assertEqual([Path(p).suffix for p in selection['available']],['.png','.astc'])
            astc.unlink();(root/'source/native'/TEXTURE[:2]/(TEXTURE+'.b.png')).rename(astc)
            entry.pop('nativeVariantSelection');self.assertEqual(Bundle(config,'cocos-3.4.1-bundle').native_file(entry,'b').suffix,'.astc')


def test_system_register_modules_bind_components_to_their_scripts():
    from grea.recovery.pipeline.handoff_package import component_bindings
    from grea.recovery.sources.code import modules

    script = '''System.register("chunks:///_virtual/panel.ts",["cc"],(function(t){"use strict";var a,s;return{
setters:[function(t){a=t.cclegacy,s=t.Component}],execute:function(){a._RF.push({},"8050drBbD5JDZXJjrn5I+NV","Panel",void 0);
t("Panel",function(t){return t}(s));a._RF.pop()}}}));
System.register("chunks:///_virtual/table.ts",["cc"],(function(t){return{setters:[],execute:function(){}}}));
System.register("chunks:///_virtual/dynamic.ts",["cc"],(function(t){var a,id;return{setters:[],execute:function(){
a._RF.push({},id,"Dynamic",void 0);a._RF.pop()}}}));'''
    found, error = modules(script.encode())
    assert [[r.get('identity') for r in m['rf']] for m in found] == [['8050drBbD5JDZXJjrn5I+NV'], [], [None]]
    assert found[0]['rf'][0]['class_name'] == 'Panel'
    # An identity the syntax does not spell out stays unresolved.
    assert error['code'] == 'MODULE_RECOVERY_PARTIAL' and [u['kind'] for u in found[2]['unresolved']] == ['rf']
    for module in found:
        module['sourceId'] = module['name']
    ir = dict(components=[dict(sourceId='ui:p#1', node='ui:p#0', type='8050drBbD5JDZXJjrn5I+NV'),
                          dict(sourceId='ui:p#2', node='ui:p#0', type='cc.Label')])
    result = component_bindings(ir, found)
    assert [(b['sourceComponent'], b['codeRegion']) for b in result['bindings']] == [('ui:p#1', 'chunks:///_virtual/panel.ts')]
    assert [u['reason'] for u in result['unmatched']] == ['no_literal_registration']
    _, error = modules((script + script.replace('/panel.ts', '/copy.ts').replace('/table.ts', '/t2.ts')
                        .replace('/dynamic.ts', '/d2.ts')).encode())
    assert [i['code'] for i in error['issues']] == ['DUPLICATE_RF_IDENTITY']
