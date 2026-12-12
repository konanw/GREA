"""Compare IL2CPP member identities with the assemblies pinned for compilation."""
from functools import lru_cache
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from grea.kernel.io import write_json
from grea.recovery.code.wasm.corpus_closure import _pinned_files
from grea.recovery.code.wasm.unity_method_overlay import pinned

TOOL = Path(__file__).resolve().parents[2] / 'targets/unity_source/ProviderReferenceIndex.cs'

_PRIMITIVES = {
    1: 'Void', 2: 'Boolean', 3: 'Char', 4: 'SByte', 5: 'Byte', 6: 'Int16', 7: 'UInt16',
    8: 'Int32', 9: 'UInt32', 10: 'Int64', 11: 'UInt64', 12: 'Single', 13: 'Double',
    14: 'String', 24: 'IntPtr', 25: 'UIntPtr', 28: 'Object',
}
_ACCESS = ('', 'Private', 'ProtectedAndInternal', 'Internal', 'Protected', 'ProtectedOrInternal', 'Public')
_ACCESSORS = {'get_': 'property-get', 'set_': 'property-set', 'add_': 'event-add', 'remove_': 'event-remove'}


def metadata_name(parts):
    namespace, name = parts
    return (namespace + '.' if namespace else '') + name.replace('.', '+')


def inventory(base, references, policy, run_tool, declarations=None):
    """Read binary surfaces and the exact declarations available to complete missing types."""
    paths = _pinned_files(base, references, 'Compilation references', required=True)
    declaration_inputs = {}
    if declarations is not None:
        if not isinstance(declarations, dict) or set(declarations) != {'assemblies', 'references'}:
            raise ValueError('Expected pinned compilation declaration assemblies and references')
        for group in ('assemblies', 'references'):
            rows = declarations[group]
            files = _pinned_files(base, rows, 'Compilation declaration ' + group, required=group == 'assemblies')
            declaration_inputs[group] = [dict(path=str(path), sha256=row['sha256']) for path, row in zip(files, rows)]
    types = {index: (metadata_name(policy.names[index]), assembly, external)
             for index, (assembly, external) in policy.provider_owners.items()}
    if not types:
        return {}
    if run_tool is None:
        raise ValueError('Compilation reference validation requires the managed reference indexer')
    with TemporaryDirectory(prefix='grea-provider-index-') as directory:
        request = Path(directory) / 'request.json'
        output = request.with_name('index.json')
        write_json(request, dict(references=[dict(path=str(path), sha256=row['sha256'])
                                            for path, row in zip(paths, references)], output=str(output),
                                 declarations=declaration_inputs,
                                 types=[[index, name, assembly] for index, (name, assembly, _) in types.items()]))
        run_tool(TOOL.read_text(encoding='utf-8'), request)
        surfaces = json.loads(output.read_bytes())
    return {index: dict(name=name, assembly=assembly, external=external, surface=surfaces.get(str(index)))
            for index, (name, assembly, external) in types.items()}


@lru_cache(maxsize=1)
def read_index(path, digest):
    return {int(index): row for index, row in json.loads(pinned(Path(path), digest)).items()}


