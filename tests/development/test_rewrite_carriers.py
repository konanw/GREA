import json
import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import carriers

CARRIER = '''// Generated disabled static-field carrier. No source behavior is implemented.
using UnityEngine;

namespace Grea.StaticFields.N1
{
    public sealed class StaticFields_T_07525uwqVFG9JGs6_AatR8_12d5f5b7d184 : MonoBehaviour
    {
        [SerializeField, HideInInspector] public string __greaRecoverySourceId = string.Empty;
        [SerializeField] public double __sf_000_countMode = 0d;
        [SerializeField] public UnityEngine.Object __sf_001_icon = null;
        [SerializeField] public string __sf_002_extra = string.Empty;
    }
}
'''
OTHER = CARRIER.replace('07525uwqVFG9JGs6_AatR8_12d5f5b7d184', '0b94eRRXJdGqp3Z_y0KpcrZ_7be4bfb3dd1f')
TARGET = '''using UnityEngine;
using UnityEngine.Serialization;
using UnityEngine.UI;

namespace Game.Items
{
    public sealed class CommonItem : MonoBehaviour
    {
        public int countMode;
        [FormerlySerializedAs("icon")] [SerializeField] private Image iconImage;
    }
}
'''
GUID_CARRIER = '11111111111111111111111111111111'
GUID_OTHER = '22222222222222222222222222222222'
GUID_TARGET = '33333333333333333333333333333333'
GUID_NESTED = '44444444444444444444444444444444'
PREFAB = f'''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &100
GameObject:
  m_Name: item
--- !u!114 &200
MonoBehaviour:
  m_GameObject: {{fileID: 100}}
  m_Enabled: 0
  m_Script: {{fileID: 11500000, guid: {GUID_CARRIER}, type: 3}}
  m_Name:
  m_EditorClassIdentifier: Assembly-CSharp::Grea.StaticFields.N1.StaticFields_T_07525uwqVFG9JGs6_AatR8_12d5f5b7d184
  __greaRecoverySourceId: gameAsset:abc#35
  __sf_000_countMode: 1
  __sf_001_icon: {{fileID: 300}}
  __sf_002_extra: '{{"kind":"string"}}'
--- !u!114 &201
MonoBehaviour:
  m_Script: {{fileID: 11500000, guid: {GUID_OTHER}, type: 3}}
  __sf_000_countMode: 2
'''
OUTER = f'''%YAML 1.1
--- !u!1001 &900
PrefabInstance:
  m_Modification:
    m_Modifications:
    - target: {{fileID: 200, guid: {GUID_NESTED}, type: 3}}
      propertyPath: __sf_000_countMode
      value: 3
      objectReference: {{fileID: 0}}
    - target: {{fileID: 200, guid: {GUID_NESTED}, type: 3}}
      propertyPath: __greaRecoverySourceId
      value: gameAsset:abc#35
      objectReference: {{fileID: 0}}
    - target: {{fileID: 201, guid: {GUID_NESTED}, type: 3}}
      propertyPath: __sf_000_countMode
      value: 4
      objectReference: {{fileID: 0}}
'''


def meta(guid):
    return f'fileFormatVersion: 2\nguid: {guid}\n'


