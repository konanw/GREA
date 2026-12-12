import copy
import unittest
from grea.recovery.normalize import component_ir, expand_nodes, node_ir, quarantine_graphs
from grea.recovery.sources.compiled import ParseError


class PrefabGraphSourceEdgeTests(unittest.TestCase):
    def test_inline_prefab_data_and_children_keep_source_paths_and_input_bytes(self):
        source = [{'__type__':'cc.Prefab', 'data':{'__type__':'cc.Node', '_name':'root',
                   '_children':[{'__type__':'cc.Node', '_name':'child'}]}}]
        original = copy.deepcopy(source)
        expanded = list(expand_nodes(source, 'b:p'))
        self.assertEqual([x[0] for x in expanded], [0, '0/data', '0/data/_children/0'])
        ir = dict(nodes=[node_ir('b:p', index, obj)[0] for index, obj in expanded if obj['__type__']=='cc.Node'],
                  components=[], prefabInstances=[], diagnostics=[])
        self.assertEqual(quarantine_graphs(ir), {})
        self.assertEqual(ir['nodes'][1]['parent'], 'b:p#0/data')
        from grea.recovery.prefab.static.prefab_static_fields import extract_static_fields
        from grea.recovery.prefab.prefab_completeness import audit
        manifest = dict(sourceProfile='cocos-2.4.15-bundle', assets=[dict(
            sourceId='b:p', kind='cc.Prefab', document=dict(instances=source, root=0))])
        self.assertEqual(extract_static_fields(manifest, ir)['components'], [])
        report = audit(manifest, ir, ['b:p'])
        self.assertEqual({row['sourceId'] for row in report['nodes']},
                         {'b:p#0/data', 'b:p#0/data/_children/0'})
        self.assertFalse(any(row['code'] == 'IR_NODE_WITHOUT_SOURCE' for row in report['diagnostics']))
        self.assertEqual(source, original)
