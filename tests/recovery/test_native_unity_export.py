"""Native Unity export of Creator 3.x sources: controls planned at export time and rule-lowered C#."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from grea.recovery.code.js import native_config_records as records
from grea.recovery.code.js.native_unity_classes import ClassIndex, scan
from grea.recovery.code.js.native_unity_lowering import ClassLowering, lower_class
from grea.recovery.targets import native_controls

PANEL = ('function(t){"use strict";var e,i,n,a,r,o,s,c,l,u,h;return{setters:[function(t){e=t.applyDecoratedDescriptor,'
         'i=t.inheritsLoose,n=t.initializerDefineProperty,a=t.assertThisInitialized,r=t.defineProperty,o=t.createClass},'
         'function(t){s=t.cclegacy,c=t._decorator,l=t.Label,u=t.Node,h=t.Component},function(t){k=t.PanelConst}],'
         'execute:function(){var d,p,f,m,g,y;s._RF.push({},"panelScript000000000001","samplepanel",void 0);'
         'var b=c.ccclass,v=c.property;t("SamplePanel",(d=b("SamplePanel"),p=v({type:l}),f=v({type:u}),'
         'd((y=e((m=function(t){function e(){for(var e,i=arguments.length,o=new Array(i),s=0;s<i;s++)o[s]=arguments[s];'
         'return e=t.call.apply(t,[this].concat(o))||this,n(a(e),"title",y,a(e)),n(a(e),"badge",g,a(e)),r(a(e),"_count",0),e}'
         'i(e,t);var s=e.prototype;return s.onLoad=function(){this.title.string="x"+this._count,this.badge.active=this._count>0},'
         's.add=function(t){this._count+=t},s.bump=function(){this.add(2)},s.show=function(t){this.title.string=t.name},'
         's.mix=function(){return arguments.length},s.mode=function(){return k.OPEN},'
         'o(e,[{key:"count",get:function(){return this._count}}]),e}(h)).prototype,"title",[p],'
         '{configurable:!0,enumerable:!0,writable:!0,initializer:function(){return null}}),'
         'g=e(m.prototype,"badge",[f],{configurable:!0,enumerable:!0,writable:!0,initializer:function(){return null}}),m))||m));'
         's._RF.pop()}}}')
STYLED = ('function(t){"use strict";var e,i,n,a;return{setters:[function(t){e=t.inheritsLoose,n=t.defineProperty,a=t.assertThisInitialized},'
          'function(t){i=t.cclegacy,r=t._decorator,l=t.Label}],execute:function(){i._RF.push({},"styledLabel00000000001","styledlabel",void 0);'
          'var c=r.ccclass;t("StyledLabel",c("StyledLabel")(function(t){function o(){var e;return e=t.call(this)||this,n(a(e),"_type",0),e}'
          'e(o,t);var s=o.prototype;return s.onLoad=function(){},o}(l)));i._RF.pop()}}}')
CONSTANTS = ('function(e){"use strict";var E;return{setters:[function(e){E=e.cclegacy}],execute:function(){var t;'
             'e("PanelConst",void 0),E._RF.push({},"panelConst00000000001","panelconst",void 0),'
             'function(e){var E;e.OPEN="open",e[e.Count=2]="Count";!function(e){e.TAB="TAB"}(E||(E={})),e.Group=E}'
             '(t||(t=e("PanelConst",{}))),E._RF.pop()}}}')


def scanned(*texts):
    with tempfile.TemporaryDirectory() as temp:
        paths = []
        for index, text in enumerate(texts):
            path = Path(temp) / f'm{index}.js'
            path.write_text(text, encoding='utf-8')
            paths.append(path)
        return scan(paths)


def context(ir, options=None):
    nodes = {n['sourceId'] for n in ir['nodes']}
    return native_controls.Context(ir, nodes, {'main:frame@f9941'}, {'main:font'}, [], lambda v: v, options or {})


def graph_ir():
    """Root with a check mark, a label and a container child; components keyed like the 3.x graphs."""
    nodes = [dict(sourceId='main:p#0', parent=None, children=['main:p#1', 'main:p#2', 'main:p#3']),
             dict(sourceId='main:p#1', parent='main:p#0', children=[]),
             dict(sourceId='main:p#2', parent='main:p#0', children=[]),
             dict(sourceId='main:p#3', parent='main:p#0', children=[])]
    components = [
        dict(sourceId='main:p#4', type='cc.Sprite', node='main:p#1'),
        dict(sourceId='main:p#5', type='styledLabel00000000001', node='main:p#2',
             sourceData={'__type__': 'styledLabel00000000001', 'node': {'__id__': 2}, '_string': 'hi', '_fontSize': 20,
                         '_font': {'__uuid__': 'font'}, '_type': 3}),
        dict(sourceId='main:p#6', type='cc.ToggleContainer', node='main:p#0', sourceData={'__type__': 'cc.ToggleContainer'}),
        dict(sourceId='main:p#7', type='cc.Toggle', node='main:p#3', sourceData={
            '__type__': 'cc.Toggle', 'node': {'__id__': 3}, '_checkMark': {'__id__': 4}, '_transition': 1,
            'checkEvents': [dict(__type__='cc.ClickEvent', target={'__id__': 0}, _componentId='panelScript000000000001',
                                 handler='onPick', customEventData='7')]}),
        dict(sourceId='main:p#8', type='panelScript000000000001', node='main:p#0', sourceData={}),
        dict(sourceId='main:p#9', type='cc.EditBox', node='main:p#3', sourceData={
            '__type__': 'cc.EditBox', 'node': {'__id__': 3}, '_textLabel': {'__id__': 5}, '_placeholderLabel': {'__id__': 5},
            '_inputMode': 2, '_maxLength': -1}),
    ]
    return dict(nodes=nodes, components=components, sourceProfile='cocos-3.4.1-bundle')


class NativeControlPlanTests(unittest.TestCase):
    def test_button_takeover_writes_persistent_calls_at_export(self):
        ir = graph_ir()
        button = dict(sourceId='main:p#10', type='cc.Button', node='main:p#0', transition=1, target=None, interactable=True,
                      zoomScale=1.2, duration=.1, sourceColors={'normalColor': [1, 2, 3, 255]},
                      events=[dict(target='main:p#0', component='panelScript000000000001', handler='onOpen', customData='')])
        diagnostics = []
        native = context(ir, dict(classNames={'panelScript000000000001': 'SamplePanel'}))
        self.assertTrue(native_controls.plan(button, native, diagnostics))
        self.assertTrue(button['convertible'])
        self.assertEqual(button['nativeType'], 'UnityEngine.UI.Button')
        self.assertEqual(button['nativeControl']['colors']['normalColor'], [1, 2, 3, 255])
        call = button['persistentCalls'][0]
        self.assertEqual((call['status'], call['typeName'], call['method'], call['mode'], call['targetComponent']),
                         ('bound', 'SamplePanel', 'onOpen', 'Void', 'main:p#8'))
        # Without the code layer the call stays pending, never guessed.
        pending = dict(button, persistentCalls=None)
        native_controls.plan(pending, context(ir), [])
        self.assertEqual(pending['persistentCalls'][0]['status'], 'pending-class')

    def test_toggle_group_input_and_script_label_base(self):
        ir = graph_ir()
        native = context(ir, dict(classNames={'panelScript000000000001': 'SamplePanel'},
                                  builtinBases={'styledLabel00000000001': 'cc.Label'}))
        toggle = dict(ir['components'][3])
        self.assertTrue(native_controls.plan(toggle, native, []))
        spec = toggle['nativeControl']
        self.assertEqual((spec['checkMarkNode'], spec['isOn'], spec['group'], spec['transition']), ('main:p#1', True, 'main:p#6', 1))
        self.assertIn('_isChecked', spec['declaredDefaults'])
        self.assertEqual((toggle['persistentCalls'][0]['mode'], toggle['persistentCalls'][0]['argument']), ('String', '7'))
        edit = dict(ir['components'][5])
        native_controls.plan(edit, native, [])
        self.assertTrue(edit['convertible'])
        self.assertEqual((edit['nativeControl']['textNode'], edit['nativeControl']['contentType'], edit['nativeControl']['characterLimit']),
                         ('main:p#2', 'IntegerNumber', 0))
        label, gaps = native_controls.project_builtin_base(ir['components'][1], 'cc.Label', native)
        self.assertEqual((label['type'], label['text'], label['font'], label['sourceScriptType']),
                         ('cc.Label', 'hi', 'main:font', 'styledLabel00000000001'))
        self.assertEqual(label['subclassFields'], ['_type'])
        self.assertEqual(gaps, [])

    def test_slider_subclass_becomes_a_native_slider_with_its_handle(self):
        ir = graph_ir()
        script = dict(sourceId='main:p#13', type='rangeSlider0000000001', node='main:p#0', sourceData={
            '__type__': 'rangeSlider0000000001', 'node': {'__id__': 0}, '_handle': {'__id__': 4}, '_progress': .4,
            'progressSprite': {'__id__': 4},
            'slideEvents': [dict(__type__='cc.ClickEvent', target={'__id__': 0}, _componentId='panelScript000000000001',
                                 handler='onSlide', customEventData='')]})
        ir['components'].append(script)
        native = context(ir, dict(classNames={'panelScript000000000001': 'SamplePanel'},
                                  builtinBases={'rangeSlider0000000001': 'cc.Slider'}))
        slider, gaps = native_controls.project_builtin_base(script, 'cc.Slider', native)
        self.assertEqual(gaps, [])
        diagnostics = []
        self.assertTrue(native_controls.plan(slider, native, diagnostics))
        self.assertTrue(slider['convertible'], diagnostics)
        self.assertEqual(slider['nativeType'], 'NativeSlider')
        spec = slider['nativeControl']
        self.assertEqual((spec['handleNode'], spec['direction'], spec['progress']), ('main:p#1', 'horizontal', .4))
        self.assertIn('_direction', spec['declaredDefaults'])
        call = slider['persistentCalls'][0]
        self.assertEqual((call['event'], call['status'], call['method']), ('onValueChanged', 'bound', 'onSlide'))
        vertical = dict(slider, sourceData=dict(script['sourceData'], _direction=2))
        native_controls.plan(vertical, native, diagnostics)
        self.assertFalse(vertical['convertible'])
        self.assertIn('Unknown slider direction 2', [d['message'] for d in diagnostics])

    def test_page_view_indicator_streak_graphics_camera_and_canvas_become_native(self):
        ir = graph_ir()
        click = dict(__type__='cc.ClickEvent', target={'__id__': 0}, _componentId='panelScript000000000001', handler='onPage')
        records = {
            20: {'__type__': 'cc.PageView', 'node': {'__id__': 0}, '_content': {'__id__': 1}, '_indicator': {'__id__': 21},
                 'horizontal': False, 'elastic': False, 'pageEvents': [click]},
            21: {'__type__': 'cc.PageViewIndicator', 'node': {'__id__': 1},
                 '_cellSize': {'__value_type__': 5, 'values': [32, 16]}},
            22: {'__type__': 'cc.MotionStreak', 'node': {'__id__': 0}, '_fadeTime': .3, '_minSeg': 10, '_stroke': 30,
                 '_texture': {'__uuid__': 'picture@6c48a'}},
            23: {'__type__': 'cc.Graphics', 'node': {'__id__': 0}},
            24: {'__type__': 'cc.Camera', 'node': {'__id__': 0}, '_projection': 0, '_orthoHeight': 640, '_priority': 1,
                 '_clearFlags': 6, '_color': {'__value_type__': 4, 'values': [4278190080]}, '_visibility': 262144},
            25: {'__type__': 'cc.Canvas', 'node': {'__id__': 0}}}
        for index, record in records.items():
            ir['components'].append(dict(sourceId=f'main:p#{index}', type=record['__type__'], sourceData=record,
                                         node=f"main:p#{record['node']['__id__']}"))
        native = context(ir, dict(classNames={'panelScript000000000001': 'SamplePanel'}))
        native.sprite_ids = {*native.sprite_ids, 'main:picture@f9941'}
        planned = {}
        for component in ir['components'][-len(records):]:
            diagnostics = []
            entry = dict(component)
            self.assertTrue(native_controls.plan(entry, native, diagnostics))
            self.assertTrue(entry['convertible'], diagnostics)
            planned[entry['type']] = entry
        page = planned['cc.PageView']['nativeControl']
        # The direction sets the scroll axis, whatever flags were serialized.
        self.assertEqual((page['horizontal'], page['vertical'], page['inertia'], page['elastic']), (True, False, False, False))
        self.assertEqual((page['contentNode'], page['indicatorNode'], page['scrollThreshold'], page['freeSize']),
                         ('main:p#1', 'main:p#1', .5, False))
        self.assertEqual([(c['event'], c['status']) for c in planned['cc.PageView']['persistentCalls']],
                         [('onPageTurning', 'bound')])
        self.assertEqual(planned['cc.PageViewIndicator']['nativeControl']['cellSize'], [32, 16])
        streak = planned['cc.MotionStreak']['nativeControl']
        self.assertEqual((streak['frame'], streak['fadeTime'], streak['stroke'], streak['color']),
                         ('main:picture@f9941', .3, 30, [255] * 4))
        self.assertEqual(planned['cc.Graphics']['nativeControl']['strokeColor'], [0, 0, 0, 255])
        camera = planned['cc.Camera']['nativeControl']
        self.assertEqual((camera['orthographic'], camera['orthoHeight'], camera['clearFlags'], camera['depth'], camera['color']),
                         (True, 640, 'Depth', 1, [0, 0, 0, 255]))
        self.assertEqual(planned['cc.Canvas']['nativeType'], 'UnityEngine.Canvas')
        for field, value, message in (('_direction', 3, 'Unknown page view direction 3'), ('_content', None, 'Page content')):
            broken = dict(planned['cc.PageView'], sourceData=dict(records[20], **{field: value}))
            diagnostics = []
            native_controls.plan(broken, native, diagnostics)
            self.assertFalse(broken['convertible'])
            self.assertTrue(any(message in d['message'] for d in diagnostics), diagnostics)
        # A GameObject holds one Graphic, so a streak on a Sprite's node stays a gap.
        sprite = dict(sourceId='main:p#26', type='cc.Sprite', node='main:p#0', convertible=True)
        shared, diagnostics = dict(planned['cc.MotionStreak']), []
        native_controls.settle_shared_nodes([sprite, shared], diagnostics)
        self.assertFalse(shared['convertible'])
        self.assertTrue(sprite['convertible'])

    def test_scroll_content_left_to_code_and_unsupported_cases_stay_gaps(self):
        ir = graph_ir()
        scroll = dict(sourceId='main:p#11', type='cc.ScrollView', node='main:p#0', content=None, brake=.75,
                      sourceControlProfile=dict(defaults={'_N$content': {'sourceField': '_content', 'value': None}}))
        native_controls.plan(scroll, context(ir), [])
        self.assertTrue(scroll['convertible'])
        self.assertTrue(scroll['nativeControl']['contentAssignedByCode'])
        self.assertAlmostEqual(scroll['nativeControl']['decelerationRate'], .25)
        bar = dict(sourceId='main:p#12', type='cc.ProgressBar', node='main:p#0', barSprite='main:p#4', progressMode=2)
        diagnostics = []
        native_controls.plan(bar, context(ir), diagnostics)
        self.assertFalse(bar['convertible'])
        self.assertTrue(any('Filled progress' in d['message'] for d in diagnostics))
        # A scale transition on another node becomes NativeScaleTarget on the control.
        scaled = dict(ir['components'][3])
        scaled['sourceData'] = dict(scaled['sourceData'], _transition=3, _target={'__id__': 1})
        native_controls.plan(scaled, context(ir), diagnostics)
        self.assertTrue(scaled['convertible'])
        self.assertEqual(scaled['nativeControl']['scaleTarget'], 'main:p#1')


class NativePlanIntegrationTests(unittest.TestCase):
    def test_unity_plan_native_mode_converts_3x_controls_the_default_mode_hands_off(self):
        from grea.recovery.io import load, read, write_json
        from grea.recovery.pipeline.package import convert_package
        from grea.recovery.targets import unity
        from .fixtures import PREFAB, normal
        from .test_cocos34 import fixture34
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            config = fixture34(root / 'source')
            write_json(config.parent / 'import' / PREFAB[:2] / (PREFAB + '.a.json'), normal([
                dict(__type__='cc.Prefab', data={'__id__': 1}),
                dict(__type__='cc.Node', _name='View', _children=[{'__id__': 5}], _components=[{'__id__': 2}, {'__id__': 3}, {'__id__': 4}]),
                dict(__type__='cc.UITransform', node={'__id__': 1}, _contentSize=dict(width=50, height=20)),
                dict(__type__='cc.Button', node={'__id__': 1}, _transition=1, _normalColor=dict(r=9, g=8, b=7, a=255)),
                dict(__type__='cc.ScrollView', node={'__id__': 1}, horizontal=False),
                dict(__type__='cc.Node', _name='Text', _parent={'__id__': 1}, _components=[{'__id__': 6}]),
                dict(__type__='cc.RichText', node={'__id__': 5}, _string='<b>hi</b>')]))
            report = convert_package(config.parent, 'unity', root / 'out')
            self.assertNotEqual(report['structuredRecovery']['status'], 'failed', report['structuredRecovery'])
            default = load(read(root / 'out/Structured/UnityProject-plan/plan.json'))
            self.assertFalse(next(c for c in default['components'] if c['type'] == 'cc.Button')['convertible'])
            plan = unity.plan(root / 'out/Structured/normalize/ir.json', 'native', root / 'native-plan', native_controls={})
            by = {c['type']: c for c in plan['components']}
            self.assertTrue(by['cc.Button']['convertible'])
            self.assertEqual(by['cc.Button']['nativeControl']['kind'], 'button')
            self.assertEqual(by['cc.Button']['nativeControl']['colors']['normalColor'], [9, 8, 7, 255])
            self.assertTrue(by['cc.ScrollView']['convertible'])
            self.assertIsNone(by['cc.ScrollView']['nativeControl']['contentNode'])
            self.assertEqual(plan['nativeControls']['policy'], native_controls.POLICY)
            self.assertFalse([d for d in plan['diagnostics'] if 'not yet verified as native Unity controls' in d['message']])
            # UnityStaticRichText.Apply accepts only static projections; native RichText is static markup.
            rich = by['cc.RichText']['staticRichText']
            self.assertEqual((rich['schema'], rich['staticOnly'], rich['richText']), ('grea-recovery-static-richtext/1', True, True))
            # A wrapped width that disagrees with the node width stays a gap instead of failing the import.
            from grea.recovery.io import stage_document
            ir = stage_document(root / 'out/Structured/normalize/ir.json')
            text = next(c for c in ir['components'] if c['type'] == 'cc.RichText')
            text['maxWidth'] = 999
            for c in ir['components']:
                if c['type'] == 'cc.RichText':
                    c.setdefault('sourceData', {})['_maxWidth'] = 999
            context = native_controls.Context(ir, {n['sourceId'] for n in ir['nodes']}, set(), set(), [], lambda x: x, {})
            gaps = []
            native_controls.plan_richtext(dict(text), context, gaps)
            self.assertIn('RichText maxWidth differs from its node width', gaps)
            # One Unity GameObject holds one Graphic: a RichText beside a Label stays a gap.
            label = dict(sourceId='l', node='n', type='cc.Label', convertible=True)
            rich = dict(sourceId='r', node='n', type='cc.RichText', convertible=True, nativeControl=dict(kind='richText'),
                        staticRichText=dict(convertible=True, renderReady=True))
            alone = dict(sourceId='a', node='m', type='cc.RichText', convertible=True, nativeControl=dict(kind='richText'))
            diagnostics = []
            native_controls.settle_shared_nodes([label, rich, alone], diagnostics)
            self.assertEqual((label['convertible'], rich['convertible'], alone['convertible']), (True, False, True))
            self.assertFalse(rich['staticRichText']['renderReady'])
            self.assertEqual([d['message'] for d in diagnostics], ['RichText shares its node with another graphic'])
            # One Selectable per GameObject: an extra Button folds its transition and clicks into the kept control.
            def control(sid, node, typ, kind, **spec):
                return dict(sourceId=sid, node=node, type=typ, convertible=True, enabled=True,
                            nativeType='UnityEngine.UI.' + ('Toggle' if kind == 'toggle' else 'Button'),
                            nativeControl=dict(kind=kind, interactable=True, **spec))
            button = control('b', 't', 'cc.Button', 'button', transition=3, targetNode='t', zoomScale=0.9, duration=0.2)
            toggle = control('t', 't', 'cc.Toggle', 'toggle', transition=0, targetNode='t')
            diagnostics = []
            native_controls.settle_shared_selectables([button, toggle], diagnostics)
            self.assertEqual((button['convertible'], toggle['convertible']), (False, True))
            self.assertEqual((toggle['transition'], toggle['zoomScale'], toggle['nativeControl']['transition']), (3, 0.9, 3))
            self.assertEqual(button['nativeControl']['mergedInto'], 't')
            self.assertEqual([d['code'] for d in diagnostics], ['NATIVE_CONTROL_MERGED'])
            calls = [dict(status='bound', method='m')]
            first = control('b1', 'u', 'cc.Button', 'button', transition=0)
            second = control('b2', 'u', 'cc.Button', 'button', transition=0)
            second['persistentCalls'] = list(calls)
            native_controls.settle_shared_selectables([first, second], diagnostics)
            self.assertEqual((first['persistentCalls'], second['persistentCalls']), (calls, []))
            clicked = control('c', 'v', 'cc.Button', 'button', transition=0)
            clicked['persistentCalls'] = list(calls)
            scaled = control('s', 'v', 'cc.Toggle', 'toggle', transition=1, colors={})
            colored = control('k', 'w', 'cc.Button', 'button', transition=3, targetNode='w')
            checked = control('w', 'w', 'cc.Toggle', 'toggle', transition=1, colors={})
            diagnostics = []
            native_controls.settle_shared_selectables([clicked, scaled, colored, checked], diagnostics)
            self.assertEqual([d['message'] for d in diagnostics],
                             ['Button click events on a node whose Toggle has no click event',
                              'Selectables on one node use different transitions'])
            sized = dict(sourceId='s', node='g', type='cc.Label', convertible=True, overflow=0)
            layout = dict(sourceId='y', node='g', type='cc.Layout', convertible=True)
            native_controls.settle_shared_nodes([sized, layout], diagnostics)
            self.assertEqual((sized['convertible'], layout['convertible']), (True, False))

    @unittest.skipUnless(shutil.which('node'), 'Node unavailable')
    def test_package_option_plans_native_controls_through_the_public_route(self):
        from grea.recovery.io import load, read, write_json
        from grea.recovery.pipeline.package import convert_package
        from .fixtures import PREFAB, normal
        from .test_cocos34 import fixture34
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            config = fixture34(root / 'source')
            write_json(config.parent / 'import' / PREFAB[:2] / (PREFAB + '.a.json'), normal([
                dict(__type__='cc.Prefab', data={'__id__': 1}),
                dict(__type__='cc.Node', _name='View', _components=[{'__id__': 2}, {'__id__': 3}]),
                dict(__type__='cc.UITransform', node={'__id__': 1}, _contentSize=dict(width=50, height=20)),
                dict(__type__='cc.Button', node={'__id__': 1}, _transition=3, _zoomScale=0.9)]))
            report = convert_package(config.parent, 'unity6', root / 'out', native_unity_controls=True)
            self.assertNotEqual(report['structuredRecovery']['status'], 'failed', report['structuredRecovery'])
            self.assertEqual(report['nativeUnityControls']['policy'], native_controls.POLICY)
            plan = load(read(root / 'out/Structured/UnityProject-plan/plan.json'))
            button = next(c for c in plan['components'] if c['type'] == 'cc.Button')
            self.assertTrue(button['convertible'])
            self.assertEqual(button['nativeControl']['kind'], 'button')
            self.assertEqual(plan['nativeControls']['policy'], native_controls.POLICY)


class ClassScanTests(unittest.TestCase):
    def test_scan_resolves_classes_decorators_bases_and_constants(self):
        rows = scanned(PANEL, STYLED, CONSTANTS)
        index = ClassIndex(rows)
        panel = next(c for m in rows for c in m['classes'] if c['ccclass'] == 'SamplePanel')
        self.assertEqual([(f['name'], f['kind']) for f in panel['fields']],
                         [('title', 'decorated'), ('badge', 'decorated'), ('_count', 'plain')])
        self.assertEqual([(m['name'], m['kind']) for m in panel['methods']],
                         [('onLoad', 'method'), ('add', 'method'), ('bump', 'method'), ('show', 'method'), ('mix', 'method'),
                          ('mode', 'method'), ('count', 'get')])
        self.assertEqual(index.namespaces['PanelConst'], {'OPEN': {'literal': 'open'}, 'Count': {'literal': 2},
                                                          'Group': {'members': {'TAB': {'literal': 'TAB'}}}})
        options = index.plan_options()
        self.assertEqual(options['classNames'], {'panelScript000000000001': 'SamplePanel', 'styledLabel00000000001': 'StyledLabel'})
        self.assertEqual(options['builtinBases'], {'styledLabel00000000001': 'cc.Label'})
        panel_module = next(m for m in rows if m['moduleName'] == 'samplepanel')
        self.assertEqual(sorted(m['moduleName'] for m in index.closure([panel_module])), ['panelconst', 'samplepanel'])

    def test_lowering_classifies_each_method_and_emits_only_proven_bodies(self):
        rows = scanned(PANEL, STYLED, CONSTANTS)
        index = ClassIndex(rows)
        module = next(m for m in rows if m['moduleName'] == 'samplepanel')
        owner = ClassLowering(index, module, module['classes'][0])
        text, methods = lower_class(owner)
        status = {m['name']: (m['status'], m['holes'][0]['kind'] if m['holes'] else None) for m in methods}
        self.assertEqual(status['onLoad'], ('native', None))
        self.assertEqual(status['add'], ('native', None))  # its parameter type comes from bump's call site
        self.assertEqual(status['bump'], ('native', None))
        self.assertEqual(status['show'], ('agent', 'untyped-param'))
        self.assertEqual(status['mix'], ('manual', 'manual-construct'))
        self.assertEqual(status['mode'], ('native', None))
        self.assertEqual(status['count'], ('native', None))
        self.assertEqual(owner.fields, {'title': 'TMP_Text', 'badge': 'GameObject', '_count': 'int'})
        self.assertIn('this.title.text = ("x" + this._count);', text)
        self.assertIn('this.badge.SetActive((this._count > 0));', text)
        self.assertIn('return PanelConst.OPEN;', text)
        self.assertIn('throw new System.NotImplementedException("GREA agent: show");', text)
        self.assertIn('void Awake()', text)


class ConfigRecordTests(unittest.TestCase):
    def test_columns_are_typed_from_all_actual_values(self):
        sheet = records.type_sheet({'1': dict(id=1, cost=5, note='', mix=3, tags=[1, 2], open='', ratio=0.5),
                                    '2': dict(id=2, cost='', note='x', mix='3;4', tags=[], open='', ratio=2)}, 'SampleRow')
        decisions = {k: (v['type'], v['decision']) for k, v in sheet['columns'].items()}
        self.assertEqual(decisions, {'id': ('int', 'number'), 'cost': ('int?', 'number-absent-as-empty'),
                                     'note': ('string', 'string'), 'mix': ('string', 'union'),
                                     'tags': ('List<int>', 'array'), 'open': ('string', 'all-empty'),
                                     'ratio': ('double', 'number')})
        self.assertEqual(sheet['keyType'], 'int')
        self.assertIn('public int? cost;', records.emit(dict(sheet, source='sample', sheet='1'), 'Ns'))


class OracleTests(unittest.TestCase):
    def test_value_helpers_agree_with_javascript_on_the_same_values(self):
        if not shutil.which('node'):
            self.skipTest('node is required for the JavaScript oracle')
        from grea.recovery.code.js import native_unity_oracle as oracle
        try:
            from grea.host.roslyn import resolve_toolchain
            toolchain = resolve_toolchain()
        except ValueError as error:
            self.skipTest(str(error))
        sheet = records.type_sheet({'1': dict(n=3, s='12abc'), '2': dict(n='', s=''), '3': dict(n=0, s='%%1%%')}, 'Row')
        cases = oracle.cases({('t', '1'): sheet}, {('t', '1'): {'1': dict(n=3, s='12abc'), '2': dict(n='', s=''), '3': dict(n=0, s='%%1%%')}})
        source = (Path(__file__).parents[2] / 'src/grea/recovery/targets/NativeGameValues.cs').read_text(encoding='utf-8')
        result = oracle.compare(cases, source, toolchain)
        self.assertTrue(result['lengthsMatch'])
        self.assertEqual(result['mismatches'], [])
        self.assertEqual(result['cases'], 3 * 2 + 3 * 4)


class EditorAdapterCompileTests(unittest.TestCase):
    def test_native_control_adapter_compiles_against_unity(self):
        editor = os.environ.get('GREA_TEST_UNITY_EDITOR')
        assemblies = os.environ.get('GREA_TEST_UGUI_ASSEMBLIES')
        if not editor or not assemblies:
            self.skipTest('Set GREA_TEST_UNITY_EDITOR (Unity.app/Contents) and GREA_TEST_UGUI_ASSEMBLIES (dir with UnityEngine.UI.dll)')
        from grea.host.roslyn import resolve_toolchain
        from grea.recovery.code.js.native_unity_pilot import compile_csharp, unity_references
        lib = Path(assemblies)
        refs = unity_references(editor, [lib / 'UnityEngine.UI.dll', lib / 'Unity.TextMeshPro.dll',
                                         Path(editor) / 'Resources/Scripting/Managed/UnityEditor.dll'])
        targets = Path(__file__).parents[2] / 'src/grea/recovery/targets'
        with tempfile.TemporaryDirectory() as temp:
            ok, errors = compile_csharp([targets / n for n in ('UnityNativeControls.cs', 'NativeProgressBar.cs', 'NativeSlider.cs', 'NativeScaleTarget.cs',
                                                                'NativeGameSupport.cs', 'NativeGameValues.cs')],
                                        refs, resolve_toolchain(), Path(temp))
        self.assertTrue(ok, errors)


if __name__ == '__main__':
    unittest.main()


def test_native_toggles_skip_the_static_toggle_binding():
    # Native-control Toggles carry no static toggle spec; requiring one failed the saved-scene readback.
    from pathlib import Path
    source = (Path(__file__).parents[2] / 'src/grea/recovery/targets/UnityStaticFieldIntegration.cs').read_text()
    rule = source[source.index('static bool HasStaticToggles'):source.index('static UnityStaticToggle.Readback ReadStaticToggles')]
    assert 'c.nativeControl==null||string.IsNullOrEmpty(c.nativeControl.kind)' in rule


def test_richtext_fit_waits_for_an_initialized_label():
    # Prefab contents are built before TMP Awake; GetTextInfo would hit its missing renderer and mesh.
    from pathlib import Path
    source = (Path(__file__).parents[2] / 'src/grea/recovery/targets/CreatorComponentVisuals.cs').read_text()
    fit = source[source.index('static void FitRichText'):]
    assert fit.index('if (label.mesh == null) return;') < fit.index('label.GetTextInfo(')


def test_prefab_receipts_are_refreshed_after_fixed_asset_adoption():
    # Adoption saves Prefabs after their receipts were written; the verifier compares receipts with the files.
    from pathlib import Path
    source = (Path(__file__).parents[2] / 'src/grea/recovery/targets/UnityImporter.cs').read_text()
    finish = source[source.index('        MaterializeNativeAssetFields();\n'):]
    assert finish.index('RefreshPrefabReceiptHashes();') < finish.index('WriteAggregateReadback(')


def test_scale_transition_controller_serves_any_native_selectable():
    # A Toggle (or a Button merged into it) with a scale transition takes the same Animator controller.
    from pathlib import Path
    source = (Path(__file__).parents[2] / 'src/grea/recovery/targets/UnityImporter.cs').read_text()
    assert 'static void ConfigureScaleButton(GameObject go,UnityEngine.UI.Selectable button,ComponentSpec spec)' in source
    assert 'control is UnityEngine.UI.Selectable scaled&&spec.nativeControl.transition==3' in source
    assert '!GreaNativeControls.ConfigureScaleTarget(spec.nativeControl,go,nodeMap,diagnostics,spec.sourceId)' in source


def test_progress_carrier_slider_is_rebound_on_instances():
    # The source runtime adds a Slider carrier beside a native progress bar on the saved template only.
    from pathlib import Path
    source = (Path(__file__).parents[2] / 'src/grea/recovery/targets/SourceComponentImporter.cs').read_text()
    rule = source[source.index('static bool IsBindingAttached'):source.index('static partial void IsDeferredSourceRuntimeComponent')]
    assert 'component is Slider && component.GetComponent<NativeProgressBar>() != null' in rule


def test_the_stencil_writer_of_a_circle_mask_follows_the_mask_on_instances():
    # Binding puts an Image on the saved template of a mask without a picture; an instance has none to pair with it.
    from pathlib import Path
    targets = Path(__file__).parents[2] / 'src/grea/recovery/targets'
    source = (targets / 'SourceComponentImporter.cs').read_text()
    rule = source[source.index('static partial void IsDeferredSourceRuntimeComponent'):]
    writer = rule.index('stencil.IsStencilOnly(writer)')
    assert rule.index('IsDeferredSourceRuntimeComponent(stencil,plan,source,previous,ref deferred);') > writer
    # The CanvasRenderer beside it asks for the same Graphic, so the rule must come first.
    assert 'component is CanvasRenderer renderer' in rule and writer < rule.index('var bindings=marker.components')
    mask = (targets / 'CreatorStencilMask.cs').read_text()
    assert 'public bool IsStencilOnly(Graphic graphic) => graphic && StencilOnlyGraphic() == graphic;' in mask


def test_static_reference_resolves_planned_native_controls_first():
    # Readback and code references must find TMP_InputField / NativeProgressBar,
    # not the source-runtime EditBox or Slider carrier on the same node.
    from pathlib import Path
    root = Path(__file__).parents[2] / 'src/grea/recovery/targets'
    source = (root / 'UnityStaticFieldIntegration.cs').read_text()
    rule = source[source.index('static UnityEngine.Object StaticReference'):]
    native = rule.index('GreaNativeControls.Find(c.nativeControl,node)')
    assert native < rule.index('c.type=="cc.EditBox"') and native < rule.index('case "cc.ProgressBar"')
    controls = (root / 'UnityNativeControls.cs').read_text()
    assert 'public static Behaviour Find(Spec spec, GameObject go)' in controls
    assert '"inputField" => go.GetComponent<TMPro.TMP_InputField>()' in controls
    assert '"progressBar" => go.GetComponent<NativeProgressBar>()' in controls
