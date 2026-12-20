"""Bind package MonoScripts and emit data-only managed declarations for verified native objects."""
from collections import defaultdict
from pathlib import Path
import re
import shutil
import struct

from grea.recovery.code.wasm.il2cpp_serialization import CORE, SerializedFields, node
from grea.recovery.io import inside, load, read, write_json
from grea.recovery.providers.assetripper import fingerprint
from grea.recovery.prefab.unity.unity_prefab_script_tuples import rebind
from grea.recovery.unity.unity_code_model import identifier
from grea.recovery.unity.unity_events import external_name, referenced_object, schema_for
from grea.recovery.unity.unity_payloads import load_typed
from grea.recovery.unity.unity_tree_scripts import TreeScripts


CATALOG = Path(__file__).parents[1] / 'targets/unity_source/ugui-scripts.json'
GRAPHICS = ('UnityEngine.UI.Graphic', 'UnityEngine.UI.MaskableGraphic')  # they draw a plain box by default
# Methods in which a graphic of the game draws something else, or nothing at all.
DRAWING = (('OnPopulateMesh', 1), ('UpdateGeometry', 0), ('Rebuild', 1))
# Engine types with another name in the target Unity; the old one no longer compiles.
RENAMED = {'UnityEngine.PhysicMaterial': 'UnityEngine.PhysicsMaterial', 'UnityEngine.PhysicMaterialCombine': 'UnityEngine.PhysicsMaterialCombine'}
SCALAR = {2:'bool', 3:'char', 4:'sbyte', 5:'byte', 6:'short', 7:'ushort', 8:'int', 9:'uint',
          10:'long', 11:'ulong', 12:'float', 13:'double', 14:'string', 28:'object'}


def qualified(name):
    return '.'.join(identifier(part) for part in name.split('.'))


def generic_name(name):
    """A class name without the number of its type parameters, and that number: ``Singleton`1`` is (Singleton, 1)."""
    plain, _, count = name.partition('`')
    if count and not count.isdigit():
        raise ValueError('Nested generic managed declaration')
    return plain, int(count or 0)


def field_line(kind, name):
    """One declaration. Unity serializes ``[field: SerializeField] X { get; }`` under the name of its backing field."""
    if backing := re.fullmatch(r'<(\w+)>k__BackingField', name):
        return f'[field: global::UnityEngine.SerializeField] public {kind} {identifier(backing[1])} {{ get; set; }}'
    return f'public {kind} {identifier(name)};'


def exported_meta(provider, assembly, namespace, name):
    """The exporter's .meta of one script. Its first-pass assembly lies in Assets/Plugins, all others in Assets/Scripts."""
    path = script_path(assembly, namespace, name).with_suffix('.cs.meta')
    found = [root for root in (provider / path, provider / 'Assets/Plugins' / path.relative_to('Assets/Scripts')) if root.is_file()]
    return found[0] if found else provider / path


def script_path(assembly, namespace, name):
    name = generic_name(name)[0]
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', assembly) or assembly in ('.', '..'):
        raise ValueError('Invalid source assembly')
    qualified(name)
    if namespace:
        qualified(namespace)
    return Path('Assets/Scripts') / assembly / Path(*namespace.split('.')) / (name + '.cs')


def guid(meta):
    matches = re.findall(rb'^guid: ([0-9a-f]{32})\r?$', read(meta), re.M)
    if len(matches) != 1:
        raise ValueError(f'Expected one MonoScript GUID in {meta.name}')
    return matches[0].decode()


