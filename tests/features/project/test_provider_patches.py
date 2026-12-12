import json
from pathlib import Path

import pytest

from development.test_managed_metadata import managed_dll
from grea.features.project.source_assembly import assemble_sources
from grea.features.project.third_party_scripts import library_metas
from grea.kernel.io import sha, write_json
from grea.kernel.managed_metadata import inspect_managed
from grea.recovery.providers.assetripper import TARGET_VERSION
from grea.recovery.unity.provider_patches import prepare_provider_patches
from grea.recovery.unity.unity_native import owned
from grea.recovery.unity.unity_project_runtime import add_libraries


@pytest.fixture
def inputs(tmp_path):
    name = 'Provider'
    refs = tmp_path/'kit'
    refs.mkdir()
    dll = refs/(name + '.dll')
    code = b'\x16\x2a'  # ldc.i4.0; ret
    data = managed_dll(name, method_bodies=[
        ('Lookup', bytes.fromhex('0001080e'), code),
        ('Lookup', bytes.fromhex('00010808'), code),
    ])
    dll.write_bytes(data)
    # First independently allocated tiny body begins at raw section offset 0xe00.
    expected = data[:0xe01] + b'\x17' + data[0xe02:]
    method = dict(
        signature=dict(type='Demo.Widget', name='Lookup', blobHex='0001080e'),
        wasm=dict(methodIndex=9, functionIndex=5, moduleSha256='a'*64,
                  body=dict(path='body.bin', sha256=sha(b'\x00\x41\x01\x0b'))),
        semantics='Return one for the string overload.',
        edit=dict(ilOffset=0, beforeHex='16', afterHex='17'),
    )
    (refs/'body.bin').write_bytes(b'\x00\x41\x01\x0b')
    spec = dict(schemaVersion=1, assembly=name, inputSha256=sha(data), outputSha256=sha(expected), methods=[method])
    return spec, dll, expected


def freeze(tmp_path, spec, dll):
    manifest = tmp_path/'kit/patch.json'
    write_json(manifest, spec)
    return [dict(path='kit/patch.json', sha256=sha(manifest.read_bytes()))], {
        'Provider': (dll, sha(dll.read_bytes()), 'target-reference')
    }


def test_deterministic_patch_changes_only_the_selected_overload_and_reuses_meta(tmp_path, inputs):
    spec, dll, expected = inputs
    pins, libraries = freeze(tmp_path, spec, dll)
    first = prepare_provider_patches(tmp_path, pins, libraries)
    assert first == prepare_provider_patches(tmp_path, pins, libraries)
    assert first['Provider'][0] == expected
    assert inspect_managed(first['Provider'][0]) == inspect_managed(dll.read_bytes())

    project = tmp_path/'UnityProject'
    dest = project/'Assets/Plugins/custom.dll'
    dest.parent.mkdir(parents=True)
    dest.write_bytes(dll.read_bytes())
    meta = dest.with_suffix('.dll.meta')
    original_meta = b'fileFormatVersion: 2\nguid: 0123456789abcdef0123456789abcdef\n'
    meta.write_bytes(original_meta)
    [result] = add_libraries(project, libraries, first)
    assert dest.read_bytes() == expected and meta.read_bytes() == original_meta
    assert result['path'] == 'Assets/Plugins/custom.dll'
    assert result['sha256'] == spec['outputSha256']
    assert result['patch']['preservedMetaSha256'] == sha(original_meta)
    assert result['patch']['manifestSha256'] == pins[0]['sha256']
    assert result['patch']['methods'][0]['methodDefToken'] == '0x06000001'
    assert add_libraries(project, libraries, first) == [result]


def test_first_install_uses_the_same_script_guid_and_location_with_a_patch(tmp_path, inputs):
    spec, dll, expected = inputs
    pins, libraries = freeze(tmp_path, spec, dll)
    patched = tmp_path/'patched'
    baseline = tmp_path/'baseline'
    patches = prepare_provider_patches(tmp_path, pins, libraries)
    patched_rows = add_libraries(patched, libraries, patches)
    baseline_rows = add_libraries(baseline, libraries)
    relative = patched_rows[0]['path']
    assert relative == baseline_rows[0]['path']
    assert (patched/relative).read_bytes() == expected
    assert library_metas(patched, patched_rows) == library_metas(baseline, baseline_rows)
    assert (patched/(relative + '.meta')).read_bytes() == (baseline/(relative + '.meta')).read_bytes()


