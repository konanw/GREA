"""Recover editable GLES shaders and their renderer material bindings in a fresh candidate."""
import json
import re
from collections import defaultdict
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from grea.recovery.io import read, sha
from grea.recovery.unity import unity_serialized_shader as serialized
from grea.recovery.unity.unity_asset_references import remap_pointers
from grea.recovery.unity.unity_gles_shader import shaderlab
from grea.recovery.unity.unity_layout import YAML_SUFFIXES
from grea.recovery.unity.unity_material_curves import property_bindings, restore
from grea.recovery.unity.unity_source_formats import load as load_unity_source

_SHADER = re.compile(rb'^--- !u!48 &(-?\d+)\s*$', re.M)
_GUID = re.compile(rb'^guid: ([0-9a-f]{32})\r?$', re.M)
_BUNDLE_FIELDS = ('assetBundleName', 'assetBundleVariant')


def shader_meta(guid, fields):
    return ('fileFormatVersion: 2\nguid: ' + guid + '\nShaderImporter:\n  externalObjects: {}\n'
            '  defaultTextures: []\n  nonModifiableTextures: []\n  preprocessorOverride: 0\n  userData: \n'
            + ''.join(f'  {key}: {fields.get(key, "")}\n' for key in _BUNDLE_FIELDS))


def rebuild_program(form, blob):
    programs = serialized.extract_programs(form, blob)
    code, counts = shaderlab(form, lambda index, gpu: programs[gpu][index])
    return programs, code, counts


def _signature(programs):
    return sha(json.dumps(programs, sort_keys=True).encode())


def _sources(inspections):
    import UnityPy

    sources = defaultdict(list)
    failures = []
    for path, expected_sha in inspections:
        raw = read(path, max_bytes=128 * 1024**2)
        if sha(raw) != expected_sha:
            raise ValueError(f'Shader source container changed: {path}')
        for obj in load_unity_source(raw).objects:
            if obj.type.name != 'Shader':
                continue
            origin = dict(containerSha256=expected_sha, serializedFile=obj.assets_file.name, pathId=str(obj.path_id))
            try:
                form, blob = serialized.from_bundle_object(obj)
                if serialized.program_platforms(form, blob):
                    sources[serialized.form_identity(form)].append((origin, form, blob))
            except (ValueError, KeyError, TypeError, IndexError) as error:
                failures.append(dict(source=origin, reason=str(error)))
    return sources, failures


def select_program(form, blob, candidates):
    """Use the asset's own programs, or require all exact-form sources to agree."""
    identity = serialized.form_identity(form)
    matching = [row for row in candidates if serialized.form_identity(row[1]) == identity]
    if serialized.program_platforms(form, blob):
        programs, code, counts = rebuild_program(form, blob)
        digest = _signature(programs)
        origins = [origin for origin, candidate_form, candidate_blob in matching
                   if _signature(serialized.extract_programs(candidate_form, candidate_blob)) == digest]
        return digest, code, counts, origins
    if not matching:
        raise ValueError('No exact authored form with GLES programs')
    selected = {}
    for origin, candidate_form, candidate_blob in matching:
        programs, code, counts = rebuild_program(candidate_form, candidate_blob)
        digest = _signature(programs)
        selected.setdefault(digest, (code, counts, []))[2].append(origin)
    if len(selected) != 1:
        raise ValueError('Identical authored form has conflicting GLES programs')
    digest, (code, counts, origins) = next(iter(selected.items()))
    return digest, code, counts, origins


def promote(project, inspections):
    """Use stable GUIDs for exact shaders and update local provider PPtrs before relocation."""
    sources, failed = _sources(inspections)
    assets = project / 'Assets'
    report = dict(shaders=[], failed=failed, materialCurves=[], referencesRewritten=0)
    if not sources:
        return report
    properties = [p for rows in sources.values() for _, form, _ in rows
                  for p in form['m_PropInfo']['m_Props']]
    bindings = property_bindings(properties)
    targets = {}
    existing_guids = defaultdict(list)
    for meta in assets.rglob('*.meta'):
        for guid in _GUID.findall(meta.read_bytes()):
            existing_guids[guid.decode()].append(meta)
    for asset in sorted(assets.rglob('*.asset')):
        with asset.open('rb') as handle:
            header = _SHADER.search(handle.read(512))
        if not header:
            continue
        relative = asset.relative_to(project).as_posix()
        meta = asset.with_suffix('.asset.meta')
        shader = asset.with_suffix('.shader')
        shader_sidecar = shader.with_suffix('.shader.meta')
        try:
            text = meta.read_bytes()
            [provider_guid] = _GUID.findall(text)
            provider_guid = provider_guid.decode()
            if existing_guids[provider_guid] != [meta]:
                raise ValueError('Provider Shader GUID is ambiguous')
            form, blob = serialized.from_text_asset(asset)
            identity = serialized.form_identity(form)
            digest, code, counts, origins = select_program(form, blob, sources[identity])
            fields = {}
            for key in _BUNDLE_FIELDS:
                match = re.search(rf'^  {key}: *(.*)$', text.decode('utf-8'), re.M)
                if match:
                    fields[key] = match[1].strip()
            destination = shader.relative_to(project).as_posix()
            guid = uuid5(NAMESPACE_URL, f'grea:unity-gles-shader:{destination}:{identity}:{digest}').hex
            if shader.exists() or shader_sidecar.exists() or guid in existing_guids:
                raise ValueError('Shader destination or its GUID already exists')
        except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
            report['failed'].append(dict(asset=relative, reason=str(error)))
            continue
        shader.write_text(code, encoding='utf-8', newline="\n")
        shader_sidecar.write_text(shader_meta(guid, fields), encoding='utf-8', newline="\n")
        asset.unlink()
        meta.unlink()
        existing_guids[guid] = [shader_sidecar]
        targets[provider_guid] = int(header[1]), guid, 4800000, destination
        report['shaders'].append(dict(asset=relative, shader=destination, oldGuid=provider_guid,
                                      guid=guid, name=form['m_Name'], formSha256=identity,
                                      programSha256=digest, sources=origins, variantsPerPass=counts))

    for folder in (assets, project / 'ProjectSettings'):
        for path in folder.rglob('*'):
            if path.suffix.lower() not in YAML_SUFFIXES or not path.is_file():
                continue
            with path.open('rb') as handle:
                if handle.read(5) != b'%YAML':
                    continue
            raw = read(path, max_bytes=128 * 1024**2)
            revised = remap_pointers(raw, targets, main_only=True)
            if revised != raw:
                report['referencesRewritten'] += 1
            if path.suffix.lower() == '.anim':
                revised, edits = restore(revised, bindings)
                if edits:
                    report['materialCurves'].append(dict(path=path.relative_to(project).as_posix(), bindings=edits))
            if revised != raw:
                path.write_bytes(revised)
    return report