class FieldScripts:
    """Walk only the serialization dependencies of a proven component, including its base classes."""

    def __init__(self, metadata, package):
        self.metadata = metadata
        self.package = package
        self.records = {}
        # Only the order of the fields matters here, so any layout of these engine types will do.
        metadata.native = {name: node(name, name) for name in ('AnimationCurve', 'Gradient')}
        self.parameters = struct.unpack_from('<II', metadata.resolver.raw_metadata, 8 + 10*8)

    def field_rows(self, index):
        proof = []
        self.metadata.members(index, (), proof)
        return [self.metadata.md['fields'][field['fieldIndex']] for field in proof if field['declaringTypeIndex'] == index]

    def external(self, assembly):
        return assembly == 'UnityEngine' or assembly.startswith('UnityEngine.') or assembly in self.package

    def abstract_members(self, lineage):
        """The methods a class must supply because an engine or package class above it only declares them."""
        slots = {}
        for owner in lineage:
            t = self.metadata.md['types'][owner]
            for method in self.metadata.md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
                if method['slot'] != 0xffff:
                    slots.setdefault(method['slot'], method)
        return [method for _, method in sorted(slots.items()) if method['flags'] & 0x400]

    def parameter_types(self, method):
        table, size = self.parameters
        first = method['parameterStart']
        if method['parameterCount'] and not 0 <= first <= size//12 - method['parameterCount']:
            raise ValueError('Method parameters lie outside the original metadata')
        return [struct.unpack_from('<i', self.metadata.resolver.raw_metadata, table + 12*(first+i) + 8)[0]
                for i in range(method['parameterCount'])]

    def draws_itself(self, index):
        t = self.metadata.md['types'][index]
        return any((method['name'], method['parameterCount']) in DRAWING for method in
                   self.metadata.md['methods'][t['methodStart']:t['methodStart'] + t['methodCount']])

    def overrides(self, lineage, type_name):
        """Empty overrides, so that the declaration compiles and Unity accepts the component."""
        resolver, lines, properties = self.metadata.resolver, [], {}
        for method in self.abstract_members(lineage):
            access = {6: 'public', 4: 'protected', 5: 'protected'}.get(method['flags'] & 7)
            if access is None or method['genericContainerIndex'] >= 0:
                raise ValueError('Unsupported abstract engine member ' + method['name'])
            result = resolver.registered_type(method['returnTypeIndex'])
            result = 'void' if result['name'] == 'void' else type_name(result)
            arguments = [resolver.registered_type(i) for i in self.parameter_types(method)]
            accessor, _, name = method['name'].partition('_')
            if method['flags'] & 0x800 and accessor in ('get', 'set') and len(arguments) == (accessor == 'set'):
                typ = result if accessor == 'get' else type_name(arguments[0])
                properties.setdefault((access, typ, identifier(name)), set()).add(accessor)
                continue
            listed = ', '.join(('ref ' if a['byRef'] else '') + type_name(a) + f' arg{i}' for i, a in enumerate(arguments))
            body = '{ }' if result == 'void' else '{ return default(' + result + '); }'
            lines.append(f'{access} override {result} {identifier(method["name"])}({listed}) {body}')
        for (access, typ, name), accessors in properties.items():
            body = (' get { return default(' + typ + '); }' if 'get' in accessors else '') + (' set { }' if 'set' in accessors else '')
            lines.append(f'{access} override {typ} {name} {{{body} }}')
        return lines

    def declaration(self, index, pending):
        m = self.metadata
        assembly = m.assembly[index]
        name, parameters = generic_name(m.resolver.name(index))
        cs = 'global::' + qualified(RENAMED.get(name, name) if self.external(assembly) else name)
        if self.external(assembly):
            return cs
        if assembly in CORE:
            raise ValueError('Unsupported managed system declaration ' + name)
        if index in self.records or index in pending:
            return cs
        if len(pending) >= 256:
            raise ValueError('Component managed declaration budget exceeded')
        t = m.md['types'][index]
        namespace, nested = m.resolver.names[index]
        script_path(assembly, namespace, nested)
        if (t['genericContainerIndex'] >= 0) != bool(parameters):
            raise ValueError('Open generic managed declaration')
        record = dict(assembly=assembly, namespace=namespace, name=nested, parameters=parameters, fields=[], members=[], references=set(), kind='class', base='')
        pending[index] = record

        def use(other):
            value = self.declaration(other, pending)
            asm = m.assembly[other]
            if asm != assembly and (asm in self.package or not asm.startswith('UnityEngine.')):
                if asm == 'Assembly-CSharp':
                    raise ValueError('Named assembly refers to the predefined script assembly')
                record['references'].add(asm)
            return value

        def field_type(desc):
            kind = desc['typeKind']
            if kind in SCALAR:
                return SCALAR[kind]
            if kind == 29:
                return field_type(desc['element']) + '[]'
            if kind == 19:
                return f"T{desc['number']}"
            if kind == 21 and desc['definition']['name'] == 'System.Collections.Generic.List`1' and len(desc['arguments']) == 1:
                return 'global::System.Collections.Generic.List<' + field_type(desc['arguments'][0]) + '>'
            if kind == 21:
                return use(desc['definition']['typeDefinitionIndex']) + '<' + ', '.join(field_type(a) for a in desc['arguments']) + '>'
            if kind in (17, 18):
                return use(desc['typeDefinitionIndex'])
            raise ValueError('Unsupported managed field type ' + desc['name'])

        lineage = m.lineage(index)
        parent = m.resolver.name(lineage[1]) if len(lineage) > 1 else None
        if parent == 'System.Enum':
            underlying = m.md['fields'][t['fieldStart']]
            if underlying['name'] != 'value__':
                raise ValueError('Unknown managed enum width')
            record.update(kind='enum', base=SCALAR[m.resolver.registered_type(underlying['typeIndex'])['typeKind']])
        else:
            if parent == 'System.ValueType':
                record['kind'] = 'struct'
            elif parent not in (None, 'System.Object'):
                record['base'] = use(lineage[1])
                inherited = m.resolver.registered_type(t['parentTypeIndex'])
                if inherited['typeKind'] == 21:
                    record['base'] += '<' + ', '.join(field_type(a) for a in inherited['arguments']) + '>'
                if self.external(m.assembly[lineage[1]]):
                    record['members'] = self.overrides(lineage[1:], field_type)
                    if parent in GRAPHICS and self.draws_itself(index):
                        record['members'].append('// The original draws its own mesh here; without its body the base would draw a white box.')
                        record['members'].append('protected override void OnPopulateMesh(global::UnityEngine.UI.VertexHelper arg0) { arg0.Clear(); }')
            for source in self.field_rows(index):
                record['fields'].append((field_type(m.resolver.registered_type(source['typeIndex'])), source['name']))
        if '.' in nested:
            outer = m.by_value.get(t['declaringIl2CppTypeIndex'])
            if outer is None or m.resolver.names[outer] != (namespace, nested.rsplit('.', 1)[0]):
                raise ValueError('Unproved nested managed type')
            self.declaration(outer, pending)
        return cs

    def add(self, key):
        owners = self.metadata.owners.get(key, ())
        if len(owners) != 1:
            raise ValueError('Source managed assembly/type identity is not unique')
        pending = {}
        self.declaration(owners[0], pending)
        self.records.update(pending)

    def write(self, project, provider):
        groups = defaultdict(dict)
        refs = defaultdict(set)
        for row in self.records.values():
            name = row['name']
            group = groups[row['assembly'], row['namespace'], generic_name(name.split('.')[0])[0]]
            if name in group:
                raise ValueError('Duplicate source managed type declaration')
            group[name] = row
            refs[row['assembly']].update(row['references'])
        # The compiler needs every assembly that the bases of a used class come from, too.
        pending = list(refs)
        while pending:
            assembly = pending.pop()
            wider = refs[assembly].union(*(refs.get(name, ()) for name in refs[assembly])) - {assembly}
            if wider != refs[assembly]:
                refs[assembly] = wider
                pending = list(refs)
        scripts = []
        destinations = [script_path(a, ns, root).as_posix().casefold() for a, ns, root in groups]
        if len(set(destinations)) != len(destinations):
            raise ValueError('Source declarations collide at the target MonoScript path')
        for (assembly, namespace, root), types in sorted(groups.items()):
            def render(name, indent):
                row = types[name]
                base = (' : ' + row['base']) if row['base'] else ''
                type_parameters = '<'+', '.join(f'T{i}' for i in range(row['parameters']))+'>' if row['parameters'] else ''
                lines = []
                if row['kind'] != 'enum':
                    lines.append(indent+'[global::System.Serializable]')
                lines.append(indent+'public '+row['kind']+' '+identifier(generic_name(name.rsplit('.', 1)[-1])[0])+type_parameters+base+' {')
                lines.extend(indent+'    '+field_line(typ, field) for typ, field in row['fields'])
                lines.extend(indent+'    '+member for member in row['members'])
                for child in sorted(types):
                    if child.rpartition('.')[0] == name:
                        lines.extend(render(child, indent+'    '))
                return [*lines, indent+'}']
            rel = script_path(assembly, namespace, root)
            path = inside(project, rel.as_posix())
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = ['// Serialized declarations from the original managed metadata. Method bodies are outside this export.']
            # A class and its generic namesakes share one file.
            body = [line for name in sorted(types) if '.' not in name for line in render(name, '    ' if namespace else '')]
            lines += ['namespace '+qualified(namespace)+' {', *body, '}'] if namespace else body
            path.write_text('\n'.join(lines)+'\n', encoding='utf-8', newline="\n")
            original = exported_meta(provider, assembly, namespace, root)
            if original.is_file():
                shutil.copyfile(original, path.with_suffix('.cs.meta'))
            scripts.append(rel.as_posix())
        for assembly, dependencies in sorted(refs.items()):
            if assembly == 'Assembly-CSharp':
                continue
            definition = project / 'Assets/Scripts' / assembly / (assembly+'.asmdef')
            # Unity reserves the names of its predefined assemblies.
            renamed = {'Assembly-CSharp-firstpass': 'Recovered.FirstPass'}
            write_json(definition, dict(name=renamed.get(assembly, assembly),
                                        references=sorted(renamed.get(name, name) for name in dependencies)))
        return scripts