class ProviderReferences:
    def __init__(self, index, raw, metadata, resolver, source_unavailable=None, adapted=()):
        self.index = index
        self.raw = raw
        self.metadata = metadata
        self.resolver = resolver
        self.source_unavailable = source_unavailable
        self.adapted = adapted
        self.parameter_start, self.parameter_bytes = struct.unpack_from('<II', raw, 8 + 10 * 8)
        self.container_start, self.container_bytes = struct.unpack_from('<II', raw, 8 + 14 * 8)
        self.kind = lru_cache(maxsize=4096)(self.kind)
        self.method_reason = lru_cache(maxsize=8192)(self.method_reason)
        self.delegate = lru_cache(maxsize=4096)(self.delegate)
        self.delegate_uses_pointer = lru_cache(maxsize=4096)(self.delegate_uses_pointer)
        self.field_reason = lru_cache(maxsize=4096)(self.field_reason)

    def kind(self, index):
        source = self.metadata['types'][index]
        if source['flags'] & 0x20:
            return 'Interface'
        parent = source['parentTypeIndex']
        parent_name = self.resolver.registered_type(parent)['name'] if parent >= 0 else None
        if parent_name == 'System.MulticastDelegate':
            return 'Delegate'
        byval = self.resolver.registered_type(source['byvalTypeIndex'])['typeKind']
        if byval == 17 or byval in range(1, 14) or byval in (24, 25):
            return 'Enum' if parent_name == 'System.Enum' else 'Struct'
        return 'Class'

    def signature_type(self, value, ref_kind='ref'):
        kind = value['typeKind']
        if kind in _PRIMITIVES:
            result = 'System.' + _PRIMITIVES[kind]
        elif kind in (17, 18):
            ns, name = self.resolver.names[value['typeDefinitionIndex']]
            result = metadata_name((ns, name))
        elif kind in (19, 30):
            result = ('!!' if kind == 30 else '!') + str(value['number'])
        elif kind == 21:
            result = self.signature_type(value['definition']) + '<' + ','.join(
                self.signature_type(arg) for arg in value['arguments']) + '>'
        elif kind in (15, 20, 29):
            suffix = '*' if kind == 15 else '[' + ',' * (value.get('rank', 1) - 1) + ']'
            result = self.signature_type(value['element']) + suffix
        else:
            raise ValueError('unsupported IL2CPP signature type')
        return ref_kind + ' ' + result if value['byRef'] else result

    def parameter(self, index):
        if index < 0 or (index + 1) * 12 > self.parameter_bytes:
            raise ValueError('parameter outside source metadata')
        registered, = struct.unpack_from('<i', self.raw, self.parameter_start + index * 12 + 8)
        value = self.resolver.registered_type(registered)
        attributes = self.resolver.image.word(value['address'] + 4) & 3 if value['byRef'] else 0
        return self.signature_type(value, {1: 'in', 2: 'out'}.get(attributes, 'ref'))

    def signature(self, method):
        generic = method['genericContainerIndex']
        arity = 0
        if generic >= 0:
            if (generic + 1) * 16 > self.container_bytes:
                raise ValueError('generic container outside source metadata')
            arity, = struct.unpack_from('<i', self.raw, self.container_start + generic * 16 + 4)
        name = method['name']
        shape = {'.ctor': 'constructor', '.cctor': 'static-constructor'}.get(name, 'method')
        if method['flags'] & 0x800:
            shape = next((kind for prefix, kind in _ACCESSORS.items() if name.startswith(prefix)), shape)
        return dict(shape=shape, access=_ACCESS[method['flags'] & 7], isStatic=bool(method['flags'] & 16),
                    arity=arity, result=self.signature_type(self.resolver.registered_type(method['returnTypeIndex'])),
                    parameters=[self.parameter(method['parameterStart'] + n) for n in range(method['parameterCount'])])

    def label(self, index):
        row = self.index[index]
        assembly = (row['surface'] or {}).get('assembly') or row['assembly']
        return f"{assembly or 'fixed references'}:{row['name']} (TypeDef {index})"

    def type_reason(self, index):
        if index not in self.index:
            return None
        surface = self.index[index]['surface']
        if surface is None:
            return 'provider_surface_missing_type: ' + self.label(index)
        kind = self.kind(index)
        if surface['kind'] != kind:
            return f"provider_surface_type_kind: {self.label(index)} expected {kind}, found {surface['kind']}"
        return None

    def method_reason(self, index, caller=None, receiver=None, via_base=False):
        method = self.metadata['methods'][index]
        owner = method['declaringType']
        if owner not in self.index or index in self.adapted:
            return None
        member = f"{self.label(owner)} member {method['name']} (MethodDef {index})"
        reason = self.type_reason(owner)
        if reason:
            return reason + f"; member {method['name']} (MethodDef {index})"
        surface = self.index[owner]['surface']
        matches = surface['methods'].get(method['name'])
        if not matches:
            return 'provider_surface_missing_member: ' + member
        try:
            wanted = self.signature(method)
        except (ValueError, KeyError, IndexError) as error:
            return f'provider_surface_unproved_signature: {member}: {error}'
        if not any(self.compatible(owner, wanted, match, caller, receiver, via_base) for match in matches):
            return (f"provider_surface_member_signature: {member} expected "
                    f"{wanted['result']} ({', '.join(wanted['parameters'])}) "
                    f"[{wanted['access']}, {wanted['shape']}]")
        return None

    def derives_from(self, descendant, ancestor):
        if descendant is None:
            return False
        seen = set()
        while descendant is not None and 0 <= descendant < len(self.metadata['types']) and descendant not in seen:
            if descendant == ancestor:
                return True
            seen.add(descendant)
            if descendant in self.index:
                surface = self.index[descendant]['surface']
                base = self.index.get(ancestor, {}).get('surface')
                return bool(surface and base and [base['assembly'], self.index[ancestor]['name']]
                            in surface.get('baseClasses', ()))
            parent = self.metadata['types'][descendant]['parentTypeIndex']
            if parent < 0:
                return False
            registered = self.resolver.registered_type(parent)
            descendant = registered.get('typeDefinitionIndex', registered.get('definition', {}).get('typeDefinitionIndex'))
        return False

    def compatible(self, owner, source, target, caller=None, receiver=None, via_base=False):
        have, want = target['access'], source['access']
        if caller is not None and have in ('Protected', 'ProtectedOrInternal'):
            visible = (self.index[owner]['surface']['kind'] == 'Class'
                       and self.derives_from(caller, owner)
                       and (via_base or source['isStatic'] or self.derives_from(receiver, caller)))
        else:
            visible = have == 'Public' or have == want or (
                self.index[owner]['external'] and have == 'Protected' and want == 'ProtectedOrInternal')
        return visible and all(source[key] == target[key] for key in source if key != 'access')

    def call_reason(self, index, caller, receiver, via_base):
        return ((self.source_unavailable(index) if self.source_unavailable else None)
                or self.method_reason(index, caller, receiver, via_base))

    def delegate(self, owner):
        if owner not in self.index:
            return None
        reason = self.type_reason(owner)
        if reason:
            return reason
        decl = self.metadata['types'][owner]
        methods = self.metadata['methods'][decl['methodStart']:decl['methodStart'] + decl['methodCount']]
        if self.kind(owner) != 'Delegate':
            return 'provider_surface_delegate_signature: ' + self.label(owner) + ' is not a source delegate'
        surface = self.index[owner]['surface']['methods']
        for name in ('Invoke', '.ctor'):
            matches = [m for m in methods if m['name'] == name]
            if len(matches) != 1 or len(surface.get(name, ())) != 1:
                return f'provider_surface_delegate_signature: {self.label(owner)} lacks a unique {name}'
            if reason := self.method_reason(matches[0]['index']):
                return 'provider_surface_delegate_signature: ' + reason
        return None

    def delegate_uses_pointer(self, owner):
        if owner not in self.index or self.delegate(owner):
            return False
        invoke, = self.index[owner]['surface']['methods']['Invoke']
        return invoke['requiresUnsafe']

    def construct(self, method_index):
        reason = self(method_index)
        if reason:
            return reason
        owner = self.metadata['methods'][method_index]['declaringType']
        if owner in self.index and self.index[owner]['surface']['isAbstract']:
            return 'provider_surface_abstract_construction: ' + self.label(owner)
        return None

    def __call__(self, index):
        return (self.source_unavailable(index) if self.source_unavailable else None) or self.method_reason(index)

    def field_reason(self, index, name):
        if index not in self.index:
            return None
        reason = self.type_reason(index)
        member = f'{self.label(index)}.{name}'
        if reason:
            return reason + f'; field {name}'
        targets = self.index[index]['surface']['fields'].get(name)
        if not targets:
            return 'provider_surface_missing_member: ' + member
        owner = self.metadata['types'][index]
        fields = self.metadata['fields'][owner['fieldStart']:owner['fieldStart'] + owner['fieldCount']]
        matches = [field for field in fields if field['name'] == name]
        if len(matches) == 1:
            value = self.resolver.registered_type(matches[0]['typeIndex'])
            attributes = self.resolver.image.word(value['address'] + 4)
            wanted = dict(type=self.signature_type(value), isStatic=bool(attributes & 16),
                          access=_ACCESS[attributes & 7], isReadOnly=bool(attributes & 32),
                          isConst=bool(attributes & 64))
            if any(self.compatible(index, wanted, target) for target in targets):
                return None
        return 'provider_surface_member_signature: ' + member

    def field(self, index, name):
        return bool(self.source_unavailable and self.source_unavailable.field(index, name))
