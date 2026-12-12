import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from grea.recovery.unity.unity_export_trees import file_trees
from grea.recovery.unity.unity_field_readback import ARCHIVE, editor_request, evaluate, value_matches
from grea.recovery.unity.unity_field_scripts import CATALOG
from grea.recovery.unity.unity_handoff import reference_gaps


def node(name, kind, *children):
    return dict(name=name, type=kind, children=list(children))


class FieldRoundTripTests(unittest.TestCase):
    def setUp(self):
        guid = 'a'*32
        self.asset = 'Assets/Config.asset'
        self.target = dict(asset=self.asset, guid=guid, localId='11400000', type='Example.Config', assembly='Example')
        self.ref = dict(asset='Assets/Scene.unity', guid='b'*32, localId='-17', type='UnityEngine.GameObject')
        source_pointer = dict(**{'$type': 'UnityPPtr'}, fileId='0', pathId='-17')
        element = node('data', 'PersistentCall', node('m_Target', 'PPtr<Object>'), node('m_MethodName', 'string'))
        calls = node('m_Calls', 'vector', node('Array', 'Array', node('size', 'int'), element))
        event = node('pressed', 'UnityEvent', node('m_PersistentCalls', 'PersistentCallGroup', calls))
        value = {'m_PersistentCalls': {'m_Calls': [dict(m_Target=source_pointer, m_MethodName='Apply')]}}
        self.entry = dict(key=(0, '0', '1'), containerSha256='e'*64, file='shared.assets', pathId='1', layout='il2cpp-field-metadata',
                          type=self.target['type'], rawSha256='c'*64, target=self.target, scriptGuid='d'*32,
                          name='Config', attached=False, owner=None, enabled=True,
                          fields=dict(pressed=(event, value), oldValue=(node('oldValue', 'int'), 17)))
        self.map = SimpleNamespace(target=lambda owner, ptr: ptr['pathId'], locate=lambda key: self.ref)
        self.native = dict(self.target, name='Config', json=json.dumps({'MonoBehaviour': {'pressed': value, 'value': 17}}),
                           aliases=[dict(source='oldValue', target='value')], references=[
                               dict(property='m_Script', type='UnityEditor.MonoScript', localId='11500000', guid='d'*32, missing=False),
                               dict(self.ref, property='pressed.m_PersistentCalls.m_Calls.Array.data[0].m_Target', missing=False)])
        self.reopen = deepcopy(self.native)

    def checks(self, extra=()):
        detail = evaluate(self.map, [self.entry], dict(objects=[self.native]), dict(objects=[self.reopen, *extra]))
        return detail['objects'][0]['counts']

    def test_native_listener_receiver_alias_and_exact_signed_identity_survive(self):
        checks = self.checks()
        self.assertEqual((checks['nativeFields'], checks['nonNullReferencesVerified'], checks['persistentListenersVerified']), (2, 1, 1))
        self.assertEqual(checks['completeObjects'], 1)
        self.reopen['references'][1]['localId'] = '17'
        checks = self.checks()
        self.assertEqual((checks['nativeFields'], checks.get('persistentListenersVerified', 0), checks['completeObjects']), (1, 0, 0))

    def test_wrong_script_and_same_name_different_asset_fail(self):
        self.reopen['references'][0]['localId'] = '42'
        self.assertEqual(self.checks()['boundObjects'], 0)
        self.reopen = deepcopy(self.native)
        self.reopen['references'][1]['guid'] = 'f'*32
        self.assertEqual(self.checks().get('nonNullReferencesVerified', 0), 0)

    def test_retired_members_require_source_hash_owner_and_value_after_reopen(self):
        del self.entry['fields']['pressed']
        self.native['json'] = self.reopen['json'] = '{"MonoBehaviour":{}}'
        source = editor_request([self.entry])['originals'][0]
        member = source['members'][0]
        owner = dict(self.target, property='owner')
        archive = dict(asset=self.asset, type=ARCHIVE, references=[owner],
                       json=json.dumps({'MonoBehaviour': dict(sourceSha256=self.entry['rawSha256'], members=[member])}))
        self.assertEqual(self.checks([archive])['fieldsWithCompatibility'], 1)
        self.assertEqual(self.checks([archive])['nativeFields'], 0)
        owner['localId'] = '2'
        self.assertEqual(self.checks([archive])['unresolvedFields'], 1)
        owner['localId'] = self.target['localId']
        archive['json'] = archive['json'].replace('17', '18')
        self.assertEqual(self.checks([archive])['completeObjects'], 0)

    def test_primitive_migrations_must_preserve_value_exactly(self):
        self.assertTrue(value_matches(node('v', 'UInt8'), 1, True))
        self.assertFalse(value_matches(node('v', 'UInt8'), 2, True))
        self.assertTrue(value_matches(node('v', 'int'), 0, 0.0))
        self.assertFalse(value_matches(node('v', 'SInt64'), 2**53+1, float(2**53+1)))
        self.assertFalse(value_matches(node('v', 'float'), -0.0, 0.0))

    def test_unsupported_serialized_file_stays_unmodified(self):
        with self.assertRaisesRegex(ValueError, 'Unsupported serialized file version'):
            file_trees(SimpleNamespace(header=SimpleNamespace(version=23)), {}, {})

    def test_package_script_is_available_only_with_exact_package_and_script_tuple(self):
        pkg = json.loads(CATALOG.read_text())
        guid = next(iter(next(iter(pkg['assemblies'].values())).values()))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'Assets').mkdir()
            (root/'Packages').mkdir()
            manifest = root/'Packages/manifest.json'
            manifest.write_text(json.dumps(dict(dependencies={pkg['package']: pkg['version']})))
            (root/'Assets/Config.asset').write_text('%YAML 1.1\n  m_Script: {fileID: 11500000, guid: '+guid+', type: 3}\n  other: {fileID: 1, guid: '+guid+', type: 2}\n')
            self.assertEqual(reference_gaps(root)[0]['references'], 1)
            manifest.write_text('{"dependencies":{}}')
            self.assertEqual(reference_gaps(root)[0]['references'], 2)
