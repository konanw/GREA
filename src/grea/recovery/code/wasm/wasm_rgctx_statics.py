"""Bind shared static reference assignments to the original v29 class context."""
from functools import lru_cache
import struct

from grea.recovery.code.wasm.il2cpp_images import images
from grea.recovery.code.wasm.wasm_record_structures import instructions


def owner_context_reader(image, raw, metadata, registration, resolver):
    """Read an RGCTX entry by assembly, definition token, slot and kind."""
    @lru_cache(maxsize=1)
    def assemblies():
        return list(images(raw, len(metadata['types'])))

    @lru_cache(maxsize=128)
    def module_for(owner):
        owners = [i for i, (_, indices, _, _) in enumerate(assemblies()) if owner in indices]
        if len(owners) != 1:
            raise ValueError('Generic context lacks unique image ownership')
        images_at, _ = struct.unpack_from('<II', raw, 8 + 20 * 8)
        strings, size = struct.unpack_from('<II', raw, 8 + 2 * 8)
        name, = struct.unpack_from('<I', raw, images_at + owners[0] * 40)
        end = raw.find(b'\0', strings + name, strings + min(name + 256, size))
        if name >= size or end < 0:
            raise ValueError('Generic context image name is unbounded')
        expected = raw[strings + name:end + 1]
        found = []
        # v29.1 adds two unresolved-call pointer tables before codeGenModules.
        for at in (52, 60):
            try:
                count, table = image.words(registration + at, 2)
            except ValueError:
                continue  # This optional layout may extend beyond supplied static data.
            if not 0 < count == len(assemblies()) <= 2048 or not table:
                continue
            for module in image.words(table, count):
                address = image.word(module)
                if address and all(image.word(address + i).to_bytes(4, 'little').startswith(expected[i:i+4])
                                   for i in range(0, len(expected), 4)):
                    found.append(module)
        if len(found) != 1:
            raise ValueError('Missing or ambiguous registered code generation module')
        return found[0]

    @lru_cache(maxsize=128)
    def ranges(module):
        count, table, total, entries = image.words(module + 32, 4)
        if not 0 < count <= 1 << 18 or not 0 < total <= 1 << 20 or not table or not entries:
            raise ValueError('Invalid generic context tables')
        rows = image.words(table, count * 3)
        result = {}
        for token, start, length in zip(rows[::3], rows[1::3], rows[2::3]):
            if token in result or start + length > total:
                raise ValueError('Ambiguous or out-of-bounds generic context range')
            result[token] = start, length
        return entries, result

    def read(owner, index, expected='declaring-class', *, method=None):
        module = module_for(owner)
        entries, tokens = ranges(module)
        definition = metadata['types'][owner]
        if method is not None:
            definition = metadata['methods'][method]
            if definition['declaringType'] != owner or expected == 'declaring-class':
                raise ValueError('Generic method context owner or slot use differs')
        token = definition['token']
        start, length = tokens.get(int(token, 16), (0, 0))
        if not 0 <= index < length:
            raise ValueError('Generic class slot outside TypeDef context' if method is None
                             else 'Generic method slot outside MethodDef context')
        kind, data = image.words(entries + (start + index) * 8, 2)
        if expected == 'type-or-method' and method is not None:
            if kind not in (1,3):
                raise ValueError('Generic method context value is neither a type nor a method')
            expected = 'method' if kind==3 else 'type'
        if expected == 'constrained-method':
            if kind != 5 or not data:
                raise ValueError('Generic method slot is not a constrained call')
            registered = image.word(data)
            target = resolver.usage(data+4)
            if target['kind'] not in ('method-definition','generic-method'):
                raise ValueError('Constrained context target is not a method')
            token_kind = 'typeToken' if method is None else 'methodToken'
            return dict(receiver=resolver.registered_type(registered), target=target), dict(
                moduleAddress=module, contextIndex=index, **{token_kind:token}, registeredTypeIndex=registered,
                encodedMethodIndex=target['encoded'], metadataMethodIndex=target['metadataMethodIndex'])
        if expected == 'declaring-class' and (kind != 2 or not data):
            raise ValueError('Generic context slot is not a class')
        if kind != {'declaring-class':2,'class':2,'type':1,'method':3}[expected] or not data:
            raise ValueError('Generic context slot kind differs from its use')
        registered = image.word(data)
        proof = dict(moduleAddress=module, contextIndex=index)
        proof['typeToken' if method is None else 'methodToken'] = token
        if expected == 'method':
            if registered >= resolver.spec_count:
                raise ValueError('Generic context method specification outside table')
            return registered, dict(proof, methodSpecIndex=registered)
        td = resolver.registered_type(registered)
        if expected == 'declaring-class' and td.get('definition', {}).get('typeDefinitionIndex') != owner:
            raise ValueError('Generic context slot belongs to another type')
        return td, dict(proof, registeredTypeIndex=registered)
    return read


def class_lookup_body(source):
    """Match the complete wasm32 RGCTX class load and return its initializer."""
    ops, locals_ = instructions(source, object_abi=True, typed_locals=True)
    if (locals_ or len(ops) < 8 or ops[:6] != [(0x20,0),(0x20,1),(0x41,2),(0x74,),(0x6a,),(0x28,2,0)]
            or ops[6][0] != 0x10 or ops[7:] not in ([(0x0b,)], [(0x0f,), (0x0b,)])):
        raise ValueError('Shared context lookup has additional effects or different indexing')
    return ops[6][1]


def reference_assignment(body, lookup_body, checked_class):
    """Prove MethodInfo.klass.rgctx[index].static_fields[offset] = argument."""
    def code(raw):
        if len(raw) > 256:
            raise ValueError('Shared generic accessor exceeds proof budget')
        ops, _ = instructions(raw, state_constants=True, typed_locals=True, object_abi=True)
        if ops[-2:] == [(0x0f,), (0x0b,)]:
            return ops[:-2]
        return ops[:-1]

    ops = code(body)
    if (len(ops) < 9 or ops[:2] != [(0x20, 1), (0x28, 2, 16)] or ops[2][0] != 0x10
            or ops[3] != (0x28, 2, 96) or ops[4][0] != 0x41 or ops[5][0] != 0x10
            or ops[6:8] != [(0x28, 2, 92), (0x20, 0)] or ops[8][:2] != (0x36, 2)
            or ops[9:] not in ([], ops[:7] + [(0x1a,)])):
        raise ValueError('Shared generic function is not an exact static argument store')
    init, lookup = ops[2][1], ops[5][1]
    review = checked_class(init)
    if not review or review['kind'] != 'class-metadata-init':
        raise ValueError('Shared generic class initialization lacks a reviewed binding')
    raw, source = lookup_body(lookup)
    expected = [(0x20, 0), (0x20, 1), (0x41, 2), (0x74,), (0x6a,), (0x28, 2, 0), (0x10, init)]
    if code(raw) != expected:
        raise ValueError('Generic context lookup has additional effects or different indexing')
    return ops[4][1], ops[8][2], dict(classInitialization=review, classLookup=source)
