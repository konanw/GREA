import json

from grea.recovery.normalize import node_ir
from grea.recovery.pipeline import creator_api_families, creator_node_hierarchy
from grea.recovery.pipeline.creator_package_surface import analyze


def test_node_inventory_separates_receivers_from_sdk_and_static_methods():
    usage = analyze('cocos-member-scan.cjs', b'''
        this.node.scale = 2;
        const point = cc.find('a').convertToWorldSpaceAR({x:1, y:2});
        parent.getChildByName('b').customHint();
        cc.Node.isNode(point);
        function other(cc) { cc.find('a').wrongOwner(); }
    ''')
    receivers = usage['nodeReceivers']
    assert receivers == {'scale': {'nodeProperty': 1}, 'convertToWorldSpaceAR': {'ccFind': 1},
                         'customHint': {'nodeLookup': 1}}
    for baseline in ('24', '38'):
        api = json.loads(creator_api_families.REFERENCES[baseline[0] + '.' + baseline[1]].read_bytes())
        sdk = next(p for p in api['pages'] if p['owner'] == 'cc.Node')
        inventory = creator_node_hierarchy.inventory(sdk, baseline, [{'nodeReceivers': receivers}],
                                                     creator_node_hierarchy.bindings(baseline))
        paths = {row['path']: row for row in inventory['members']}
        assert paths['cc.Node.isNode']['nativeBinding']
        assert 'cc.Node.prototype.isNode' not in paths
        assert paths['cc.Node.prototype.scale']['nativeBinding']
        assert 'cc.Node.prototype.customHint' not in paths
        ranks = {row['member']: row for row in inventory['receiverMemberRanking']}
        assert ranks['customHint'] == dict(member='customHint', occurrences=1, nativeBinding=False)
        assert ranks['convertToWorldSpaceAR']['nativeBinding'] == (baseline == '24')
        assert ('cc.Node.prototype.worldPosition' in paths) == (baseline == '38')
        for member in ('_updateLocalMatrix', '_calculWorldMatrix', '_updateWorldMatrix', '_anchorPoint'):
            binding = paths.get('cc.Node.prototype.' + member, {})
            assert binding.get('nativeBinding', False) == (baseline == '24')


def test_authored_group_and_skew_remain_bound_to_the_original_node():
    node, gaps = node_ir('bundle:asset', 4, {'_groupIndex': 3, '_skewX': -8, '_is3DNode': True})
    assert (node['sourceGroupIndex'], node['sourceSkewX'], node['sourceIs3D']) == (3, -8, True)
    assert any('skew' in gap for gap in gaps)
    other, _ = node_ir('bundle:asset', 5, {})
    assert 'sourceGroupIndex' not in other and 'sourceSkewX' not in other


def test_node_input_and_action_contracts_follow_the_selected_engine():
    old = creator_node_hierarchy.bindings('24')
    modern = creator_node_hierarchy.bindings('38')
    for hosts in (old, modern):
        assert {'cc.Node.prototype.pauseSystemEvents', 'cc.Node.prototype.dispatchEvent',
                'cc.Touch.prototype.getID', 'cc.Node.EventType.TOUCH_START'} <= hosts
    assert {'cc.Event.EventMouse.BUTTON_RIGHT', 'cc.Event.EventTouch.prototype.getEventCode',
            'cc.Node.prototype.getActionByTag', 'cc.Node.prototype.stopActionByTag'} <= old
    assert {'cc.EventMouse.BUTTON_RIGHT', 'cc.EventTouch.prototype.getAllTouches', 'cc.NodeEventType.TOUCH_START'} <= modern
    assert 'cc.Node.prototype.stopActionByTag' not in modern
    assert 'cc.EventTouch' not in old
    assert 'cc.Event.EventTouch' not in modern
    assert {'cc.SystemEvent.EventType.KEY_DOWN', 'cc.Event.EventKeyboard', 'cc.macro.KEY.f1'} <= old
    assert {'cc.InputEventType.KEY_PRESSING', 'cc.EventKeyboard', 'cc.KeyCode.KEY_A'} <= modern
    assert 'cc.InputEventType.KEY_PRESSING' not in old
    for version, hosts, touch in [('2.4', old, 'cc.Event.EventTouch'), ('3.8', modern, 'cc.EventTouch')]:
        contracts = creator_api_families.class_contracts(version, hosts)
        assert all(contracts[name]['instanceState'] for name in ('cc.Event', 'cc.Scene', touch))


