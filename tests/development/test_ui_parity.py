import json
import tempfile
import unittest
from pathlib import Path

from grea.development.ui_parity import audit_tree, run

NODES = [
    dict(p='W', self=True, active=True, c=['RectTransform', 'RecoveredSourceNode', 'ShopWindow'],
         src=dict(id='a#1', name='W', b=[dict(type='5f1aX', enabled=True, native='ShopWindow', nativeEnabled=True)])),
    dict(p='W/item', self=True, active=True, c=['RectTransform', 'StaticFields_T_07525_ab', 'Image'], s=None,
         src=dict(id='a#2', name='item', b=[dict(type='07525', enabled=True, native='StaticFields_T_07525_ab', nativeEnabled=False),
                                             dict(type='cc.Sprite', enabled=True, native='Image', nativeEnabled=True)])),
    dict(p='W/gone', self=False, active=False, c=['RectTransform', '(missing script)'],
         src=dict(id='a#3', name='gone', b=[dict(type='cc.Label', enabled=True, native=None)])),
    dict(p='W/btn', self=True, active=True, c=['RectTransform', 'Button(disabled)', 'Other'],
         src=dict(id='a#4', name='btn', b=[dict(type='cc.Button', enabled=True, native='Button', nativeEnabled=False),
                                            dict(type='9abc', enabled=True, native='Other', nativeEnabled=True)])),
]


class SourceParityTests(unittest.TestCase):
    def test_component_errors_and_runtime_warnings(self):
        report = audit_tree(NODES, {'9abc': 'TabButton', '5f1aX': 'ShopWindow'})
        rules = {(f['path'], f['rule']) for f in report['findings']}
        self.assertEqual(rules, {('W/item', 'carrier'), ('W/item', 'empty-sprite'), ('W/gone', 'missing-script'),
                                 ('W/gone', 'component-lost'), ('W/btn', 'enabled-differs'), ('W/btn', 'wrong-component')})
        self.assertEqual((report['status'], report['errors'], report['warnings'], report['sourceNodes']), ('failed', 4, 2, 4))

    def test_clean_tree_passes_and_command_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / 'tree.json'
            tree.write_text(json.dumps(dict(nodes=NODES[:1])))
            result = run(str(tree), str(Path(tmp) / 'out'))
            self.assertEqual((result['status'], result['errors']), ('passed', 0))
            self.assertTrue(Path(result['report']).is_file())

    def test_a_tree_without_source_components_is_not_checked(self):
        self.assertEqual(audit_tree([])['status'], 'not_checked')
        self.assertEqual(audit_tree([dict(p='W', c=['Image'])])['status'], 'not_checked')


if __name__ == '__main__':
    unittest.main()
