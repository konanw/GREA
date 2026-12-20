"""Data-only script declarations: from metadata, and from the type trees a bundle carries."""
import struct
from pathlib import Path

import pytest

from grea.recovery.code.wasm.il2cpp_serialization import node, sequence
from grea.recovery.unity.unity_field_scripts import FieldScripts, exported_meta, field_line, generic_name
from grea.recovery.unity.unity_tree_scripts import HEADER, TreeScripts


class Metadata:
    """Types as {name: (assembly, parent, methods)}; a method is (name, slot, flags, return, [parameters])."""

    def __init__(self, types):
        self.names = list(types)
        self.assembly = {index: types[name][0] for index, name in enumerate(self.names)}
        methods, parameters, rows = [], [], []
        for index, name in enumerate(self.names):
            own = types[name][2] if len(types[name]) > 2 else []
            rows.append(dict(index=index, parentTypeIndex=self.names.index(types[name][1]) if types[name][1] else -1, fieldStart=0, fieldCount=0,
                             methodStart=len(methods), methodCount=len(own), genericContainerIndex=0 if '`' in name else -1,
                             declaringIl2CppTypeIndex=-1))
            for method, slot, flags, result, arguments in own:
                methods.append(dict(name=method, slot=slot, flags=flags, genericContainerIndex=-1, parameterStart=len(parameters),
                                    parameterCount=len(arguments), returnTypeIndex=result))
                parameters += arguments
        self.md = dict(types=rows, methods=methods, fields=[])
        self.kinds = []
        table = b''.join(struct.pack('<IIi', 0, 0, self.kind(value)) for value in parameters)
        for method in methods:
            method['returnTypeIndex'] = self.kind(method['returnTypeIndex'])
        raw = bytearray(8 + 31*8)
        struct.pack_into('<II', raw, 8 + 10*8, len(raw), len(table))
        self.raw_metadata, self.resolver, self.by_value = bytes(raw) + table, self, {}

    def kind(self, value):
        self.kinds.append(value)
        return len(self.names) + len(self.kinds) - 1

    def registered_type(self, index):
        if index < len(self.names):
            base = self.names[index]
            return dict(name=base, typeKind=18, byRef=False, typeDefinitionIndex=index)
        value = self.kinds[index - len(self.names)]
        simple = {'void': 1, 'float': 12, 'bool': 2}
        by_ref, value = value.startswith('ref '), value.removeprefix('ref ')
        if value in simple:
            return dict(name=value, typeKind=simple[value], byRef=by_ref)
        return dict(name=value, typeKind=18, byRef=by_ref, typeDefinitionIndex=self.names.index(value))

    def name(self, index):
        return self.names[index]

    def lineage(self, index):
        result = [index]
        while (parent := self.md['types'][result[-1]]['parentTypeIndex']) >= 0:
            result.append(parent)
        return result

    def members(self, index, stack, proof):
        return []


ABSTRACT, SPECIAL, PUBLIC, FAMILY = 0x400, 0x800, 6, 4


def declared(types, name):
    metadata = Metadata(types)
    metadata.names_of = {i: n for i, n in enumerate(metadata.names)}
    metadata.resolver = type('R', (), dict(
        name=lambda _, i: metadata.names[i], registered_type=lambda _, i: metadata.registered_type(i), raw_metadata=metadata.raw_metadata,
        names={i: (n.rpartition('.')[0], n.rpartition('.')[2]) for i, n in enumerate(metadata.names)}))()
    scripts = FieldScripts(metadata, {'UnityEngine.UI': {}})
    scripts.declaration(metadata.names.index(name), scripts.records)
    return scripts.records[metadata.names.index(name)]


def test_abstract_engine_members_are_supplied_so_that_the_script_compiles():
    record = declared({
        'System.Object': ('mscorlib', None),
        'UnityEngine.MonoBehaviour': ('UnityEngine.CoreModule', 'System.Object'),
        'UnityEngine.UI.Rect': ('UnityEngine.UI', 'System.Object'),
        'UnityEngine.UI.Base': ('UnityEngine.UI', 'UnityEngine.MonoBehaviour', [
            ('SetLayout', 4, PUBLIC | ABSTRACT, 'void', []), ('Draw', 5, FAMILY | ABSTRACT, 'bool', ['float', 'ref UnityEngine.UI.Rect']),
            ('get_size', 6, PUBLIC | ABSTRACT | SPECIAL, 'float', []), ('Supplied', 7, PUBLIC | ABSTRACT, 'void', [])]),
        'UnityEngine.UI.Group': ('UnityEngine.UI', 'UnityEngine.UI.Base', [('Supplied', 7, PUBLIC, 'void', [])]),
        'Game.Flow': ('Assembly-CSharp', 'UnityEngine.UI.Group')}, 'Game.Flow')
    assert record['base'] == 'global::UnityEngine.UI.Group' and record['members'] == [
        'public override void SetLayout() { }',
        'protected override bool Draw(float arg0, ref global::UnityEngine.UI.Rect arg1) { return default(bool); }',
        'public override float size { get { return default(float); } }']


