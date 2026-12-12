"""Materialize source-held array values against the destination's serialized fields."""

import collections
from dataclasses import dataclass
import json
import math
import re

from grea.development.references import _csharp_tokens


@dataclass(frozen=True)
class Field:
    name: str
    type: str
    aliases: tuple

    @property
    def element(self):
        match = re.fullmatch(r'(.+)\[\]|(?:System\.Collections\.Generic\.)?List<(.+)>', self.type)
        return (match[1] or match[2]) if match else None


_TYPE = re.compile(r'(?P<attrs>(?:\[[^\]]*\]\s*)*)(?:(?:public|private|protected|internal|sealed|abstract|partial|readonly|new)\s+)*'
                   r'(?:class|struct)\s+(?P<name>\w+)(?:\s*<[^>{]*>)?(?:\s*:\s*(?P<base>[\w.]+)[^{]*)?\s*\Z')
_FIELD = re.compile(r'(?P<attrs>(?:\[[^\]]*\]\s*)*)(?P<mods>(?:(?:public|private|protected|internal|new|volatile)\s+)*)'
                    r'(?P<type>(?:global::)?[\w.]+(?:\s*<\s*[\w.]+\s*>)?(?:\s*\[\s*\])?)\s+@?(?P<name>\w+)\s*(?:=|;)')


def index_script(source, index):
    """Collect direct fields of classes and structs, including nested record types."""
    stack = []
    namespace = ''
    start = 0
    for kind, token, left, right in _csharp_tokens(source):
        if kind != 'sym' or token not in '{};':
            continue
        header = source[start:left].strip()
        header = re.sub(r'^(?:(?://[^\n]*|/\*[\s\S]*?\*/|\#[^\n]*)\s*)+', '', header)
        scope = stack[-1] if stack else namespace
        if scope in index and token in '{;':
            match = _FIELD.match(header + (';' if token == ';' else ''))
            if match and ('public' in match['mods'].split() or 'SerializeField' in match['attrs']):
                attrs = match['attrs']
                if not re.search(r'\b(?:NonSerialized|SerializeReference)(?:Attribute)?\b', attrs):
                    aliases = tuple(re.findall(r'FormerlySerializedAs(?:Attribute)?\(\s*"(\w+)"\s*\)', attrs))
                    field = Field(match['name'], re.sub(r'\s+', '', match['type']).removeprefix('global::'), aliases)
                    index[scope]['fields'][field.name] = field
        if token == '{':
            match = _TYPE.fullmatch(header)
            ns = re.fullmatch(r'namespace\s+([\w.]+)', header)
            if scope is not None and match:
                name = '.'.join(filter(None, (scope, match['name'])))
                row = index.setdefault(name, dict(fields={}, bases=set(), serializable=False))
                if match['base']:
                    row['bases'].add(match['base'])
                row['serializable'] |= bool(re.search(r'\bSerializable(?:Attribute)?\b', match['attrs']))
                stack.append(name)
            elif scope is not None and ns:
                stack.append('.'.join(filter(None, (scope, ns[1]))))
            else:
                stack.append(None)
        elif token == '}':
            if stack:
                stack.pop()
        else:
            ns = re.fullmatch(r'namespace\s+([\w.]+)', header)
            if ns and not stack:
                namespace = ns[1]
        start = right


def _type_key(index, owner, name):
    scope = owner.split('.')
    for size in range(len(scope), -1, -1):
        key = '.'.join([*scope[:size], name])
        if key in index:
            return key
    matches = [key for key in index if key.rsplit('.', 1)[-1] == name]
    return matches[0] if len(matches) == 1 else None


def fields_for(index, owner):
    fields, seen = {}, set()
    pending = [owner]
    while pending:
        name = pending.pop()
        if name in seen or name not in index:
            continue
        seen.add(name)
        row = index[name]
        for field in row['fields'].values():
            fields.setdefault(field.name, field)
        pending.extend(_type_key(index, name, base) for base in sorted(row['bases']))
    return fields


def target_array(index, owner, name, storage):
    fields = fields_for(index, owner)
    if name in fields and fields[name].element:
        return fields[name]
    matches = [field for field in fields.values() if field.element and
               (field.name == storage or name in field.aliases or storage in field.aliases)]
    return matches[0] if len(matches) == 1 else None


def field_block(lines, name):
    """Return a top-level serialized field and its indented value, including Unity's indentless array."""
    prefix = f'  {name}:'
    for start, line in enumerate(lines):
        if line == prefix or line.startswith(prefix + ' '):
            end = start + 1
            while end < len(lines) and lines[end].startswith(('  - ', '   ')):
                end += 1
            return start, end
    return None


def snapshot(value):
    if value == []:
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        raise ValueError('invalid-array-snapshot') from None


_SCALARS = {
    'string': {'string', 'String'},
    'bool': {'bool', 'Boolean'},
    'float': {'float', 'double', 'Single', 'Double', 'int', 'Int32', 'long', 'Int64'},
    'number': {'float', 'double', 'Single', 'Double', 'int', 'Int32', 'long', 'Int64'},
}
_NATIVE_BASE = {
    'RectTransform': 'Transform', 'Transform': 'Component',
    'TextMeshProUGUI': 'TMP_Text', 'TMP_Text': 'MaskableGraphic', 'Text': 'MaskableGraphic',
    'Image': 'MaskableGraphic', 'RawImage': 'MaskableGraphic', 'MaskableGraphic': 'Graphic',
    'Graphic': 'UIBehaviour', 'Selectable': 'UIBehaviour', 'Button': 'Selectable', 'Toggle': 'Selectable',
    'Slider': 'Selectable', 'LayoutGroup': 'UIBehaviour', 'HorizontalOrVerticalLayoutGroup': 'LayoutGroup',
    'HorizontalLayoutGroup': 'HorizontalOrVerticalLayoutGroup', 'VerticalLayoutGroup': 'HorizontalOrVerticalLayoutGroup',
    'GridLayoutGroup': 'LayoutGroup', 'UIBehaviour': 'MonoBehaviour', 'MonoBehaviour': 'Behaviour',
    'BoxCollider': 'Collider', 'SphereCollider': 'Collider', 'CapsuleCollider': 'Collider', 'MeshCollider': 'Collider',
    'Collider': 'Component', 'BoxCollider2D': 'Collider2D', 'CircleCollider2D': 'Collider2D',
    'PolygonCollider2D': 'Collider2D', 'Collider2D': 'Behaviour',
    'Behaviour': 'Component', 'Component': 'Object',
}


