"""Resolve original object identities against the exported project's GUID-preserving relocation."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import re
import struct

from PIL import Image

from grea.recovery.io import inside, read
from grea.recovery.layout.standard import find_analysis
from grea.recovery.providers.assetripper import fingerprint
from grea.recovery.unity.unity_code_model import CORE_FIELDS
from grea.recovery.unity.unity_events import schema_for
from grea.recovery.unity.unity_field_scripts import CATALOG, script_path
from grea.recovery.unity.unity_native import document, require
from grea.recovery.unity.unity_payloads import load_typed

# Only importers with an unambiguous main object type can use an exported source name.
IMPORTERS = {'Font': {'.ttf', '.otf'}, 'Texture2D': {'.png', '.jpg', '.jpeg', '.tga', '.exr'},
             'TextAsset': {'.bytes', '.txt', '.json', '.csv', '.xml'}}
HEADER = re.compile(rb'^--- !u!(\d+) &(-?\d+)(?: stripped)?\r?$', re.M)


def float_signature(pairs):
    """Use all saved scalar shader properties; an empty or duplicate set cannot disambiguate a material."""
    if not isinstance(pairs, list) or not pairs:
        return None
    try:
        values = {k: struct.pack('<f', float(v)) for k, v in pairs}
    except (OverflowError, TypeError, ValueError, struct.error):
        return None
    return tuple(sorted(values.items())) if len(values) == len(pairs) else None


def exported_material_signature(path):
    raw = read(path, max_bytes=128*1024**2)
    section = re.search(rb'^    m_Floats:\r?\n((?:    (?:  |- )[^\n]*\n)+)', raw, re.M)
    if not section:
        return None
    pairs = []
    for line in section[1].decode('utf-8').splitlines():
        key, sep, value = line.strip().removeprefix('- ').partition(': ')
        if not sep:
            return None
        pairs.append((key, value))
    return float_signature(pairs)


class ObjectMap:
    def __init__(self, project, docs, moves):
        self.project = project
        self.docs = docs
        self.files = {}
        self.file_names = defaultdict(list)
        self.objects = {}
        self.scenes = {}
        self.moves = {r['source']: r for r in moves}
        self.by_stem = defaultdict(list)
        self.suffixed = defaultdict(list)
        self.origins = Counter()
        self.texture_sizes = Counter()
        self.material_values = Counter()
        self.native = {}
        self.prefabs = {}
        self.yaml = {}
        for row in moves:
            stem = Path(row['source']).stem
            self.by_stem[stem].append(row)
            if base := re.fullmatch(r'(.+)_\d+', stem):
                self.suffixed[base[1]].append(row)
        for index, doc in enumerate(docs):
            for f in doc['files']:
                key = index, f['id']
                self.files[key] = f
                self.file_names[f['name']].append(key)
            settings = [o['data']['scenes'] for o in doc['objects'] if o['type'] == 'BuildSettings' and 'scenes' in o.get('data', {})]
            if len(settings) == 1:
                self.scenes[index] = settings[0]
            for obj in doc['objects']:
                self.objects[index, obj['file'], obj['pathId']] = obj
        for key, obj in self.objects.items():
            self.origins[self.type_name(key), obj.get('name')] += 1
            if obj['type'] == 'Material':
                props = obj.get('data', {}).get('m_SavedProperties', {})
                self.material_values[obj.get('name'), float_signature(props.get('m_Floats'))] += 1
            if obj['type'] == 'Texture2D':
                data = obj.get('data', {})
                self.texture_sizes[obj.get('name'), data.get('m_Width'), data.get('m_Height')] += 1

    def target(self, key, ptr):
        if not isinstance(ptr, dict) or ptr.get('$type') != 'UnityPPtr' or ptr['pathId'] == '0':
            return None
        owner = key[:2]
        if ptr['fileId'] != '0':
            tables = [e['path'] for e in self.files[owner]['externals'] if e['fileId'] == ptr['fileId']]
            if len(tables) != 1:
                return None
            name = tables[0].replace('\\', '/').rsplit('/', 1)[-1]
            keys = self.file_names.get(name, ())
            local = [k for k in keys if k[0] == key[0]]
            choices = local or keys
            if len(choices) != 1:
                return None
            owner = choices[0]
        result = (*owner, ptr['pathId'])
        return result if result in self.objects else None

    def script(self, key):
        row = self.objects[key]
        target = self.target(key, row.get('data', {}).get('m_Script'))
        obj = self.objects.get(target, {})
        if obj.get('type') == 'MonoScript':
            data = obj.get('data', {})
            if data.get('m_ClassName') and data.get('m_AssemblyName'):
                return data['m_AssemblyName'].removesuffix('.dll'), data.get('m_Namespace', ''), data['m_ClassName']
        return None

    def type_name(self, key):
        obj = self.objects[key]
        if obj['type'] == 'AnimatorController':
            return 'UnityEditor.Animations.AnimatorController'
        if obj['type'] != 'MonoBehaviour':
            return 'UnityEngine.' + obj['type']
        script = self.script(key)
        return '.'.join(filter(None, script[1:])) if script else ''

    def documents(self, row):
        path = row['target']
        if path not in self.yaml:
            raw = read(inside(self.project, path), max_bytes=128*1024**2)
            matches = list(HEADER.finditer(raw)) if raw.startswith(b'%YAML') else []
            data = []
            for i, match in enumerate(matches):
                stop = matches[i+1].start() if i+1 < len(matches) else len(raw)
                name = re.compile(rb'^  m_Name: ([^\r\n]*)', re.M).search(raw, match.end(), stop)
                text = name[1].decode('utf-8') if name else ''
                if text.startswith('"'):
                    try:
                        text = json.loads(text)
                    except ValueError:
                        text = None
                data.append((match[1].decode(), match[2].decode(), text))
            self.yaml[path] = data
        return self.yaml[path]

    def prefab(self, go):
        """Match an original root and its ordered transform children to one native prefab."""
        if go in self.prefabs:
            return self.prefabs[go]
        chain, seen, current = [], set(), go
        while current and current not in seen:
            seen.add(current)
            row = self.objects[current]
            components = [self.target(current, c.get('component')) for c in row.get('data', {}).get('m_Component', [])]
            transforms = [k for k in components if k and self.objects[k]['type'] in ('Transform', 'RectTransform')]
            if len(transforms) != 1:
                return None
            tr = transforms[0]
            data = self.objects[tr].get('data', {})
            father = self.target(tr, data.get('m_Father'))
            if not father:
                if data.get('m_Father', {}).get('pathId') != '0':
                    return None
                name = row.get('name')
                matches = [r for r in self.by_stem[name] if r['target'].endswith('.prefab')]
                if len(matches) == 1 and self.origins[self.type_name(current), name] == 1:
                    self.prefabs[go] = matches[0], '/'.join(map(str, [0, *reversed(chain)]))
                    return self.prefabs[go]
                return None
            children = [self.target(father, p) for p in self.objects[father].get('data', {}).get('m_Children', [])]
            if children.count(tr) != 1:
                return None
            chain.append(children.index(tr))
            current = self.target(father, self.objects[father]['data'].get('m_GameObject'))
        return None

    def locate(self, key):
        if key not in self.native:
            self.native[key] = self._locate(key)
        return self.native[key]

    def _locate(self, key):
        obj = self.objects[key]
        name = obj.get('name')
        typ = self.type_name(key)
        serialized = self.files[key[:2]]['name']
        match = re.fullmatch(r'level(\d+)', serialized)
        script = self.script(key) if obj['type'] == 'MonoBehaviour' else None
        base = dict(type=typ)
        if script:
            base['assembly'] = script[0]
        if match:
            scenes = self.scenes.get(key[0], [])
            idx = int(match[1])
            row = self.moves.get(scenes[idx]) if idx < len(scenes) else None
            if row:
                return dict(base, asset=row['target'], guid=row['guid'], localId=key[2])
            return None
        go = key if obj['type'] == 'GameObject' else self.target(key, obj.get('data', {}).get('m_GameObject'))
        if go:
            prefab = self.prefab(go)
            if not prefab:
                return None
            row, hierarchy = prefab
            comps = [self.target(go, c.get('component')) for c in self.objects[go]['data']['m_Component']]
            peers = [k for k in comps if k and self.type_name(k) == typ]
            if go != key and peers.count(key) != 1:
                return None
            return dict(base, asset=row['target'], guid=row['guid'], hierarchy=hierarchy,
                        ordinal=0 if go == key else peers.index(key))
        if not name:
            return None
        size = signature = None
        stem = name.replace('/', '_').replace('\\', '_')
        choices = self.by_stem[stem]
        if self.origins[typ, name] != 1:
            data = obj.get('data', {})
            if obj['type'] == 'Texture2D':
                size = data.get('m_Width'), data.get('m_Height')
                if not all(type(n) is int and n > 0 for n in size) or self.texture_sizes[(name, *size)] != 1:
                    return None
            elif obj['type'] == 'Material':
                signature = float_signature(data.get('m_SavedProperties', {}).get('m_Floats'))
                if not signature or self.material_values[name, signature] != 1:
                    return None
            else:
                return None
            choices = [*choices, *self.suffixed[stem]]
        candidates = []
        for row in choices:
            suffix = Path(row['target']).suffix.lower()
            if suffix in IMPORTERS.get(obj['type'], ()):
                if size:
                    try:
                        with Image.open(inside(self.project, row['target'])) as image:
                            if image.size != size:
                                continue
                    except OSError:
                        continue
                candidates.append(dict(base, asset=row['target'], guid=row['guid'], main=True))
            elif suffix in ('.asset', '.mat', '.anim', '.controller', '.mixer', '.overridecontroller'):
                if signature and (suffix != '.mat' or exported_material_signature(inside(self.project, row['target'])) != signature):
                    continue
                for cls, ident, label in self.documents(row):
                    if cls == str(obj['classId']) and label == name:
                        candidates.append(dict(base, asset=row['target'], guid=row['guid'], localId=ident))
        return candidates[0] if len(candidates) == 1 else None


def source_plan(project, exports):
    analyzed = find_analysis(project, 'unity-typed-objects.json')
    more = sorted(analyzed.parent.glob('dependency-typed-*.json'), key=lambda p: int(p.stem.rsplit('-', 1)[1]))
    paths = [analyzed, *more]
    docs = [load_typed(p) for p in paths]
    moves = document(find_analysis(project, 'unity-relocation.json'))['moves']
    lookup = ObjectMap(project, docs, moves)
    by_hash = {fingerprint(p): i for i, p in enumerate(paths)}
    package = document(CATALOG)
    manifest = document(project / 'Packages/manifest.json')
    entries = []
    for receipt in exports:
        require(receipt['typedSha256'] in by_hash, 'Field export has no matching typed input')
        index = by_hash[receipt['typedSha256']]
        for filename, ids in receipt['files'].items():
            files = [k for k in lookup.file_names[filename] if k[0] == index]
            require(len(files) == 1 and len(ids) == len(set(ids)), 'Invalid field export object inventory')
            for pid in ids:
                key = (*files[0], pid)
                obj = lookup.objects[key]
                source, shape = schema_for(docs[index], obj)
                require(shape is not None, 'Unverified original field layout')
                fields = {n['name']: n for n in shape['children'] if n['name'] not in CORE_FIELDS}
                fields = {k: (fields[k], v) for k, v in obj['data'].items() if k in fields}
                script = lookup.script(key)
                script_guid = None
                if script and manifest['dependencies'].get(package['package']) == package['version']:
                    script_guid = package['assemblies'].get(script[0], {}).get(lookup.type_name(key))
                if script and not script_guid:
                    try:
                        script_guid = lookup.moves.get(script_path(*script).as_posix(), {}).get('guid')
                    except ValueError:
                        pass
                owner = lookup.target(key, obj['data'].get('m_GameObject'))
                attached = obj['data'].get('m_GameObject', {}).get('pathId') != '0'
                entries.append(dict(key=key, containerSha256=docs[index]['source']['sha256'], attached=attached, owner=lookup.locate(owner) if owner else None,
                                    enabled=bool(obj['data'].get('m_Enabled')), name=obj.get('name'), file=filename, pathId=pid, layout=source[0], type=lookup.type_name(key),
                                    rawSha256=obj['rawSha256'], target=lookup.locate(key), scriptGuid=script_guid, fields=fields))
    # One native identity cannot certify two distinct original components.
    identities = Counter(tuple(sorted(e['target'].items())) for e in entries if e['target'])
    for entry in entries:
        if entry['target'] and identities[tuple(sorted(entry['target'].items()))] != 1:
            entry['target'] = None
    return lookup, entries
