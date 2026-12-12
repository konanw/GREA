import json
import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import takeover

NODE = 'Assembly-CSharp::Grea.RecoveredSourceNode'
FEEDBACK_GUID = '7adf850beee1b4fe3b87fcc892d4f6e4'


def _node(file_id, go, bindings, refs):
    lines = ['MonoBehaviour:', '  m_ObjectHideFlags: 0', f'  m_GameObject: {{fileID: {go}}}', '  m_Enabled: 1',
             '  m_Script: {fileID: 11500000, guid: 824be0ba5b445a6993aaee79dcdbc3ed, type: 3}', '  m_Name: ',
             f'  m_EditorClassIdentifier: {NODE}', '  sourceId: x', '  components:']
    for b in bindings:
        lines += [f"  - id: {b['id']}", f"    type: {b['type']}", '    authored:', f"      rid: {b['rid']}",
                  '    nativeDefaults: 1', f"    native: {{fileID: {b['native']}}}", '    widget:',
                  '      sourceEnabled: 1', f"    enabled: {b['enabled']}"]
    lines += ['  references:', '    version: 2', '    RefIds:']
    for rid, (cls, data) in refs.items():
        lines += [f'    - rid: {rid}', f'      type: {{class: {cls}, ns: Grea, asm: Grea.Bootstrap.SceneBindings}}',
                  '      data:'] + ['        ' + d for d in data]
    return [f'--- !u!114 &{file_id}'] + lines


def _behaviour(file_id, go, identifier, enabled, extra=()):
    return [f'--- !u!114 &{file_id}', 'MonoBehaviour:', f'  m_GameObject: {{fileID: {go}}}', f'  m_Enabled: {enabled}',
            '  m_Script: {fileID: 11500000, guid: 0123456789abcdef0123456789abcdef, type: 3}', '  m_Name: ',
            f'  m_EditorClassIdentifier: {identifier}', *extra]


def _go(file_id, name, components):
    return [f'--- !u!1 &{file_id}', 'GameObject:', '  m_Component:'] + \
        [f'  - component: {{fileID: {c}}}' for c in components] + [f'  m_Name: {name}', '  m_IsActive: 1']


EVENT = ['  m_OnClick:', '    m_PersistentCalls:', '      m_Calls: []']


def _prefab():
    click = ['has_transition: 1', 'v_transition: 3', 'has_target: 0', 'v_target:', '  assetId: ', '  objectId: ',
             '  native: {fileID: 0}', 'has_clickEvents: 1', 'v_clickEvents:',
             '- target:', '    assetId: ', '    objectId: a#1', '    native: {fileID: 100}',
             '  component: WinUuid', '  handler: hide', '  data: ',
             '- target:', '    assetId: ', '    objectId: a#1', '    native: {fileID: 100}',
             '  component: WinUuid', '  handler: onPick', "  data: 'it''s 2'",
             '- target:', '    assetId: ', '    objectId: a#1', '    native: {fileID: 100}',
             '  component: WinUuid', '  handler: onClaim', '  data: ',
             '- target:', '    assetId: ', '    objectId: a#1', '    native: {fileID: 100}',
             '  component: WinUuid', '  handler: onGone', '  data: x']
    text = ['%YAML 1.1', '%TAG !u! tag:unity3d.com,2011:']
    text += _go(100, 'Window', [101, 102, 103])
    text += ['--- !u!224 &101', 'RectTransform:', '  m_GameObject: {fileID: 100}']
    text += _node(102, 100, [dict(id='a#1/components/0', type='WinUuid', rid=-2, native=103, enabled=1)], {})
    text += _behaviour(103, 100, 'Game.Ui::Game.Ui.Win', 0, ['  label: {fileID: 0}'])
    text += _go(200, 'Close', [201, 202, 203])
    text += ['--- !u!224 &201', 'RectTransform:', '  m_GameObject: {fileID: 200}']
    text += _node(202, 200, [dict(id='a#2/components/0', type='cc.Button', rid=7, native=203, enabled=1)],
                  {7: ('CreatorAuthored/ButtonValues', click)})
    text += _behaviour(203, 200, 'UnityEngine.UI::UnityEngine.UI.Button', 0, ['  m_Interactable: 1'] + EVENT)
    return '\n'.join(text) + '\n'


