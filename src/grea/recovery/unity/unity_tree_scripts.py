"""Data-only script declarations from the TypeTrees a bundle carries, for a build whose managed metadata does not match.

A TypeTree names the serialized fields but not the base class. When the fields start with all fields of a public uGUI
class, in order, the script extends that class; it is declared so, because only then it still draws. The declarations
hold fields, never behaviour, and enums are plain integers there.
"""
from grea.recovery.unity.unity_code_model import CORE_FIELDS, PRIMITIVES, UNITY_TYPES, identifier

HEADER = ('m_ObjectHideFlags', 'm_GameObject', 'm_Enabled', 'm_Script', 'm_Name')
VALUES = {'Vector2f': 'Vector2', 'Vector3f': 'Vector3', 'Vector4f': 'Vector4', 'Quaternionf': 'Quaternion', 'ColorRGBA': 'Color',
          'int2_storage': 'Vector2Int', 'int3_storage': 'Vector3Int', 'Rectf': 'Rect', 'AABB': 'Bounds', 'Matrix4x4f': 'Matrix4x4',
          'BitField': 'LayerMask', 'RectOffset': 'RectOffset', 'AnimationCurve': 'AnimationCurve', 'Gradient': 'Gradient'}
ENGINE = UNITY_TYPES | {'TextAsset', 'ScriptableObject', 'Camera', 'CanvasGroup', 'Animator', 'ParticleSystem', 'AudioSource',
                        'SpriteRenderer', 'MeshRenderer', 'SkinnedMeshRenderer', 'Cubemap', 'RenderTexture'}
# A class with fewer fields than this says too little about a base class.
SHORTEST_BASE = 3


def own_fields(shape):
    return [child for child in shape['children'] if child['name'] not in HEADER]


def signature(field):
    return field['name'], field['type'], tuple(signature(child) for child in field['children'])


class TreeScripts:
    def __init__(self):
        self.bases, self.records = {}, {}

    def learn(self, full_name, shape):
        """Remember the fields of a public package class found in the same source."""
        if fields := tuple(signature(field) for field in own_fields(shape)):
            self.bases.setdefault(fields, set()).add(full_name)

    def base(self, fields):
        """(class, number of inherited fields) of the one package class whose fields these fields start with, or None."""
        signatures = tuple(signature(field) for field in fields)
        for length in range(len(signatures), SHORTEST_BASE - 1, -1):
            if names := self.bases.get(signatures[:length]):
                return (next(iter(names)), length) if len(names) == 1 else None
        return None

    def field(self, node, nested, depth=0):
        """The C# type of one field; a serializable class of the game becomes a nested class of its user."""
        kind, children = node['type'], node['children']
        if depth > 16:
            raise ValueError('Serialized classes are nested too deeply')
        if kind in PRIMITIVES:
            return PRIMITIVES[kind]
        if kind == 'ColorRGBA' and [child['name'] for child in children] == ['rgba']:
            return 'global::UnityEngine.Color32'
        if kind in VALUES and not (kind == 'Gradient' and children[0]['name'] != 'key0'):
            return 'global::UnityEngine.' + VALUES[kind]
        if kind.startswith('PPtr<'):
            name = kind[5:-1].lstrip('$')
            return 'global::UnityEngine.' + (name if name in ENGINE and '$' not in kind else 'Object')
        if len(children) == 1 and children[0]['type'] == 'Array':
            return self.field(children[0]['children'][1], nested, depth + 1) + '[]'
        if [child['name'] for child in children] == ['m_PersistentCalls']:
            return 'global::UnityEngine.Events.UnityEvent'
        if not children or kind in ('managedReference', 'ManagedReferencesRegistry'):
            raise ValueError('No C# form is known for the serialized type ' + kind)
        name = identifier(kind.rsplit('.', 1)[-1]) + '_Data'
        fields = [(self.field(child, nested, depth + 1), identifier(child['name'])) for child in children]
        if nested.setdefault(name, fields) != fields:
            raise ValueError('Two serialized classes share the name ' + kind)
        return name

    def add(self, key, shape, component):
        """Declare one script class. Later objects of a class only confirm it."""
        fields, nested = own_fields(shape), {}
        identity = tuple(signature(field) for field in fields)
        if key in self.records:
            if self.records[key]['identity'] != identity:
                raise ValueError('Objects of one script class carry different layouts')
            return
        identifier(key[2])
        found = self.base(fields) if component else None
        base, inherited = found or ('UnityEngine.' + ('MonoBehaviour' if component else 'ScriptableObject'), 0)
        own = [(self.field(node, nested), identifier(node['name'])) for node in fields[inherited:] if node['name'] not in CORE_FIELDS]
        self.records[key] = dict(identity=identity, base=base, inherited=inherited, fields=own, nested=nested)

    def render(self, key):
        _, namespace, name = key
        row, pad = self.records[key], '    ' if key[1] else ''
        lines = ['// Serialized fields from the TypeTree of the source. Method bodies are outside this export.']
        if namespace:
            lines.append('namespace ' + '.'.join(identifier(part) for part in namespace.split('.')) + ' {')
        lines.append(f'{pad}public class {identifier(name)} : global::{row["base"]} {{')
        lines += [f'{pad}    public {kind} {field};' for kind, field in row['fields']]
        for nested, fields in row['nested'].items():
            lines += [f'{pad}    [global::System.Serializable]', f'{pad}    public class {nested} {{']
            lines += [f'{pad}        public {kind} {field};' for kind, field in fields] + [f'{pad}    }}']
        lines.append(pad + '}')
        return '\n'.join(lines + (['}'] if namespace else [])) + '\n'
