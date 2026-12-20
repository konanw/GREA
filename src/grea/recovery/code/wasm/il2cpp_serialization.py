"""Derive player-serialized fields from v29 metadata and the wasm32 type registration."""
from collections import defaultdict
from pathlib import Path

from grea.recovery.code.il2cpp_attributes import AttributeTypes
from grea.recovery.code.wasm.il2cpp_images import images
from grea.recovery.code.wasm.metadata_registration import as_v29
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver


ALIGN = 0x4000
PRIMITIVES = {2: 'bool', 3: 'UInt16', 4: 'SInt8', 5: 'UInt8', 6: 'SInt16', 7: 'UInt16',
              8: 'int', 9: 'unsigned int', 10: 'SInt64', 11: 'UInt64', 12: 'float', 13: 'double'}
ENGINE = {'UnityEngine', 'UnityEngine.CoreModule'}
CORE = {'mscorlib', 'System.Private.CoreLib'}
# Native serialized members can differ from managed backing fields (notably LayerMask).
NATIVE_VALUES = {'Vector2': ('Vector2f', 'float', 'xy'), 'Vector3': ('Vector3f', 'float', 'xyz'),
                 'Vector4': ('Vector4f', 'float', 'xyzw'), 'Quaternion': ('Quaternionf', 'float', 'xyzw'),
                 'Color': ('ColorRGBA', 'float', 'rgba'), 'LayerMask': ('BitField', 'unsigned int', ('m_Bits',)),
                 'RectOffset': ('RectOffset', 'int', ('m_Left', 'm_Right', 'm_Top', 'm_Bottom')),
                 'Vector2Int': ('int2_storage', 'int', 'xy'), 'Vector3Int': ('int3_storage', 'int', 'xyz'),
                 'Color32': ('ColorRGBA', 'unsigned int', ('rgba',)), 'Rect': ('Rectf', 'float', ('x', 'y', 'width', 'height')),
                 'Matrix4x4': ('Matrix4x4f', 'float', tuple(f'e{row}{column}' for row in range(4) for column in range(4)))}
# The exporter tells the layouts of one type name apart by its version.
VERSIONS = {'Color32': 2, 'Rect': 2, 'LayerMask': 2}


def node(name, typ, children=(), aligned=False):
    return dict(name=name, type=typ, children=list(children), metaFlag=ALIGN if aligned else 0)


def substitute(desc, arguments):
    """A type with the parameters of its generic owner replaced; ``arguments`` None keeps the open form."""
    if arguments is None:
        return desc
    if desc['typeKind'] == 19:
        if not 0 <= desc['number'] < len(arguments):
            raise ValueError('Generic argument is unavailable for '+desc['name'])
        return arguments[desc['number']]
    if 'arguments' in desc:
        return dict(desc, arguments=[substitute(a, arguments) for a in desc['arguments']])
    return dict(desc, element=substitute(desc['element'], arguments)) if 'element' in desc else desc


def sequence(name, typ, element):
    return node(name, typ, [node('Array', 'Array', [node('size', 'int'), element], aligned=True)])