def test_node_pool_requires_a_constructor_and_state_in_each_package():
    members = {f'cc.NodePool.prototype.{name}' for name in ('size', 'put', 'get', 'clear')}
    for version, baseline in [('2.4', '24'), ('3.8', '38')]:
        bindings = creator_node_hierarchy.bindings(baseline)
        assert members | {'cc.NodePool'} <= bindings
        assert 'CreatorNodePool.cs' in creator_node_hierarchy.templates(baseline)
        contracts = creator_api_families.class_contracts(version, bindings)
        assert contracts['cc.NodePool']['constructor'] == 'CreatorNodePool'
        assert contracts['cc.NodePool']['instanceState']
        assert 'cc.NodePool' not in creator_api_families.class_contracts(version, members)


def test_component_event_handlers_have_runtime_state_and_the_correct_public_names():
    for version, baseline in [('2.4', '24'), ('3.8', '38')]:
        bindings = creator_node_hierarchy.bindings(baseline)
        contracts = creator_api_families.class_contracts(version, bindings)
        owners = ['cc.Component.EventHandler', 'cc.EventHandler'] if baseline == '38' else ['cc.Component.EventHandler']
        for owner in owners:
            assert {owner, owner + '.emitEvents', owner + '.prototype.emit'} <= bindings
            assert contracts[owner]['constructor'] == 'CreatorComponentEvents'
        assert ('cc.EventHandler' in bindings) == (baseline == '38')
        canonical = 'cc.EventHandler' if baseline == '38' else 'cc.Component.EventHandler'
        paths = ['cc.Component.EventHandler', 'cc.Component.EventHandler.emitEvents',
                 'cc.Node.prototype.getComponentInChildren', 'cc.Component.prototype.addComponent']
        rows = [dict(path=path, conversion='unity_binding', sources={'entry': 1}, uses=1) for path in paths]
        data, _ = creator_api_families.inventory(rows, {}, [dict(entry=True, sha256='entry')], [],
                                                 {}, bindings, (), (), baseline=version)
        assert [r['apiFamily'] for r in rows] == [canonical, canonical, 'cc.Node', 'cc.Component']
        families = {r['owner']: r for r in json.loads(data)['families']}
        for row in rows:
            family = families[row['apiFamily']]
            assert row['path'] in family['runtimePaths']['unity_binding']
            assert row['bindingAssessment']['constructor'] == family['classContract']['constructor']
            assert row['bindingAssessment']['instanceState'] != 'unverified'


def test_live_clone_preserves_shared_references_cycles_holes_and_typed_array_contents(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    from grea.recovery.pipeline.creator_component_types import ROOT
    from recovery.code.js.test_code_draft_environment import compile_check

    source = tmp_path / 'game.js'
    source.write_text('define("game.js",function(require,module){module.exports=cc.Component;});require("game.js");')
    main = prepare(source, host_profile='cocos-2.4-registration')
    host = main['report']['hostProfile']
    clone = (ROOT / 'targets/CreatorNodeClone.cs').read_text()
    harness = '''
using System;
using System.Collections.Generic;
using @@NAMESPACE@@;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea {
    public static partial class SourceEngineNodes {
        static object EngineClass(string name) => (object)V.Index((object)V.GlobalValue("cc"),name);
        static object Key(object value,string name) => (object)V.Index(value,name);
        static object HandlerClass => EngineClass("EventHandler");
        public static object Check() {
            @@PROFILE@@.InstallForSource(enableComponentInstances:true);
            V.BindDeclaredConstructor("cc.EventHandler",(r,a)=>V.Undefined);
            object outside=V.Construct(EngineClass("Component"),new object[0]);
            var from=new Record(); var to=new Record(); var original=new Record();
            var items=new Values{from,outside,Values.Hole,original};
            var typed=(object)V.Construct((object)V.GlobalValue("Uint16Array"),new object[]{2});
            V.WriteProperty(typed,0,317);
            original.Add("items",items); original.Add("same",items); original.Add("data",typed);
            var copies=new Dictionary<object,object>{{from,to}};
            var copy=(Record)CloneSerializedValue(original,copies);
            var array=(Values)Key(copy,"items"); object data=Key(copy,"data");
            return new object[]{!ReferenceEquals(original,copy),!ReferenceEquals(array,items),
                ReferenceEquals(array,Key(copy,"same")), ReferenceEquals((object)array[0],to),
                ReferenceEquals((object)array[1],outside),!array.HasSlot(2),ReferenceEquals((object)array[3],copy),
                !ReferenceEquals(data,typed),V.ToNumber((object)V.Index(data,0))};
        }
    }
}
'''
    def render(text):
        return (text.replace('@@NAMESPACE@@', host['namespace']).replace('@@ADAPTER@@', host['valueAdapter'])
                .replace('@@PROFILE@@', host['targetClass']).encode())

    result = compile_check(tmp_path, {**main['files'], 'Clone.cs': render(clone), 'Host.cs': render(harness)},
                           host['namespace'], 'Grea.SourceEngineNodes.Check()')
    assert result == [True, True, True, True, True, True, True, True, 317]