@pytest.mark.parametrize('method,parameters,hidden', [('OnPopulateMesh', ['float'], True), ('Rebuild', ['float'], True),
                                                      ('UpdateGeometry', [], True), ('Start', [], False)])
def test_a_graphic_that_draws_its_own_mesh_does_not_turn_into_a_white_box(method, parameters, hidden):
    record = declared({
        'System.Object': ('mscorlib', None),
        'UnityEngine.UI.Graphic': ('UnityEngine.UI', 'System.Object'),
        'Game.Blank': ('Assembly-CSharp', 'UnityEngine.UI.Graphic', [(method, 9, FAMILY, 'void', parameters)])}, 'Game.Blank')
    assert any('arg0.Clear()' in line for line in record['members']) is hidden


def test_generic_and_backing_names():
    assert generic_name('Singleton`1') == ('Singleton', 1) and generic_name('Plain') == ('Plain', 0)
    with pytest.raises(ValueError, match='Nested generic'):
        generic_name('Outer`1.Inner')
    assert field_line('int', 'value') == 'public int value;'
    assert field_line('int', '<Level>k__BackingField') == '[field: global::UnityEngine.SerializeField] public int Level { get; set; }'


def test_first_pass_scripts_are_found_where_the_exporter_puts_them(tmp_path):
    meta = tmp_path / 'Assets/Plugins/Assembly-CSharp-firstpass/Game/View.cs.meta'
    meta.parent.mkdir(parents=True)
    meta.write_text('guid: 0')
    assert exported_meta(tmp_path, 'Assembly-CSharp-firstpass', 'Game', 'View') == meta


def shape(*fields):
    return node('Base', 'MonoBehaviour', [node(name, 'int') for name in HEADER] + list(fields))


PICTURE = [node('m_Material', 'PPtr<Material>', [node('m_FileID', 'int'), node('m_PathID', 'SInt64')]),
           node('m_Color', 'ColorRGBA', [node(name, 'float') for name in 'rgba']), node('m_Sprite', 'PPtr<Sprite>', [node('m_FileID', 'int')])]


def test_a_script_extends_the_package_class_whose_fields_it_starts_with():
    scripts = TreeScripts()
    scripts.learn('UnityEngine.UI.Image', shape(*PICTURE))
    scripts.add(('Assembly-CSharp', 'Game', 'Badge'), shape(*PICTURE, node('speed', 'float')), True)
    text = scripts.render(('Assembly-CSharp', 'Game', 'Badge'))
    assert 'public class Badge : global::UnityEngine.UI.Image {' in text and 'public float speed;' in text and 'm_Sprite' not in text
    scripts.learn('UnityEngine.UI.Twin', shape(*PICTURE))  # two classes with the same fields prove neither
    scripts.add(('Assembly-CSharp', '', 'Other'), shape(*PICTURE), True)
    assert 'public class Other : global::UnityEngine.MonoBehaviour {' in scripts.render(('Assembly-CSharp', '', 'Other'))


def test_fields_of_every_kind_get_a_csharp_type():
    pointer = [node('m_FileID', 'int'), node('m_PathID', 'SInt64')]
    entry = node('data', 'Entry', [node('id', 'int'), node('title', 'string')])
    event = node('clicked', 'ClickEvent', [node('m_PersistentCalls', 'PersistentCallGroup', [node('m_Calls', 'int')])])
    scripts = TreeScripts()
    scripts.add(('Game', '', 'Table'), shape(
        sequence('entries', 'vector', entry), node('first', 'Entry', entry['children']), node('icon', 'PPtr<Sprite>', pointer),
        node('owner', 'PPtr<$Player>', pointer), node('tint', 'ColorRGBA', [node('rgba', 'unsigned int')]), event,
        node('curve', 'AnimationCurve', [node('m_Curve', 'int')])), False)
    text = scripts.render(('Game', '', 'Table'))
    for line in ('public class Table : global::UnityEngine.ScriptableObject {', 'public Entry_Data[] entries;', 'public Entry_Data first;',
                 'public global::UnityEngine.Sprite icon;', 'public global::UnityEngine.Object owner;', 'public global::UnityEngine.Color32 tint;',
                 'public global::UnityEngine.Events.UnityEvent clicked;', 'public global::UnityEngine.AnimationCurve curve;',
                 'public class Entry_Data {', 'public string title;'):
        assert line in text
    with pytest.raises(ValueError, match='No C# form'):
        scripts.add(('Game', '', 'Odd'), shape(node('references', 'ManagedReferencesRegistry', [node('version', 'int')])), False)
    with pytest.raises(ValueError, match='different layouts'):
        scripts.add(('Game', '', 'Table'), shape(node('other', 'int')), False)


