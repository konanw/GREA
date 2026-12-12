"""Bind package MonoScripts and emit data-only managed declarations for verified native objects."""
from collections import defaultdict
from pathlib import Path
import re
import shutil

from grea.recovery.code.wasm.il2cpp_serialization import CORE, SerializedFields
from grea.recovery.io import inside, load, read, write_json
from grea.recovery.providers.assetripper import fingerprint
from grea.recovery.prefab.unity.unity_prefab_script_tuples import rebind
from grea.recovery.unity.unity_code_model import identifier
from grea.recovery.unity.unity_events import referenced_object, schema_for
from grea.recovery.unity.unity_payloads import load_typed


CATALOG = Path(__file__).parents[1] / 'targets/unity_source/ugui-scripts.json'
SCALAR = {2:'bool', 3:'char', 4:'sbyte', 5:'byte', 6:'short', 7:'ushort', 8:'int', 9:'uint',
          10:'long', 11:'ulong', 12:'float', 13:'double', 14:'string'}


def qualified(name):
    return '.'.join(identifier(part) for part in name.split('.'))


def script_path(assembly, namespace, name):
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

    def field_rows(self, index):
        proof = []
        self.metadata.members(index, (), proof)
        return [self.metadata.md['fields'][field['fieldIndex']] for field in proof if field['declaringTypeIndex'] == index]

    def declaration(self, index, pending):
        m = self.metadata
        assembly = m.assembly[index]
        name = m.resolver.name(index)
        cs = 'global::' + qualified(name)
        if assembly.startswith('UnityEngine.') or assembly == 'UnityEngine' or assembly in self.package:
            if assembly == 'UnityEngine.UI' and name == 'UnityEngine.UI.BaseMeshEffect':
                raise ValueError('Native base requires an original abstract mesh callback')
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
        if t['genericContainerIndex'] >= 0:
            raise ValueError('Open generic managed declaration')
        record = dict(assembly=assembly, namespace=namespace, name=nested, fields=[], references=set(), kind='class', base='')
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
            if kind == 21 and desc['definition']['name'] == 'System.Collections.Generic.List`1' and len(desc['arguments']) == 1:
                return 'global::System.Collections.Generic.List<' + field_type(desc['arguments'][0]) + '>'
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
            for source in self.field_rows(index):
                record['fields'].append((field_type(m.resolver.registered_type(source['typeIndex'])), identifier(source['name'])))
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
            group = groups[row['assembly'], row['namespace'], name.split('.')[0]]
            if name in group:
                raise ValueError('Duplicate source managed type declaration')
            group[name] = row
            refs[row['assembly']].update(row['references'])
        scripts = []
        destinations = [script_path(a, ns, root).as_posix().casefold() for a, ns, root in groups]
        if len(set(destinations)) != len(destinations):
            raise ValueError('Source declarations collide at the target MonoScript path')
        for (assembly, namespace, root), types in sorted(groups.items()):
            def render(name, indent):
                row = types[name]
                base = (' : ' + row['base']) if row['base'] else ''
                lines = []
                if row['kind'] != 'enum':
                    lines.append(indent+'[global::System.Serializable]')
                lines.append(indent+'public '+row['kind']+' '+identifier(name.rsplit('.', 1)[-1])+base+' {')
                for typ, field in row['fields']:
                    lines.append(indent+'    public '+typ+' '+field+';')
                for child in sorted(types):
                    if child.rpartition('.')[0] == name:
                        lines.extend(render(child, indent+'    '))
                return [*lines, indent+'}']
            rel = script_path(assembly, namespace, root)
            path = inside(project, rel.as_posix())
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = ['// Serialized declarations from the original managed metadata. Method bodies are outside this export.']
            if namespace:
                lines += ['namespace '+qualified(namespace)+' {', *render(root, '    '), '}']
            else:
                lines += render(root, '')
            path.write_text('\n'.join(lines)+'\n', encoding='utf-8', newline="\n")
            original = provider / rel.with_suffix('.cs.meta')
            if original.is_file():
                shutil.copyfile(original, path.with_suffix('.cs.meta'))
            scripts.append(rel.as_posix())
        for assembly, dependencies in sorted(refs.items()):
            if assembly == 'Assembly-CSharp':
                continue
            definition = project / 'Assets/Scripts' / assembly / (assembly+'.asmdef')
            write_json(definition, dict(name=assembly, references=sorted(dependencies)))
        return scripts


def bind(project, inspections, spec):
    catalog = load(read(CATALOG))
    provider = project / 'SourceRecovery/Code/Provider'
    bindings, origins, gaps = {}, {}, []
    scripts = None
    for folder, receipt in inspections:
        doc = load_typed(folder / 'typed-objects.json')
        objects = {(o['file'], o['pathId']):o for o in doc['objects']}
        verified_metadata = spec and receipt['source']['sha256'] in spec['resourceSha256']
        for obj in doc['objects']:
            if obj['type'] != 'MonoBehaviour' or schema_for(doc, obj)[1] is None:
                continue
            script = referenced_object(doc, objects, obj, obj['data']['m_Script'])
            if not script or script['type'] != 'MonoScript':
                continue
            info = script['data']
            key = (info['m_AssemblyName'].removesuffix('.dll'), info['m_Namespace'] or '', info['m_ClassName'])
            if (key, bool(verified_metadata)) in origins:
                continue
            origins[key, bool(verified_metadata)] = True
            assembly, namespace, name = key
            full = '.'.join(filter(None, (namespace, name)))
            try:
                original = provider / script_path(*key).with_suffix('.cs.meta')
                target = catalog['assemblies'].get(assembly, {}).get(full)
                if target and original.is_file():
                    source = guid(original), 11500000, 3
                    if source in bindings and bindings[source] != (target, 11500000, 3):
                        raise ValueError('Ambiguous source script GUID')
                    bindings[source] = target, 11500000, 3
                elif assembly in catalog['assemblies']:
                    raise ValueError('No exact target MonoScript or exported script identity')
                elif verified_metadata and assembly not in catalog['assemblies'] and not assembly.startswith('UnityEngine.'):
                    if not original.is_file():
                        raise ValueError('No exported MonoScript metadata')
                    if scripts is None:
                        scripts = FieldScripts(SerializedFields(spec), catalog['assemblies'])
                    scripts.add(key)
            except (ValueError, KeyError, IndexError) as error:
                gaps.append(dict(assembly=assembly, type=full, reason=str(error)[:350]))
    generated = scripts.write(project, provider) if scripts else []
    changed = []
    if bindings or (scripts and any(r['references'] & catalog['assemblies'].keys() for r in scripts.records.values())):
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