class CarrierAdoptionTests(unittest.TestCase):
    def project(self, tmp):
        root = Path(tmp)
        code = root / 'Assets/Game/Scripts'
        (code / 'StaticFields').mkdir(parents=True)
        (code / 'Items').mkdir()
        for name, text, guid in (('StaticFields_T_07525uwqVFG9JGs6_AatR8_12d5f5b7d184', CARRIER, GUID_CARRIER),
                                 ('StaticFields_T_0b94eRRXJdGqp3Z_y0KpcrZ_7be4bfb3dd1f', OTHER, GUID_OTHER)):
            (code / 'StaticFields' / f'{name}.cs').write_text(text)
            (code / 'StaticFields' / f'{name}.cs.meta').write_text(meta(guid))
        (code / 'Items/CommonItem.cs').write_text(TARGET)
        (code / 'Items/CommonItem.cs.meta').write_text(meta(GUID_TARGET))
        (code / 'Items/Game.Items.asmdef').write_text(json.dumps(dict(name='Game.Items')))
        prefabs = root / 'Assets/Game/Content'
        prefabs.mkdir(parents=True)
        (prefabs / 'Item.prefab').write_text(PREFAB)
        (prefabs / 'Item.prefab.meta').write_text(meta(GUID_NESTED))
        (prefabs / 'Window.prefab').write_text(OUTER)
        (prefabs / 'Window.prefab.meta').write_text(meta('5' * 32))
        mapping = root / 'map.json'
        mapping.write_text(json.dumps([dict(carrier='07525uwqVFG9JGs6/+AatR8', script='Assets/Game/Scripts/Items/CommonItem.cs'),
                                       dict(carrier='ffffffNotThere', script='Assets/Game/Scripts/Items/CommonItem.cs')]))
        return root, prefabs, mapping

    def test_rewrites_components_and_nested_overrides_only_for_mapped_carriers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, prefabs, mapping = self.project(tmp)
            dry = carriers.adopt(root, mapping, dry_run=True)
            self.assertEqual((dry['changedFiles'], dry['unmatched']), (2, ['ffffffNotThere']))
            self.assertEqual((prefabs / 'Item.prefab').read_text(), PREFAB)
            report = root / 'report.json'
            result = carriers.adopt(root, mapping, delete_unused=True, report_path=report)
            item = (prefabs / 'Item.prefab').read_text()
            self.assertIn(f'm_Script: {{fileID: 11500000, guid: {GUID_TARGET}, type: 3}}', item)
            self.assertIn('m_EditorClassIdentifier: Game.Items::Game.Items.CommonItem', item)
            self.assertIn('  countMode: 1\n  icon: {fileID: 300}\n  extra:', item)
            self.assertNotIn('__greaRecoverySourceId', item)
            self.assertIn(f'guid: {GUID_OTHER}, type: 3}}\n  __sf_000_countMode: 2', item)
            outer = (prefabs / 'Window.prefab').read_text()
            self.assertIn('propertyPath: countMode\n      value: 3', outer)
            self.assertNotIn('__greaRecoverySourceId', outer)
            self.assertIn('propertyPath: __sf_000_countMode\n      value: 4', outer)
            self.assertEqual(result['undeclared'], {'Assets/Game/Scripts/Items/CommonItem.cs': ['extra']})
            self.assertEqual(result['deleted'], 1)
            self.assertFalse((root / 'Assets/Game/Scripts/StaticFields/StaticFields_T_07525uwqVFG9JGs6_AatR8_12d5f5b7d184.cs.meta').exists())
            self.assertTrue((root / 'Assets/Game/Scripts/StaticFields/StaticFields_T_0b94eRRXJdGqp3Z_y0KpcrZ_7be4bfb3dd1f.cs').exists())
            full = json.loads(report.read_text())['targets']['Assets/Game/Scripts/Items/CommonItem.cs']
            self.assertEqual((full['components'], full['overrides']), (1, {'countMode': 1}))
            again = carriers.adopt(root, mapping)
            self.assertEqual((again['changedFiles'], again['carriers']), (0, 0))

    def test_target_file_must_declare_its_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, mapping = self.project(tmp)
            (root / 'Assets/Game/Scripts/Items/CommonItem.cs').write_text(TARGET.replace('class CommonItem', 'class Other'))
            with self.assertRaises(Exception):
                carriers.adopt(root, mapping, dry_run=True)

    def test_fields_of_base_classes_and_partial_parts_count_as_declared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, prefabs, _ = self.project(tmp)
            items = root / 'Assets/Game/Scripts/Items'
            (items / 'BadgeItem.cs').write_text('namespace Game.Items\n{\n    public sealed partial class BadgeItem : CommonItem\n'
                                                '    {\n    }\n}\n')
            (items / 'BadgeItem.cs.meta').write_text(meta('6' * 32))
            (items / 'BadgeItem.Extra.cs').write_text('namespace Game.Items\n{\n    public sealed partial class BadgeItem\n'
                                                      '    {\n        [SerializeField] private string extra;\n    }\n}\n')
            mapping = root / 'badge.json'
            mapping.write_text(json.dumps([dict(carrier='0b94eRRXJdGqp3Z/y0KpcrZ', script='Assets/Game/Scripts/Items/BadgeItem.cs')]))
            (prefabs / 'Item.prefab').write_text(PREFAB.replace('  __sf_000_countMode: 2', '  __sf_000_countMode: 2\n  __sf_002_extra: x'))
            result = carriers.adopt(root, mapping, dry_run=True)
            self.assertEqual((result['carriers'], result['undeclared']), (1, {}))
            (items / 'BadgeItem.Extra.cs').unlink()
            result = carriers.adopt(root, mapping, dry_run=True)
            self.assertEqual(result['undeclared'], {'Assets/Game/Scripts/Items/BadgeItem.cs': ['extra']})
    def test_carrier_named_in_code_is_kept_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, mapping = self.project(tmp)
            user = root / 'Assets/Game/Scripts/Items/Reader.cs'
            user.write_text('class Reader { Grea.StaticFields.N1.StaticFields_T_07525uwqVFG9JGs6_AatR8_12d5f5b7d184 fields; }\n')
            carrier = root / 'Assets/Game/Scripts/StaticFields/StaticFields_T_07525uwqVFG9JGs6_AatR8_12d5f5b7d184.cs'
            result = carriers.adopt(root, mapping, delete_unused=True)
            self.assertEqual(result['deleted'], 0)
            self.assertTrue(carrier.exists())
            self.assertEqual(result['codeUsers'], {carrier.relative_to(root).as_posix(): ['Assets/Game/Scripts/Items/Reader.cs']})
            user.unlink()
            self.assertEqual(carriers.adopt(root, mapping, delete_unused=True)['codeUsers'], {})


def test_carrier_array_overrides_follow_retargeted_template(tmp_path, monkeypatch):
    root, prefabs, mapping = CarrierAdoptionTests().project(tmp_path)
    item = prefabs / 'Item.prefab'
    item.write_text(PREFAB.replace('  __sf_001_icon: {fileID: 300}',
                                   '  __sf_001_icon:\n  - {fileID: 300}\n  - {fileID: 0}'))
    outer = prefabs / 'Window.prefab'
    outer.write_text(OUTER.replace('propertyPath: __sf_000_countMode\n      value: 3\n      objectReference: {fileID: 0}',
                                   "propertyPath: '__sf_001_icon.Array.data[1]'\n"
                                   '      value: \n      objectReference: {fileID: 301}'))
    walk = carriers._walk
    monkeypatch.setattr(carriers, '_walk', lambda *args: iter(sorted(walk(*args))))
    result = carriers.adopt(root, mapping)
    assert result['changedFiles'] == 2
    assert '  icon:\n  - {fileID: 300}\n  - {fileID: 0}' in item.read_text()
    assert "propertyPath: 'icon.Array.data[1]'\n      value: \n      objectReference: {fileID: 301}" in outer.read_text()


if __name__ == '__main__':
    unittest.main()