def component_matches(index, actual, expected, native_class=None):
    if expected == 'System.Object':
        return False
    expected_short = expected.rsplit('.', 1)[-1]
    pending = [actual, native_class]
    seen = set()
    while pending:
        name = pending.pop()
        if not name or name in seen:
            continue
        seen.add(name)
        short = name.rsplit('.', 1)[-1]
        if expected == name or expected_short == short and (
                '.' not in expected or '.' not in name and expected.startswith(('UnityEngine.', 'TMPro.'))):
            return True
        base = _NATIVE_BASE.get(short)
        if base:
            pending.append(base)
        key = _type_key(index, actual, name)
        if key:
            pending.extend(_type_key(index, key, parent) or parent for parent in index[key]['bases'])
    return False


def array_values(index, owner, target, field, raw, resolve):
    """Return rows of YAML scalars or maps. Resolve each source id before writing the field."""
    element = target.element.rsplit('.', 1)[-1]
    if field.get('elementKind') in ('component_ref', 'node_ref'):
        kind = field['elementKind']
        if kind == 'node_ref' and (element not in {'GameObject', 'Transform', 'RectTransform', 'Object'}
                                   or target.element == 'System.Object'):
            raise ValueError('incompatible-node-reference-array')
        if kind == 'component_ref' and (element in {'GameObject', 'string', 'String', 'bool', 'Boolean'}
                                        or element in _SCALARS['number'] or target.element == 'System.Object'):
            raise ValueError('incompatible-component-reference-array')
        references = field.get('references')
        if not isinstance(references, list):
            raise ValueError('invalid-reference-array')
        return [resolve(kind, value, target.element) for value in references]

    record = _type_key(index, owner, target.element)
    if record is None or not index[record]['serializable']:
        raise ValueError('missing-serializable-array-element')
    values = snapshot(raw)
    if not isinstance(values, list):
        raise ValueError('invalid-array-snapshot')
    members = fields_for(index, record)
    result = []
    for item in values:
        if not isinstance(item, dict) or item.get('kind') != 'object' or not isinstance(item.get('value'), dict):
            raise ValueError('invalid-record-element')
        row = {}
        for key, entry in item['value'].items():
            # Creator 2.4.15 deserialize-editor.js::_deserializeObject uses
            # __type__ to select the registered class.
            # It is metadata of the source object, rather than a serialized record member.
            if key == '__type__':
                continue
            candidates = [f for f in members.values() if key == f.name or key in f.aliases]
            if len(candidates) != 1 or not isinstance(entry, dict):
                raise ValueError('unmapped-record-member:' + key)
            member = candidates[0]
            if member.name in row:
                raise ValueError('duplicate-record-member:' + key)
            kind, value = entry.get('kind'), entry.get('value')
            leaf_type = member.type.rsplit('.', 1)[-1]
            if kind in ('component_ref', 'node_ref'):
                row[member.name] = resolve(kind, value, member.type)
            elif kind == 'null' and (leaf_type in {'GameObject', 'Object'} and member.type != 'System.Object'
                                     or component_matches(index, _type_key(index, record, member.type) or member.type,
                                                          'Component')):
                row[member.name] = '{fileID: 0}'
            elif leaf_type in _SCALARS.get(kind, ()):
                row[member.name] = _scalar_value(kind, value, leaf_type)
            else:
                raise ValueError('incompatible-record-member:' + key)
        if not row:
            raise ValueError('empty-record-element')
        result.append(row)
    return result


def _scalar_value(kind, value, leaf_type):
    if kind == 'string' and isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if kind == 'bool' and isinstance(value, bool):
        return '1' if value else '0'
    if kind in ('float', 'number') and type(value) in (int, float) and math.isfinite(value):
        limits = {'int': 31, 'Int32': 31, 'long': 63, 'Int64': 63}
        if leaf_type in limits:
            bound = 1 << limits[leaf_type]
            if int(value) != value or not -bound <= value < bound:
                raise ValueError('record-number-out-of-range')
            return str(int(value))
        return str(value)
    raise ValueError('invalid-record-scalar')


def source_objects(nodes):
    """Index source identities by kind without assuming that an identity occurs once."""
    result = collections.defaultdict(set)
    for game_object, (marker, bindings) in nodes.items():
        result['node_ref', marker.field('sourceId')].add(game_object)
        for binding in bindings:
            result['component_ref', binding['id']].add(binding['native'])
    return result


def yaml_array(name, values):
    if not values:
        return [f'  {name}: []']
    lines = [f'  {name}:']
    for value in values:
        if isinstance(value, dict):
            row = [f'{key}: {leaf}' for key, leaf in value.items()]
            lines += ['  - ' + row[0], *('    ' + leaf for leaf in row[1:])]
        else:
            lines.append('  - ' + value)
    return lines