def test_scripts_in_a_container_of_their_own_are_found(monkeypatch):
    """Addressables can keep all MonoScripts in one bundle, which the components of the others point to."""
    from grea.recovery.unity import unity_field_scripts as scripts

    script = dict(m_AssemblyName='Game.dll', m_Namespace='Shop', m_ClassName='Page')
    def user(name, file_id='1', owner='7'):
        return dict(files=[dict(id='0', name=name, externals=[dict(fileId='1', path='archive:/CAB-scripts/CAB-scripts')])],
                    embeddedSchemas=dict(a=dict(children=[])), objects=[
                        dict(file='0', pathId='5', type='MonoBehaviour', status='parsed', embeddedSchemaId='a',
                             data=dict(m_GameObject=dict(pathId=owner), m_Script=dict(fileId=file_id, pathId='9')))])
    holder = dict(files=[dict(id='0', name='CAB-scripts')], objects=[dict(file='0', pathId='9', type='MonoScript', status='parsed', data=script)])
    receipt = lambda digest: dict(source=dict(sha256=digest))

    def found(*documents, spec=None):
        monkeypatch.setattr(scripts, 'load_typed', lambda path: documents[int(path.parent.name)])
        return list(scripts.script_components([(Path(str(n)), receipt(str(n))) for n in range(len(documents))], spec))

    assert found(user('CAB-a'), holder) == [(script, dict(children=[]), True, False)]
    assert found(holder, user('CAB-a', owner='0'), spec=dict(resourceSha256=['1'])) == [(script, dict(children=[]), False, True)]
    assert len(found(user('CAB-a'), user('CAB-b'), holder)) == 1
    # Two containers with files of this name, or a script of the same file that is not there, prove nothing.
    assert found(user('CAB-a'), holder, holder) == [] and found(user('CAB-a', file_id='0'), holder) == []


def test_a_class_the_metadata_does_not_hold_is_declared_from_its_bundle(tmp_path, monkeypatch):
    """Code that a game updates by itself is in no metadata, while its assembly may be shared with classes that are."""
    from grea.recovery.unity import unity_field_scripts as scripts

    class Known:
        records = {}

        def __init__(self, *_):
            pass

        def add(self, key):
            if key[2] == 'Later':
                raise ValueError('Source managed assembly/type identity is not unique')

        def write(self, project, provider):
            scripts.write_json(project / 'Assets/Scripts/Game/Game.asmdef', dict(name='Game', references=['Tools']))
            return []

    provider = tmp_path / 'SourceRecovery/Code/Provider/Assets/Scripts/Game'
    provider.mkdir(parents=True)
    (tmp_path / 'Assets/Scripts/Game').mkdir(parents=True)
    rows = []
    for name in ('First', 'Later'):
        (provider / (name + '.cs.meta')).write_text('guid: ' + '1' * 32)
        rows.append((dict(m_AssemblyName='Game.dll', m_Namespace='', m_ClassName=name), shape(node('speed', 'float')), True, True))
    monkeypatch.setattr(scripts, 'script_components', lambda *_: rows)
    monkeypatch.setattr(scripts, 'SerializedFields', lambda spec: None)
    monkeypatch.setattr(scripts, 'FieldScripts', Known)
    (tmp_path / 'Packages').mkdir()
    (tmp_path / 'Packages/manifest.json').write_text('{"dependencies": {}}')
    result = scripts.bind(tmp_path, [], {})
    assert (result['generatedScripts'], result['gaps']) == (['Assets/Scripts/Game/Later.cs'], [])
    assert 'public float speed;' in (tmp_path / 'Assets/Scripts/Game/Later.cs').read_text()
    definition = scripts.load(scripts.read(tmp_path / 'Assets/Scripts/Game/Game.asmdef'))
    assert definition == dict(name='Game', references=['Tools', 'Unity.TextMeshPro', 'UnityEngine.UI'])


def test_an_engine_type_that_was_renamed_is_declared_by_its_new_name():
    for assembly, used in (('UnityEngine.PhysicsModule', 'PhysicsMaterial'), ('Game', 'PhysicMaterial')):
        record = declared({
            'System.Object': ('mscorlib', None), 'UnityEngine.PhysicMaterial': (assembly, 'System.Object'),
            'Game.Ball': ('Game', 'UnityEngine.PhysicMaterial')}, 'Game.Ball')
        assert record['base'] == 'global::UnityEngine.' + used