def script_components(inspections, spec):
    """(MonoScript data, layout, whether it sits on a GameObject, whether the metadata covers it), once for each script.

    A build may keep all scripts in one container, so those are looked up after every container was read."""
    rows, scripts, files = {}, {}, {}
    for number, (folder, receipt) in enumerate(inspections):
        doc = load_typed(folder / 'typed-objects.json')
        objects = {(o['file'], o['pathId']): o for o in doc['objects']}
        names = {f['id']: f['name'] for f in doc['files']}
        for name in set(names.values()):
            files.setdefault(name, set()).add(number)
        verified = bool(spec and receipt['source']['sha256'] in spec['resourceSha256'])
        for obj in doc['objects']:
            if obj.get('status') != 'parsed':
                continue
            if obj['type'] == 'MonoScript':
                scripts[number, names.get(obj['file']), obj['pathId']] = obj['data']
            elif obj['type'] == 'MonoBehaviour' and (shape := schema_for(doc, obj)[1]) is not None:
                pointer = obj['data']['m_Script']
                found = referenced_object(doc, objects, obj, pointer)
                if found is not None:
                    where = number, names.get(found['file']), found['pathId']
                elif name := external_name(doc, obj, pointer):
                    where = None, name, pointer.get('pathId')
                else:
                    continue
                component = (obj['data'].get('m_GameObject') or {}).get('pathId') not in (None, '0')
                rows.setdefault((where, verified), (shape, component))
    for ((number, name, path_id), verified), (shape, component) in rows.items():
        if number is None:  # a name that two containers share proves nothing
            number = next(iter(files[name])) if len(files.get(name, ())) == 1 else None
        if info := scripts.get((number, name, path_id)):
            yield info, shape, component, verified