CODE = '''using System.Threading.Tasks;
namespace Game.Ui
{
    public abstract class WindowBase : UnityEngine.MonoBehaviour
    {
        public void Hide() { }
    }
    public sealed class Win : WindowBase
    {
        public void onPick(string data) { }
        public async Task onClaim() { await Task.Yield(); }
    }
}
'''


ITEM_GUID = 'abcdefabcdefabcdefabcdefabcdef12'
ITEM_CODE = '''namespace Game.Ui
{
    public sealed class Item : UnityEngine.MonoBehaviour
    {
        public void onTap() { }
    }
}
'''


def _item():
    click = ['has_clickEvents: 1', 'v_clickEvents:', '- target:', '    assetId: ', '    objectId: i#1',
             '    native: {fileID: 300}', '  component: ItemUuid', '  handler: onTap', '  data: ']
    text = ['%YAML 1.1', '%TAG !u! tag:unity3d.com,2011:']
    text += _go(300, 'Btn', [301, 302, 303, 304])
    text += ['--- !u!224 &301', 'RectTransform:', '  m_GameObject: {fileID: 300}']
    text += _node(302, 300, [dict(id='i#1/components/0', type='cc.Button', rid=7, native=303, enabled=1),
                             dict(id='i#1/components/1', type='ItemUuid', rid=-2, native=304, enabled=1)],
                  {7: ('CreatorAuthored/ButtonValues', click)})
    text += _behaviour(303, 300, 'UnityEngine.UI::UnityEngine.UI.Button', 1, ['  m_Interactable: 1'] + EVENT)
    text += _behaviour(304, 300, 'Game.Ui::Game.Ui.Item', 1)
    return '\n'.join(text) + '\n'


def _mod(target, path, value='', ref='{fileID: 0}', guid=ITEM_GUID):
    return [f'    - target: {{fileID: {target}, guid: {guid}, type: 3}}', f'      propertyPath: {path}',
            f'      value: {value}', f'      objectReference: {ref}']


def _shop():
    p = 'managedReferences[7].v_clickEvents.Array'
    text = ['%YAML 1.1', '%TAG !u! tag:unity3d.com,2011:']
    text += _go(100, 'Shop', [101, 102, 103])
    text += ['--- !u!224 &101', 'RectTransform:', '  m_GameObject: {fileID: 100}']
    text += _node(102, 100, [dict(id='s#1/components/0', type='WinUuid', rid=-2, native=103, enabled=1)], {})
    text += _behaviour(103, 100, 'Game.Ui::Game.Ui.Win', 1)
    text += ['--- !u!1001 &500', 'PrefabInstance:', '  m_ObjectHideFlags: 0', '  serializedVersion: 2',
             '  m_Modification:', '    serializedVersion: 3', '    m_TransformParent: {fileID: 101}',
             '    m_Modifications:']
    text += _mod(300, 'm_Name', 'Renamed')
    text += _mod(302, f'{p}.size', '3')
    text += _mod(302, f'{p}.data[1].target.native', ref='{fileID: 100}')
    text += _mod(302, f'{p}.data[1].component', 'WinUuid')
    text += _mod(302, f'{p}.data[1].handler', 'onPick')
    text += _mod(302, f'{p}.data[1].data', 'x')
    text += _mod(302, f'{p}.data[2].target.native', ref='{fileID: 600}')
    text += _mod(302, f'{p}.data[2].component', 'ItemUuid')
    text += _mod(302, f'{p}.data[2].handler', 'onTap')
    text += _mod(302, 'components.Array.data[0].enabled', '0')
    text += ['    m_RemovedComponents: []', '    m_RemovedGameObjects: []', '    m_AddedGameObjects: []',
             '    m_AddedComponents: []', f'  m_SourcePrefab: {{fileID: 100100000, guid: {ITEM_GUID}, type: 3}}']
    text += ['--- !u!1 &600 stripped', 'GameObject:', f'  m_CorrespondingSourceObject: {{fileID: 300, guid: {ITEM_GUID}, type: 3}}',
             '  m_PrefabInstance: {fileID: 500}', '  m_PrefabAsset: {fileID: 0}']
    return '\n'.join(text) + '\n'