@pytest.mark.parametrize(('change', 'message'), [
    (lambda spec: spec.update(inputSha256='b'*64), 'input DLL hash differs from replay lock'),
    (lambda spec: spec.update(outputSha256='b'*64), 'output DLL hash differs'),
    (lambda spec: spec['methods'][0]['signature'].update(blobHex='00010802'), 'matching signature'),
    (lambda spec: spec['methods'][0]['edit'].update(beforeHex='18'), 'IL span or original bytes differ'),
    (lambda spec: spec['methods'][0]['edit'].update(ilOffset=2), 'IL span or original bytes differ'),
    (lambda spec: spec['methods'][0]['wasm']['body'].update(sha256='b'*64), 'file hash differs: body'),
])
def test_rejects_unmatched_input_evidence_signature_or_edit(tmp_path, inputs, change, message):
    spec, dll, _ = inputs
    change(spec)
    pins, libraries = freeze(tmp_path, spec, dll)
    with pytest.raises(ValueError, match=message):
        prepare_provider_patches(tmp_path, pins, libraries)


def test_rejects_reference_bytes_changed_after_the_replay_lock(tmp_path, inputs):
    spec, dll, _ = inputs
    pins, libraries = freeze(tmp_path, spec, dll)
    dll.write_bytes(dll.read_bytes() + b'\x00')
    with pytest.raises(ValueError, match='input DLL hash differs'):
        prepare_provider_patches(tmp_path, pins, libraries)


def test_source_assembly_publishes_the_patch_and_keeps_the_frozen_parent(tmp_path, inputs, monkeypatch):
    spec, dll, expected = inputs
    pins, _ = freeze(tmp_path, spec, dll)
    parent = tmp_path/'parent'
    relative = 'Assets/Plugins/Provider.dll'
    existing = parent/relative
    existing.parent.mkdir(parents=True)
    existing.write_bytes(dll.read_bytes())
    meta_path = relative + '.meta'
    meta = b'guid: ' + b'1'*32 + b'\n'
    (parent/meta_path).write_bytes(meta)
    # This project needs no source projection, but exercises the real source assembly
    # transaction, replay reference verification, library identity and final manifest.
    write_json(parent/'recovery-manifest.json', dict(
        targetVersion=TARGET_VERSION, source=dict(sha256='resource'),
        files=[dict(path=relative, sha256=sha(dll.read_bytes()), bytes=dll.stat().st_size),
               dict(path=meta_path, sha256=sha(meta), bytes=len(meta))]))
    source_seal, _ = owned(parent)
    request = tmp_path/'request.json'
    write_json(request, dict(schemaVersion=1, providerPatches=pins, project='parent', manifestSha256=source_seal,
                            inputs={}, replay=dict(sha256='replay'), scriptsRoot='Assets/Scripts',
                            providers=['Provider'], replacedRoots=[]))
    replay = dict(binaries=[], inputSha256='lock')
    lock = dict(compilation=dict(references=[dict(path=dll.name, sha256=sha(dll.read_bytes()))]))
    monkeypatch.setattr('grea.features.project.source_assembly.replay_inputs',
                        lambda *_: (tmp_path/'replay', dll.parent, lock, replay, dict(sha256='metadata'), {}, []))
    monkeypatch.setattr('grea.features.project.source_assembly.known_scripts', lambda *_: {})
    monkeypatch.setattr('grea.features.project.source_assembly.scripts_root_of', lambda _, requested: requested)
    monkeypatch.setattr('grea.features.project.source_assembly.quarantined_slots', lambda *_: {})
    monkeypatch.setattr('grea.features.project.source_assembly.definitions', lambda *_: {})
    result = assemble_sources(request, sha(request.read_bytes()), tmp_path/'output')
    assembled = Path(result['project'])
    assert (assembled/relative).read_bytes() == expected
    assert (assembled/meta_path).read_bytes() == meta
    assert owned(assembled)[0] == result['manifestSha256']
    [library] = json.loads(Path(result['evidence']).read_bytes())['libraries']
    assert library['patch']['preservedMetaGuid'] == '1'*32
    assert library['patch']['methods'][0]['wasm'] == spec['methods'][0]['wasm']
    assert owned(parent)[0] == source_seal
