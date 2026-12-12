"""Apply reviewed, hash-pinned CIL edits to target-reference assemblies."""
import re

from grea.kernel.io import inside, load, read, sha
from grea.kernel.managed_il import managed_il_ranges
from grea.kernel.managed_metadata import MAX_INPUT, inspect_managed
from grea.recovery.unity.unity_replay_sources import require


def _sha256(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value)


def _object(value, keys, label):
    require(isinstance(value, dict) and value.keys() == set(keys.split()), 'Invalid ' + label)


def _pinned(base, pin):
    _object(pin, 'path sha256', 'provider patch file pin')
    require(_sha256(pin['sha256']), 'Expected provider patch file SHA-256')
    data = read(inside(base, pin['path']), max_bytes=1024**2)
    require(sha(data) == pin['sha256'], 'Provider patch file hash differs: ' + pin['path'])
    return data


def _hex(value):
    require(isinstance(value, str) and re.fullmatch('(?:[a-f0-9]{2})+', value), 'Expected lowercase CIL hex bytes')
    return bytes.fromhex(value)


def _edits(spec, base):
    methods = spec['methods']
    require(isinstance(methods, list) and methods, 'At least one provider method edit is required')
    edits = {}
    for method in methods:
        _object(method, 'signature wasm semantics edit', 'provider method edit')
        signature, wasm, edit = (method[key] for key in ('signature', 'wasm', 'edit'))
        _object(signature, 'type name blobHex', 'provider method signature')
        _object(wasm, 'methodIndex functionIndex moduleSha256 body', 'WASM method evidence')
        _object(edit, 'ilOffset beforeHex afterHex', 'CIL edit')
        require(all(isinstance(signature[k], str) and signature[k] for k in ('type', 'name')),
                'Expected provider method owner and name')
        require(_sha256(wasm['moduleSha256'])
                and all(type(wasm[k]) is int and wasm[k] >= 0 for k in ('methodIndex', 'functionIndex')),
                'Expected WASM method and function indices and module SHA-256')
        require(_pinned(base, wasm['body']), 'Expected nonempty WASM body evidence')
        require(isinstance(method['semantics'], str) and method['semantics'].strip(), 'Expected reviewed method semantics')
        key = (signature['type'], signature['name'], _hex(signature['blobHex']))
        offset, before, after = edit['ilOffset'], _hex(edit['beforeHex']), _hex(edit['afterHex'])
        require(key not in edits, 'Duplicate provider method signature: ' + signature['name'])
        require(type(offset) is int and offset >= 0 and len(before) == len(after) and before != after,
                'Provider edits require a nonnegative IL offset and distinct equal-length byte sequences')
        edits[key] = (method, offset, before, after)
    return edits


def apply_provider_patch(name, data, spec, base):
    """Return patched bytes and scope evidence after validating the entire edit."""
    _object(spec, 'schemaVersion assembly inputSha256 outputSha256 methods', 'provider patch manifest')
    require(type(spec['schemaVersion']) is int and spec['schemaVersion'] == 1 and spec['assembly'] == name,
            'Provider patch version or assembly differs')
    require(_sha256(spec['inputSha256']) and sha(data) == spec['inputSha256'], 'Provider input DLL hash differs: ' + name)
    require(_sha256(spec['outputSha256']), 'Expected provider output DLL SHA-256')
    require(inspect_managed(data)['name'] == name, 'Provider DLL assembly name differs: ' + name)
    edits = _edits(spec, base)
    ranges = managed_il_ranges(data, edits)
    patched = bytearray(data)
    scope = []
    for key, (method, offset, before, after) in edits.items():
        token, code, length = ranges[key]
        start = code + offset
        require(offset + len(before) <= length and data[start:start + len(before)] == before,
                'Provider IL span or original bytes differ: ' + '::'.join(key[:2]))
        patched[start:start + len(after)] = after
        scope.append(dict(signature=method['signature'], wasm=method['wasm'], semantics=method['semantics'],
                          methodDefToken=f'0x{token:08x}', ilOffset=offset, byteCount=len(after),
                          beforeSha256=sha(before), afterSha256=sha(after)))
    require(sha(patched) == spec['outputSha256'], 'Provider output DLL hash differs: ' + name)
    return bytes(patched), dict(inputSha256=spec['inputSha256'], outputSha256=spec['outputSha256'], methods=scope)


def prepare_provider_patches(base, pins, binaries):
    """Bind each manifest and source-body file before staging any project files."""
    require(isinstance(pins, list), 'Provider patches must be a list of manifest pins')
    patches = {}
    for pin in pins:
        spec = load(_pinned(base, pin))
        name = spec.get('assembly') if isinstance(spec, dict) else None
        require(isinstance(name, str) and name not in patches and name in binaries
                and binaries[name][2] == 'target-reference', 'Patch must name a distinct pinned target-reference DLL')
        source, digest, _ = binaries[name]
        require(spec.get('inputSha256') == digest, 'Provider input DLL hash differs from replay lock: ' + name)
        manifest = inside(base, pin['path'])
        output, scope = apply_provider_patch(name, read(source, max_bytes=MAX_INPUT), spec, manifest.parent)
        patches[name] = (output, dict(scope, manifestSha256=pin['sha256']))
    return patches