class TakeoverTests(unittest.TestCase):
    def project(self, root):
        root = Path(root)
        (root / 'Assets/UI').mkdir(parents=True)
        (root / 'Assets/UI/Window.prefab').write_text(_prefab(), encoding='utf-8')
        (root / 'Assets/Code').mkdir()
        (root / 'Assets/Code/Win.cs').write_text(CODE, encoding='utf-8')
        (root / 'Packages/ui').mkdir(parents=True)
        (root / 'Packages/ui/ButtonPressFeedback.cs.meta').write_text(f'fileFormatVersion: 2\nguid: {FEEDBACK_GUID}\n')
        ir = root / 'ir.json'
        ir.write_text(json.dumps(dict(components=[dict(type='cc.Button', sourceId='a#2/components/0', zoomScale=0.9,
                                                       duration=0.2, transition=3)])))
        return root, ir

    def test_events_enabled_and_press_feedback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, ir = self.project(tmp)
            prefab = root / 'Assets/UI/Window.prefab'
            dry = takeover.migrate(root, normalized_ir=ir, dry_run=True, jobs=1)
            self.assertEqual(prefab.read_text(), _prefab())
            self.assertEqual(dry['changedFiles'], 1)
            result = takeover.migrate(root, normalized_ir=ir, jobs=1, report_path=root / 'report.json')
            text = prefab.read_text()
            self.assertEqual(result['counts']['calls'], 4)
            self.assertEqual(result['handlerStatus'], dict(ok=2, signature=1, missing=1))
            self.assertEqual(result['counts']['renamedHandlers'], 1)
            # hide -> Hide on the base class, Void call
            self.assertIn('        m_TargetAssemblyTypeName: Game.Ui.Win, Game.Ui\n        m_MethodName: Hide\n'
                          '        m_Mode: 1', text)
            # data passed as a String call
            self.assertIn('        m_MethodName: onPick\n        m_Mode: 5', text)
            self.assertIn('          m_StringArgument: "it\'s 2"', text)
            self.assertEqual(text.count('      - m_Target: {fileID: 103}'), 4)
            # enabled follows the source flag for the typed component and the button
            self.assertIn('--- !u!114 &103\nMonoBehaviour:\n  m_GameObject: {fileID: 100}\n  m_Enabled: 1', text)
            self.assertIn('--- !u!114 &203\nMonoBehaviour:\n  m_GameObject: {fileID: 200}\n  m_Enabled: 1', text)
            # press feedback on the button object, scaling its own transform
            self.assertEqual(result['counts']['feedbackAdded'], 1)
            self.assertIn(f'guid: {FEEDBACK_GUID}', text)
            self.assertIn('  button: {fileID: 203}\n  visual: {fileID: 201}\n  pressedScale: 0.9\n  duration: 0.2', text)
            go = text[text.index('--- !u!1 &200'):text.index('m_Name: Close')]
            self.assertEqual(go.count('- component:'), 4)
            self.assertTrue(text.endswith('\n'))
            report = json.loads((root / 'report.json').read_text())
            statuses = {h['handler']: (h['status'], h['signature']) for h in report['handlers']}
            self.assertEqual(statuses['onClaim'], ('signature', 'Task onClaim()'))
            self.assertEqual(statuses['onGone'][0], 'missing')
            # idempotent
            again = takeover.migrate(root, normalized_ir=ir, jobs=1)
            self.assertEqual(again['changedFiles'], 0)
            self.assertEqual(prefab.read_text(), text)

    def test_unresolved_targets_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, ir = self.project(tmp)
            prefab = root / 'Assets/UI/Window.prefab'
            prefab.write_text(_prefab().replace('component: WinUuid\n          handler: onPick', 'component: Other\n          handler: onPick')
                              .replace('native: {fileID: 100}\n          component: WinUuid\n          handler: onClaim',
                                       'native: {fileID: 0}\n          component: WinUuid\n          handler: onClaim'))
            result = takeover.migrate(root, jobs=1, dry_run=True)
            self.assertEqual(result['unresolved'], {'component-not-on-target': 1, 'target-node-outside-file': 1})
            self.assertEqual(result['counts']['calls'], 2)

    def test_nested_instance_overrides_become_modifications(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, ir = self.project(tmp)
            (root / 'Assets/Code/Item.cs').write_text(ITEM_CODE, encoding='utf-8')
            (root / 'Assets/UI/Item.prefab').write_text(_item(), encoding='utf-8')
            (root / 'Assets/UI/Item.prefab.meta').write_text(f'fileFormatVersion: 2\nguid: {ITEM_GUID}\n')
            shop = root / 'Assets/UI/Shop.prefab'
            shop.write_text(_shop(), encoding='utf-8')
            result = takeover.migrate(root, jobs=1, sync_enabled=True)
            text = shop.read_text()
            mods = text[text.index('    m_Modifications:'):text.index('    m_RemovedComponents:')]
            self.assertIn('propertyPath: m_Name\n      value: Renamed', mods)
            self.assertIn('managedReferences[7].v_clickEvents.Array.data[1].handler', mods)
            reference = (500 ^ 304) & takeover.STRIP_MASK
            base = f'    - target: {{fileID: 303, guid: {ITEM_GUID}, type: 3}}\n      propertyPath: m_OnClick.m_PersistentCalls.m_Calls'
            self.assertIn(base + '.Array.size\n      value: 3\n', mods)
            self.assertIn(base + f'.Array.data[0].m_Target\n      value: \n      objectReference: {{fileID: {reference}}}', mods)
            self.assertIn(base + '.Array.data[0].m_MethodName\n      value: onTap', mods)
            self.assertIn(base + '.Array.data[1].m_Target\n      value: \n      objectReference: {fileID: 103}', mods)
            self.assertIn(base + '.Array.data[1].m_Mode\n      value: 5', mods)
            self.assertIn(base + '.Array.data[1].m_Arguments.m_StringArgument\n      value: x', mods)
            self.assertIn(base + f'.Array.data[2].m_Target\n      value: \n      objectReference: {{fileID: {reference}}}', mods)
            self.assertIn(f'    - target: {{fileID: 303, guid: {ITEM_GUID}, type: 3}}\n      propertyPath: m_Enabled\n'
                          '      value: 0', mods)
            self.assertEqual(text.count(f'--- !u!114 &{reference} stripped'), 1)
            self.assertIn(f'  m_CorrespondingSourceObject: {{fileID: 304, guid: {ITEM_GUID}, type: 3}}\n'
                          '  m_PrefabInstance: {fileID: 500}', text)
            self.assertGreaterEqual(result['counts']['instanceEvents'], 3)
            self.assertTrue(text.endswith('\n'))
            again = takeover.migrate(root, jobs=1, sync_enabled=True)
            self.assertEqual(again['changedFiles'], 0)
            self.assertEqual(shop.read_text(), text)

    def test_parse_block_handles_nested_sequences_and_quotes(self):
        lines = ['        a: 1', '        list:', '        - x: "q\\"uote"', '          deep:', '            k: v',
                 '        - x: plain words', '            more', '        empty: []', '        flow: {fileID: 3}']
        self.assertEqual(takeover.parse_block(lines, 8),
                         dict(a='1', list=[dict(x='q"uote', deep=dict(k='v')), dict(x='plain words more')], empty=[],
                              flow='{fileID: 3}'))


ARRAY_CODE = '''
namespace Game.Ui;
public class BasePanel : UnityEngine.MonoBehaviour
{
    [UnityEngine.SerializeField, UnityEngine.Serialization.FormerlySerializedAs("__source_items")]
    private UnityEngine.Component[] items;
}
public sealed partial class ArrayPanel : BasePanel
{
    [System.Serializable]
    public struct Row
    {
        [UnityEngine.Serialization.FormerlySerializedAs("key")] public string code;
        public UnityEngine.GameObject node;
    }
    [UnityEngine.Serialization.FormerlySerializedAs("__source_entries")]
    public string authoredEntries;
}
'''


def _record_snapshot(rows):
    return json.dumps([dict(kind='object', value={
        '__type__': dict(kind='string', value='SourceRecord'),
        'node': dict(kind='node_ref', value=node),
        'key': dict(kind='string', value=key),
    }) for node, key in rows], ensure_ascii=False)


def _array_prefab(references=('label-a', '', 'label-a'), snapshot=None):
    payload = _record_snapshot([('node-a', "first's"), ('node-a', '第二')]) if snapshot is None else snapshot
    owner = _node(102, 100, [dict(id='panel', type='PanelSource', rid=-2, native=103, enabled=1)], {})
    at = owner.index('    widget:')
    fields = ['    fields:', '    - name: items', '      storage: __source_items', '      kind: array',
              '      elementKind: component_ref', '      references:']
    fields += [f"      - {value}" for value in references]
    fields += ['    - name: entries', '      storage: __source_entries', '      kind: array', '      mode: snapshot-json']
    owner[at:at] = fields
    target = _node(202, 200, [dict(id='label-a', type='cc.Label', rid=-2, native=203, enabled=1)], {})
    target[target.index('  sourceId: x')] = '  sourceId: node-a'
    source = payload.replace("'", "''")
    lines = _go(100, 'Panel', [102, 103]) + owner
    lines += _behaviour(103, 100, 'Game.Ui::Game.Ui.ArrayPanel', 1,
                        ['  __source_items: []', f"  authoredEntries: '{source}'"])
    lines += _go(200, 'Child', [202, 203]) + target
    lines += _behaviour(203, 200, 'UnityEngine.UI::UnityEngine.UI.Text', 1)
    return '\n'.join(lines) + '\n'


def _array_project(tmp_path):
    (tmp_path / 'Assets').mkdir()
    (tmp_path / 'Assets/ArrayPanel.cs').write_text(ARRAY_CODE)
    (tmp_path / 'Assets/ArrayPanel.Data.cs').write_text(
        'namespace Game.Ui { public sealed partial class ArrayPanel { [UnityEngine.SerializeField] '
        'private System.Collections.Generic.List<Row> entries = new List<Row>(); } }')
    return tmp_path / 'Assets/Template.prefab'


def test_takeover_materializes_alias_array_and_serializable_records(tmp_path):
    template = _array_project(tmp_path)
    before = _array_prefab()
    template.write_text(before)
    report = tmp_path / 'report.json'
    assert takeover.migrate(tmp_path, dry_run=True, jobs=1)['counts']['nativeArraysWritten'] == 2
    assert template.read_text() == before
    result = takeover.migrate(tmp_path, jobs=1, report_path=report)
    text = template.read_text()
    assert result['counts']['nativeArraysWritten'] == 2
    assert result['arrayIssues'] == 0
    assert '  __source_items:\n  - {fileID: 203}\n  - {fileID: 0}\n  - {fileID: 203}\n' in text
    assert '  entries:\n  - node: {fileID: 200}\n    code: "first\'s"\n  - node: {fileID: 200}\n    code: "第二"\n' in text
    assert '  authoredEntries:' in text
    assert takeover.migrate(tmp_path, jobs=1)['changedFiles'] == 0
    assert template.read_text() == text


def test_takeover_reports_missing_and_conflicting_values_without_partial_writes(tmp_path):
    template = _array_project(tmp_path)
    before = _array_prefab(references=('label-a', 'missing'), snapshot=_record_snapshot([('node-a', 'one')]))
    before = before.replace("  authoredEntries:", "  entries:\n  - code: edited\n    node: {fileID: 200}\n  authoredEntries:")
    template.write_text(before)
    report = tmp_path / 'report.json'
    result = takeover.migrate(tmp_path, jobs=1, report_path=report)
    assert result['arrayIssues'] == 2
    assert {item['reason'] for item in json.loads(report.read_text())['arrayIssues']} == {
        'unresolved-source-reference:missing', 'native-array-already-populated'}
    assert template.read_text() == before


def test_takeover_requires_target_field_and_compatible_reference_type(tmp_path):
    template = _array_project(tmp_path)
    (template.parent / 'ArrayPanel.cs').write_text(ARRAY_CODE.replace('UnityEngine.Component[]', 'UnityEngine.UI.Button[]'))
    (template.parent / 'ArrayPanel.Data.cs').write_text('namespace Game.Ui { class Unrelated { public int[] entries; } }')
    before = _array_prefab()
    template.write_text(before)
    result = takeover.migrate(tmp_path, jobs=1)
    assert result['arrayIssues'] == 1
    assert result['changedFiles'] == 0
    assert template.read_text() == before


def test_takeover_overrides_nested_array_size_and_leaves_with_instance_references(tmp_path):
    template = _array_project(tmp_path)
    template.write_text(_array_prefab(references=('label-a',)))
    template.with_suffix('.prefab.meta').write_text(f'guid: {ITEM_GUID}\n')
    parent = template.with_name('Parent.prefab')
    changed_field = 'components.Array.data[0].fields.Array.data[0].references.Array'
    root = _go(300, 'Parent', [302, 303])
    marker = _node(302, 300, [dict(id='local-label', type='cc.Label', rid=-2, native=303, enabled=1)], {})
    marker[marker.index('  sourceId: x')] = '  sourceId: outer-node'
    instance = ['--- !u!1001 &500', 'PrefabInstance:', '  m_Modification:', '    m_Modifications:']
    instance += _mod(102, changed_field + '.size', '2')
    instance += _mod(102, "'" + changed_field + ".data[1]'", 'local-label')
    instance += _mod(103, 'authoredEntries', _record_snapshot([('node-a', 'nested'), ('outer-node', 'outer')]))
    instance += _mod(100, 'm_Name', 'Renamed')
    instance += ['    m_RemovedComponents: []', f'  m_SourcePrefab: {{fileID: 100100000, guid: {ITEM_GUID}, type: 3}}']
    # Unity can save a different stripped file ID for an already referenced nested object.
    stripped = ['--- !u!1 &600 stripped', 'GameObject:',
                f'  m_CorrespondingSourceObject: {{fileID: 200, guid: {ITEM_GUID}, type: 3}}',
                '  m_PrefabInstance: {fileID: 500}', '  m_PrefabAsset: {fileID: 0}']
    parent.write_text('\n'.join(root + marker + _behaviour(303, 300, 'UnityEngine.UI::UnityEngine.UI.Text', 1)
                                + instance + stripped) + '\n')
    result = takeover.migrate(tmp_path, jobs=1)
    assert result['arrayIssues'] == 0
    assert result['counts']['instanceArrays'] == 2
    text = parent.read_text()
    expected = {
        'items.Array.size': ('2', '{fileID: 0}'),
        'items.Array.data[0]': ('', f'{{fileID: {500 ^ 203}}}'),
        'items.Array.data[1]': ('', '{fileID: 303}'),
        'entries.Array.size': ('2', '{fileID: 0}'),
        'entries.Array.data[0].node': ('', '{fileID: 600}'),
        'entries.Array.data[0].code': ('"nested"', '{fileID: 0}'),
        'entries.Array.data[1].node': ('', '{fileID: 300}'),
        'entries.Array.data[1].code': ('"outer"', '{fileID: 0}'),
    }
    assert f'--- !u!114 &{500 ^ 203} stripped' in text
    assert text.count('stripped\n') == 2
    for path, (value, reference) in expected.items():
        assert '\n'.join(_mod(103, path, value, reference)) in text
    assert '\n'.join(_mod(100, 'm_Name', 'Renamed')) in text
    assert takeover.migrate(tmp_path, jobs=1)['changedFiles'] == 0
    assert parent.read_text() == text


def test_takeover_materializes_adopted_carrier_snapshot_and_its_override(tmp_path):
    from grea.development.rewrite import carriers

    template = _array_project(tmp_path)
    guid = '7' * 32
    carrier = template.parent / 'StaticFields_Example_123456789abc.cs'
    carrier.write_text('// static-field carrier\nclass StaticFields_Example_123456789abc {}\n')
    carrier.with_suffix('.cs.meta').write_text(f'guid: {guid}\n')
    (template.parent / 'ArrayPanel.cs.meta').write_text(f'guid: {"9" * 32}\n')
    text = _array_prefab(references=('label-a',))
    text = text.replace('  authoredEntries:', '  __sf_001_entries:')
    text = text.replace('      storage: __source_entries', '      storage: __sf_001_entries')
    head, docs = takeover.split_documents(text)
    owner = next(doc for doc in docs if doc.id == 103)
    owner.set_field('m_EditorClassIdentifier', 'Assembly-CSharp::StaticFields_Example_123456789abc')
    owner.set_field('m_Script', f'{{fileID: 11500000, guid: {guid}, type: 3}}')
    template.write_text(takeover.join_documents(head, docs))
    template.with_suffix('.prefab.meta').write_text(f'guid: {ITEM_GUID}\n')
    instance = ['--- !u!1001 &500', 'PrefabInstance:', '  m_Modification:', '    m_Modifications:']
    instance += _mod(103, '__sf_001_entries', _record_snapshot([('node-a', 'overridden')]))
    instance += [f'  m_SourcePrefab: {{fileID: 100100000, guid: {ITEM_GUID}, type: 3}}']
    outer = template.with_name('Variant.prefab')
    outer.write_text('\n'.join(instance) + '\n')
    adopted = carriers.adopt(tmp_path, [{'carrier': 'Example', 'script': 'Assets/ArrayPanel.cs'}])
    assert adopted['changedFiles'] == 2
    migrated = takeover.migrate(tmp_path, jobs=1)
    assert migrated['arrayIssues'] == 0
    assert '  entries:\n  - node: {fileID: 200}' in template.read_text()
    assert 'propertyPath: entries.Array.data[0].code\n      value: "overridden"' in outer.read_text()
    assert takeover.migrate(tmp_path, jobs=1)['changedFiles'] == 0


if __name__ == '__main__':
    unittest.main()
