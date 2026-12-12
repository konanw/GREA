"""Point converted asset references at third-party scripts to the scripts the target project actually provides.

The conversion quarantines every original script slot. Slots of recovered game assemblies return as sources
(see source_assembly); slots of third-party assemblies have no source in the project. Their references are
rebound to the pinned Unity UI package script (catalog GUID, fileID 11500000) or to the unique shipped provider
DLL that declares the same type (DLL GUID, MD4 fileID). Anything else stays as it was and is reported.
"""
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import re

from grea.kernel.unity_script_identity import plugin_script_file_id
from grea.kernel.io import inside, read
from grea.kernel.managed_metadata import inspect_managed
from grea.recovery.prefab.unity.unity_prefab_script_tuples import rebind
from grea.recovery.unity.unity_replay_sources import require

SOURCE_SCRIPT = 11500000
TEXT_ASSETS = {'.prefab', '.unity', '.asset', '.mat', '.controller', '.overridecontroller', '.anim', '.mixer',
               '.playable', '.signal', '.physicsmaterial2d', '.lighting', '.shadervariants', '.preset'}
META_GUID = re.compile(rb'^guid: ([0-9a-f]{32})\r?$', re.M)


def meta_guid(meta):
    found = META_GUID.findall(read(meta))
    require(len(found) == 1, 'Exactly one GUID required in ' + str(meta))
    return found[0].decode()


def ugui_catalog(project):
    catalog = json.loads(files('grea.recovery').joinpath('targets', 'unity_source', 'ugui-scripts.json').read_text(encoding='utf-8'))
    manifest_path = project/'Packages/manifest.json'
    if not manifest_path.is_file():
        return {}
    manifest = json.loads(manifest_path.read_bytes())
    if manifest.get('dependencies', {}).get(catalog['package']) != catalog['version']:
        return {}
    return catalog['assemblies']


def library_metas(project, libraries):
    """Give every shipped provider DLL a stable GUID so references can name it before Unity imports it."""
    guids, written = {}, []
    for row in libraries:
        meta = inside(project, row['path'] + '.meta')
        if not meta.exists():
            guid = sha256(('grea-provider-plugin:' + row['name']).encode()).hexdigest()[:32]
            meta.write_text(f'fileFormatVersion: 2\nguid: {guid}\n', encoding='utf-8', newline="\n")
            written.append(meta.relative_to(project).as_posix())
        guids[row['name']] = meta_guid(meta)
    require(len(set(guids.values())) == len(guids), 'Provider DLL GUIDs collide')
    return guids, written


def bindings_for(project, slots, source_assemblies, libraries, guids):
    catalog = ugui_catalog(project)
    declared = {}
    for row in libraries:
        for name in inspect_managed(read(inside(project, row['path']), max_bytes=64*1024**2))['types']:
            declared.setdefault(name, []).append(row['name'])
    bindings, mapped, unmapped = {}, {}, []
    for source, meta in sorted(slots.items()):
        parts = Path(source).parts            # Assets/Scripts/<assembly>/<namespace...>/<Type>.cs
        assembly = parts[2]
        if assembly in source_assemblies:
            continue
        full = '.'.join(Path(*parts[3:]).with_suffix('').parts)
        original = (meta_guid(meta), SOURCE_SCRIPT, 3)
        package = catalog.get(assembly, {}).get(full)
        owners = declared.get(full, [])
        if package:
            bindings[original] = (package, SOURCE_SCRIPT, 3)
            mapped[full] = dict(kind='package', assembly=assembly, guid=package)
        elif len(owners) == 1:
            namespace, _, name = full.rpartition('.')
            target = (guids[owners[0]], plugin_script_file_id(namespace, name), 3)
            bindings[original] = target
            mapped[full] = dict(kind='plugin', assembly=assembly, provider=owners[0], guid=target[0], fileID=target[1])
        else:
            unmapped.append(dict(script=full, assembly=assembly, reason='ambiguous provider' if owners else 'no provider'))
    return bindings, mapped, unmapped


def rebind_assets(project, bindings):
    """Rewrite exact MonoScript PPtrs; returns changed paths and per-target reference counts."""
    pattern = re.compile(rb'(?:m_Script|script): \{fileID: (-?\d+), guid: ([0-9a-f]{32}), type: (\d+)\}')
    changed, counts = [], {}
    for path in sorted(p for p in (project/'Assets').rglob('*') if p.suffix.lower() in TEXT_ASSETS and p.is_file()):
        data = path.read_bytes()
        updated = rebind(data, bindings)
        if updated == data:
            continue
        for local, guid, kind in pattern.findall(data):
            key = (guid.decode(), int(local), int(kind))
            if key in bindings:
                counts[bindings[key][0]] = counts.get(bindings[key][0], 0) + 1
        path.write_bytes(updated)
        changed.append(path.relative_to(project).as_posix())
    return changed, counts


def remap_third_party(project, slots, source_assemblies, libraries):
    guids, metas = library_metas(project, libraries)
    bindings, mapped, unmapped = bindings_for(project, slots, source_assemblies, libraries, guids)
    changed, counts = rebind_assets(project, bindings)
    referenced = {m['guid'] for m in mapped.values()}
    report = dict(mapped=mapped, unmapped=unmapped, providerGuids=guids, rewrittenFiles=len(changed),
                  references=sum(counts.values()), referencedTargets=len(referenced & counts.keys()))
    return report, set(changed), metas