def bind(project, inspections, spec, installed=()):
    """``installed``: further package assemblies the project will have; their classes are used, not declared again."""
    catalog = load(read(CATALOG))
    catalog['assemblies'] = {**catalog['assemblies'], **{name: {} for name in installed if name not in catalog['assemblies']}}
    provider = project / 'SourceRecovery/Code/Provider'
    bindings, origins, gaps = {}, {}, []
    scripts, trees, described = None, TreeScripts(), []
    for info, shape, component, verified_metadata in script_components(inspections, spec):
        key = (info['m_AssemblyName'].removesuffix('.dll'), info['m_Namespace'] or '', info['m_ClassName'])
        if (key, verified_metadata) in origins:
            continue
        origins[key, verified_metadata] = True
        assembly, namespace, name = key
        full = '.'.join(filter(None, (namespace, name)))
        try:
            original = exported_meta(provider, *key)
            target = catalog['assemblies'].get(assembly, {}).get(full)
            if target:
                trees.learn(full, shape)
            if target and original.is_file():
                source = guid(original), 11500000, 3
                if source in bindings and bindings[source] != (target, 11500000, 3):
                    raise ValueError('Ambiguous source script GUID')
                bindings[source] = target, 11500000, 3
            elif assembly in installed:
                continue
            elif assembly in catalog['assemblies']:
                raise ValueError('No exact target MonoScript or exported script identity')
            elif verified_metadata and assembly not in catalog['assemblies'] and not assembly.startswith('UnityEngine.'):
                if not original.is_file():
                    raise ValueError('No exported MonoScript metadata')
                if scripts is None:
                    scripts = FieldScripts(SerializedFields(spec), catalog['assemblies'])
                try:
                    scripts.add(key)
                except (ValueError, KeyError, IndexError):
                    # For example code the game updates by itself, which the metadata of the build does not hold.
                    described.append((key, shape, component))
            elif not assembly.startswith('UnityEngine.') and original.is_file():
                described.append((key, shape, component))
        except (ValueError, KeyError, IndexError) as error:
            gaps.append(dict(assembly=assembly, type=full, reason=str(error)[:350]))
    generated = scripts.write(project, provider) if scripts else []
    for key, shape, component in described:  # after every package class of the source is known
        if (project / script_path(*key)).exists() or scripts and key in {(r['assembly'], r['namespace'], r['name']) for r in scripts.records.values()}:
            continue
        try:
            trees.add(key, shape, component)
        except ValueError as error:
            gaps.append(dict(assembly=key[0], type='.'.join(filter(None, key[1:])), reason=str(error)[:350]))
    for key, row in sorted(trees.records.items()):
        path = inside(project, script_path(*key).as_posix())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(trees.render(key), encoding='utf-8', newline="\n")
        shutil.copyfile(exported_meta(provider, *key), path.with_suffix('.cs.meta'))
        generated.append(path.relative_to(project).as_posix())
    for assembly in sorted({key[0] for key in trees.records} - {'Assembly-CSharp'}):
        path = project / 'Assets/Scripts' / assembly / (assembly + '.asmdef')
        # Other scripts of this assembly may come from the metadata, with references of their own.
        known = load(read(path)) if path.is_file() else dict(name='Recovered.FirstPass' if assembly == 'Assembly-CSharp-firstpass' else assembly)
        write_json(path, dict(known, references=sorted({*known.get('references', ()), 'UnityEngine.UI', 'Unity.TextMeshPro'})))
    changed = []
    if bindings or trees.records or (scripts and any(r['references'] & catalog['assemblies'].keys() for r in scripts.records.values())):
        path = project / 'Packages/manifest.json'
        manifest = load(read(path))
        manifest['dependencies'][catalog['package']] = catalog['version']
        write_json(path, manifest)
    if bindings:
        for path in sorted((project/'Assets').rglob('*')):
            if path.suffix not in ('.unity', '.prefab', '.asset', '.anim', '.controller', '.overrideController'):
                continue
            raw = read(path, max_bytes=256*1024**2)
            bound = rebind(raw, bindings)
            if bound != raw:
                path.write_bytes(bound)
                changed.append(path.relative_to(project).as_posix())
    return dict(generatedScripts=generated, generatedHashes={rel: fingerprint(inside(project, rel)) for rel in generated},
                packageScriptBindings=len(bindings), boundAssets=changed, gaps=gaps,
                packageGuids=sorted({t[0] for t in bindings.values()}), originalMethodBodies=0, native='not_run')
