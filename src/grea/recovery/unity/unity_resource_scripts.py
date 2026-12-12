"""Retain late-bound Player types and optionally emit data declarations from their source TypeTrees."""
from collections import defaultdict
import json
from xml.etree import ElementTree as ET

from grea.recovery.code.wasm.il2cpp_serialization import CORE, SerializedFields
from grea.recovery.io import load, read, sha
from grea.recovery.unity.unity_field_scripts import CATALOG, FieldScripts

# Properties emitted by the Unity base serializer ahead of managed fields.
BASE_FIELDS = {'m_ObjectHideFlags', 'm_CorrespondingSourceObject', 'm_PrefabInstance', 'm_PrefabAsset',
               'm_GameObject', 'm_Enabled', 'm_EditorHideFlags', 'm_Script', 'm_Name', 'm_EditorClassIdentifier'}


class SourceTreeScripts(FieldScripts):
    def __init__(self, metadata, packages):
        super().__init__(metadata, packages)
        self.fields = {}
        self.shapes = set()

    def field_rows(self, index):
        if index not in self.fields:
            raise ValueError('Missing serialized layout for ' + self.metadata.resolver.name(index))
        return self.fields[index]

    def observe(self, index, children):
        m = self.metadata
        # A repeated inline value layout needs to be walked only once.
        shape = (index, sha(json.dumps(children, separators=(',', ':')).encode()))
        if shape in self.shapes:
            return
        self.shapes.add(shape)
        lineage = [i for i in reversed(m.lineage(index)) if not (
            m.assembly[i] in CORE or m.assembly[i].startswith('UnityEngine.'))]
        fields = defaultdict(list)
        owners = defaultdict(list)
        for owner in lineage:
            decl = m.md['types'][owner]
            for field in m.md['fields'][decl['fieldStart']:decl['fieldStart']+decl['fieldCount']]:
                owners[field['name']].append((owner, field))
        for name, _, nested in children:
            if len(owners[name]) != 1:
                raise ValueError('No unique managed field for '+m.resolver.name(index)+'.'+name)
            owner, field = owners[name][0]
            fields[owner].append(field)
            desc = m.resolver.registered_type(field['typeIndex'])
            if desc['typeKind'] in (21, 29):
                if len(nested) != 1 or nested[0][:2] != ['Array', 'Array'] or len(nested[0][2]) != 2:
                    raise ValueError('Expected source array for '+name)
                nested = nested[0][2][1][2]
                if desc['typeKind'] == 21:
                    if desc['definition']['name'] != 'System.Collections.Generic.List`1' or len(desc['arguments']) != 1:
                        raise ValueError('Unsupported serialized generic '+name)
                    desc = desc['arguments'][0]
                else:
                    desc = desc['element']
            if desc['typeKind'] not in (17, 18):
                continue
            child = desc['typeDefinitionIndex']
            if m.assembly[child] in CORE or m.assembly[child].startswith('UnityEngine.') or m.assembly[child] in self.package:
                continue
            if any(m.resolver.name(i) == 'System.Enum' for i in m.lineage(child)):
                continue
            self.observe(child, nested)
        for owner in lineage:
            prior = self.fields.setdefault(owner, fields[owner])
            if prior != fields[owner]:
                raise ValueError('Different serialized field lists for '+m.resolver.name(owner))

    def add_tree(self, key, tree):
        indexes = self.metadata.owners.get(key, ())
        if len(indexes) != 1 or tree[1] != 'MonoBehaviour':
            raise ValueError('Missing unique source component and managed type')
        self.observe(indexes[0], [item for item in tree[2] if item[0] not in BASE_FIELDS])
        self.add(key)


def declarations(members, layouts, out):
    selected = [r for r in members if r.get('scriptType')]
    managed = None
    gaps = []
    if layouts and selected:
        packages = load(read(CATALOG))['assemblies']
        managed = SourceTreeScripts(SerializedFields(layouts), packages)
        scope = set(layouts['resourceSha256'])
        for row in selected:
            key = row['assembly'], row['scriptNamespace'], row['scriptClass']
            if key[0] in packages or key[0].startswith('UnityEngine.'):
                continue
            try:
                if row['memberCarrierSha256'] not in scope or 'fieldTree' not in row:
                    raise ValueError('Source layout outside the pinned bundle scope or no embedded TypeTree')
                # Only merge complete declarations for a given asset.
                candidate = SourceTreeScripts(managed.metadata, packages)
                candidate.add_tree(key, row['fieldTree'])
                for index in managed.records.keys() & candidate.records.keys():
                    if managed.records[index] != candidate.records[index]:
                        raise ValueError('Conflicting script declarations across source assets')
                managed.records.update(candidate.records)
            except (ValueError, KeyError, IndexError) as exc:
                gaps.append(dict(key=row['key'], type=row['scriptType'], reason=str(exc)))
    project = out/'ScriptDeclarations'
    files = managed.write(project, out/'provider') if managed else []
    root = ET.Element('linker')
    groups = defaultdict(set)
    for row in selected:
        groups[row['assembly']].add(row['scriptType'])
    for assembly, types in sorted(groups.items()):
        group = ET.SubElement(root, 'assembly', fullname=assembly, ignoreIfMissing='1')
        for name in sorted(types):
            ET.SubElement(group, 'type', fullname=name, preserve='all')
    ET.indent(root)
    (out/'link.xml').write_bytes(ET.tostring(root, encoding='utf-8')+b'\n')
    return dict(files=files, gaps=gaps, methodBodies=0)