class SerializedFields:
    def __init__(self, spec):
        raw = as_v29(pinned(Path(spec['metadata']['path']), spec['metadata']['sha256']))
        self.md = _metadata_v29(raw)
        image = DataImage()
        for segment in spec['segments']:
            image.add(pinned(Path(segment['path']), segment['sha256']))
        enable_initial_memory(image, Path('.'), spec)
        if not image.initial_zero_size:
            # The optimizer cuts long runs of zeros out of the data segments. A wrong word cannot pass unnoticed here:
            # every object must be read to its last byte by two readers and written back identically.
            image.initial_zero_size = max((start+len(data) for start, data in image.ranges), default=0)
        self.resolver = Resolver(image, self.md, spec['metadataRegistrationAddress'], raw, cache_types=True)
        self.type_count = image.word(self.resolver.registration+24)
        self.type_table = image.word(self.resolver.registration+28)
        if not 0 < self.type_count <= 1_000_000 or not self.type_table:
            raise ValueError('Invalid source registration type table')
        self.by_value = {t['byvalTypeIndex']: t['index'] for t in self.md['types']}
        self.owners = defaultdict(list)
        self.assembly = {}
        for assembly, indices, _, _ in images(raw, len(self.md['types'])):
            for index in indices:
                self.assembly[index] = assembly
                self.owners[assembly, *self.resolver.names[index]].append(index)
        self.attribute_types = AttributeTypes(raw, self.md['methods'], self.assembly, self.resolver.names)
        self.parents = {}
        self.native = {}

    def annotations(self, owner, field):
        return self.attribute_types.annotations(owner, field)

    def lineage(self, index):
        if index in self.parents:
            return self.parents[index]
        result = []
        current = index
        while current is not None:
            if current in result or len(result) >= 64:
                raise ValueError('Invalid managed base hierarchy')
            result.append(current)
            parent = self.md['types'][current]['parentTypeIndex']
            if parent < 0:
                break
            current = self.by_value.get(parent)
            if current is None:
                desc = self.resolver.registered_type(parent)
                current = desc.get('definition', desc).get('typeDefinitionIndex')
                if current is None and desc['typeKind'] != 28:
                    raise ValueError('Managed base type is unavailable')
        self.parents[index] = result
        return result

    def closed_lineage(self, index, arguments=None):
        """[(type, its generic arguments)] from a class to its root, each base with the arguments its subclass gives it."""
        result = []
        for owner in self.lineage(index):
            result.append((owner, arguments))
            parent = self.md['types'][owner]['parentTypeIndex']
            if parent < 0:
                break
            desc = substitute(self.resolver.registered_type(parent), arguments)
            arguments = desc.get('arguments') if desc['typeKind'] == 21 else None
        return result

    def is_type(self, index, assemblies, name):
        return self.assembly[index] in assemblies and self.resolver.name(index) == name

    def shape(self, script, native=None):
        """Fields of one script. ``native``: the engine's own layouts of AnimationCurve and Gradient for its version."""
        self.native = native or {}
        key = (script['m_AssemblyName'].removesuffix('.dll'), script['m_Namespace'], script['m_ClassName'].replace('+', '.'))
        owners = self.owners.get(key, [])
        if len(owners) != 1:
            raise ValueError('Original managed type is missing or ambiguous')
        owner = owners[0]
        if not any(self.is_type(i, ENGINE, name) for i in self.lineage(owner)
                   for name in ('UnityEngine.MonoBehaviour', 'UnityEngine.ScriptableObject')):
            raise ValueError('Original type is not a managed Unity asset or component')
        proof = []
        fields = self.members(owner, (), proof)
        return fields, dict(typeDefinitionIndex=owner, fields=proof)

    def members(self, index, stack, proof, arguments=None):
        if index in stack or len(stack) >= 16:
            raise ValueError('Recursive or deep inline serialization needs a separate layout')
        fields = []
        names = set()
        for owner, given in reversed(self.closed_lineage(index, arguments)):
            t = self.md['types'][owner]
            if (self.assembly[owner] in CORE or self.assembly[owner] in ENGINE and t['namespace'] == 'UnityEngine'
                    and t['name'] in ('Object', 'MonoBehaviour', 'Behaviour', 'Component', 'ScriptableObject')):
                continue
            for field in self.md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]:
                type_index = field['typeIndex']
                if not 0 <= type_index < self.type_count:
                    raise ValueError('Field type lies outside the original registration')
                address = self.resolver.image.word(self.type_table + 4*type_index)
                if not address:
                    raise ValueError('Missing original field type')
                flags = self.resolver.image.word(address+4) & 0xffff
                if flags & (0x10 | 0x20 | 0x40 | 0x80):
                    continue  # static, initonly, literal or NotSerialized
                attrs = self.annotations(owner, field)
                if any((a, 'UnityEngine.SerializeReference') in attrs for a in ENGINE):
                    raise ValueError('SerializeReference registry required for '+field['name'])
                if (flags & 7) != 6 and not any((a, 'UnityEngine.SerializeField') in attrs for a in ENGINE):
                    continue
                if any((a, 'System.Runtime.CompilerServices.FixedBufferAttribute') in attrs for a in CORE):
                    raise ValueError('Fixed buffer count and layout required for '+field['name'])
                if len(proof) >= 8192:
                    raise ValueError('Serialized field budget exceeded')
                desc = substitute(self.resolver.registered_type(type_index), given)
                layout = self.field_node(desc, field['name'], (*stack, index), proof)
                if layout is None:
                    continue
                if field['name'] in names:
                    raise ValueError('Ambiguous inherited field '+field['name'])
                names.add(field['name'])
                proof.append(dict(fieldIndex=field['index'], declaringTypeIndex=owner, name=field['name'],
                                  managedType=desc['name'], inclusion='public' if (flags & 7)==6 else 'SerializeField'))
                fields.append(layout)
        return fields

    def generic_node(self, index, desc, name, stack, proof):
        """A field of a serializable generic class, such as UnityEvent<int>; Unity writes it like any other class."""
        t = self.md['types'][index]
        if self.assembly[index] in CORE or any(self.is_type(i, CORE, 'System.Delegate') for i in self.lineage(index)):
            return None
        event = self.assembly[index] in ENGINE and t['namespace'] == 'UnityEngine.Events'
        if any(self.is_type(i, ENGINE, 'UnityEngine.Object') for i in self.lineage(index)):
            return node(name, 'PPtr<$'+t['name']+'>', [node('m_FileID','int'), node('m_PathID','SInt64')])
        if not event and (not t['flags'] & 0x2000 or t['flags'] & 0xa0):
            return None
        return node(name, t['name'], self.members(index, stack, proof, desc['arguments']))

    def field_node(self, desc, name, stack, proof, *, element=False):
        kind = desc['typeKind']
        if desc['byRef']:
            raise ValueError('Unsupported by-reference field '+name)
        if kind in PRIMITIVES:
            return node(name, PRIMITIVES[kind], aligned=kind in (2, 3, 4, 5, 6, 7) and not element)
        if kind == 14:
            return sequence(name, 'string', node('data','char'))
        if kind == 19:
            return node(name, desc['name'])  # an open generic declaration; only its fields are listed, nothing is read with it
        if kind in (21, 29):
            if kind == 21:
                definition = desc['definition']['typeDefinitionIndex']
                if not self.is_type(definition, CORE, 'System.Collections.Generic.List`1'):
                    return self.generic_node(definition, desc, name, stack, proof)
                if len(desc['arguments']) != 1:
                    raise ValueError('Invalid List element registration')
                child = desc['arguments'][0]
            else:
                child = desc['element']
            if element:
                raise ValueError('Nested containers require separate serialization evidence')
            item = self.field_node(child, 'data', stack, proof, element=True)
            return sequence(name, 'vector', item) if item else None
        if kind in (15, 24, 25, 28):
            return None
        if kind not in (17, 18):
            raise ValueError('Unsupported registered field type '+desc['name'])
        index = desc['typeDefinitionIndex']
        t = self.md['types'][index]
        ancestry = self.lineage(index)
        if any(self.is_type(i, ENGINE, 'UnityEngine.Object') for i in ancestry):
            return node(name, 'PPtr<$'+t['name']+'>', [node('m_FileID','int'), node('m_PathID','SInt64')])
        if any(self.is_type(i, CORE, 'System.Enum') for i in ancestry):
            if not t['fieldCount']:
                raise ValueError('Missing enum storage '+desc['name'])
            underlying = self.md['fields'][t['fieldStart']]
            if underlying['name'] != 'value__':
                raise ValueError('Invalid enum storage '+desc['name'])
            value = self.resolver.registered_type(underlying['typeIndex'])
            if value['typeKind'] not in (4,5,6,7,8,9):
                raise ValueError('Unsupported enum storage '+desc['name'])
            return self.field_node(value, name, stack, proof, element=element)
        if self.assembly[index] in ENGINE:
            if t['namespace'] == 'UnityEngine' and t['name'] in NATIVE_VALUES:
                typ, scalar, members = NATIVE_VALUES[t['name']]
                return dict(node(name, typ, [node(member, scalar) for member in members]), version=VERSIONS.get(t['name'], 1))
            if t['namespace'] == 'UnityEngine' and t['name'] == 'Bounds':
                return node(name, 'AABB', [node(member, 'Vector3f', [node(axis, 'float') for axis in 'xyz'])
                                           for member in ('m_Center', 'm_Extent')])
            if t['namespace'] == 'UnityEngine' and t['name'] in self.native:
                return dict(self.native[t['name']], name=name)
            if t['namespace'] != 'UnityEngine.Events':
                raise ValueError('Native Unity serializer required for '+desc['name'])
        if any(self.is_type(i, CORE, 'System.Delegate') for i in ancestry):
            return None
        if self.assembly[index] in CORE or not t['flags'] & 0x2000 or t['flags'] & 0x20:
            return None
        return node(name, t['name'], self.members(index, stack, proof))
