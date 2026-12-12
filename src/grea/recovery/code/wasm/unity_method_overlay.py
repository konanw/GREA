"""Source evidence and proofs that bind reviewed C# method translations to Unity scripts.

Writing the overlay into a project is the code use case
``grea.features.code.overlay_apply``; this module only reads. The manifest pins a dump, ordered WASM segments, each method's native table
slot and body hash, the old script and GUID, and the reviewed replacement.
Existing scripts retain their metadata. Optional pinned runtime support and
license files are additive. Prefabs and source modules are never written.
An identical overlay may resume after interruption; a superseded overlay
must not be reapplied over later code changes.
"""
import hashlib
import json
import math
import struct
from pathlib import Path
import re

from grea.recovery.unity.unity_visual_repair import write_owned
from grea.recovery.code.wasm.wasm_code_semantics import _sleb
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29, _scan_wasm, _u32


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, expected):
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError(f'Input fingerprint mismatch: {path}')
    return data


def decode_dump(data):
    """Normalize dump text for line-based parsers after verifying the source bytes."""
    return data.decode('utf-8-sig').replace('\r\n', '\n')


def validate_reviewed_corrections(base, records, scripts):
    """Keep explicit translation review evidence pinned through final application."""
    if not isinstance(records, list) or len(records) > 256:
        raise ValueError('Invalid reviewed correction scope')
    owners = set()
    for record in records:
        owner = (record['type'], record['typeIndex'])
        rows = [s for s in scripts if (s['type'], s['typeIndex']) == owner]
        ids = record['methodIds']
        known = {m['metadataMethodIndex'] for row in rows for m in row['methods']}
        if (owner in owners or not rows or not isinstance(ids, list) or not ids
                or any(type(i) is not int or i not in known for i in ids)
                or len(ids) != len(set(ids)) or not isinstance(record['reason'], str)
                or not record['reason'].strip()
                or any(row['after'] != record['correctedSource']['sha256'] for row in rows)):
            raise ValueError('Reviewed correction no longer matches selected script methods')
        owners.add(owner)
        evidence = record['evidence']
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 64:
            raise ValueError('Reviewed correction requires pinned evidence')
        for pin in [record['historicalSource'], record['correctedSource'], *evidence]:
            pinned(base / pin['path'], pin['sha256'])


def function_table(raw):
    """Read active table-zero segments with constant offsets. Later entries win."""
    table = {}
    pos = 8
    while pos < len(raw):
        section = raw[pos]
        size, start = _u32(raw, pos + 1, len(raw))
        pos = start + size
        if pos > len(raw):
            raise ValueError('Truncated WASM section')
        if section != 9:
            continue
        count, cursor = _u32(raw, start, pos)
        for _ in range(count):
            flags, cursor = _u32(raw, cursor, pos)
            if flags != 0 or cursor >= pos or raw[cursor] != 0x41:
                raise ValueError('Unsupported WASM element expression')
            offset, cursor = _sleb(raw, cursor + 1, 5)
            if cursor >= pos or raw[cursor] != 0x0b or not 0 <= offset <= 0x7fffffff:
                raise ValueError('Unsupported WASM table offset')
            length, cursor = _u32(raw, cursor + 1, pos)
            for slot in range(offset, offset + length):
                table[slot], cursor = _u32(raw, cursor, pos)
        if cursor != pos:
            raise ValueError('Invalid WASM element section length')
    return table


def owner_names(types, indices):
    """Join nested TypeDefs through their declaring IL2CPP type, not a guessed namespace."""
    by_value = {row['byvalTypeIndex']: row for row in types}
    result = {}
    for index in indices:
        if type(index) is not int or not 0 <= index < len(types):
            raise ValueError('Invalid IL2CPP type index')
        row = types[index]
        chain = []
        seen = set()
        while True:
            if row['index'] in seen:
                raise ValueError('Cycle in IL2CPP declaring types')
            seen.add(row['index'])
            chain.append(row['name'])
            declaring = row['declaringIl2CppTypeIndex']
            if declaring == -1:
                break
            if declaring not in by_value:
                raise ValueError('Unknown IL2CPP declaring type')
            row = by_value[declaring]
        result[index] = (row['namespace'], '.'.join(reversed(chain)))
    return result


def metadata_display_name(value):
    """Normalize named generic parameters to CLR arity, preserving compiler names."""
    def generic(match):
        parameters = [part.strip() for part in match[2].split(',')]
        if not all(re.fullmatch(r'[A-Za-z_]\w*', part) for part in parameters):
            raise ValueError('Unsupported generic declaration parameters: '+value)
        return match[1] + '`' + str(len(parameters))
    return re.sub(r'([A-Za-z_]\w*)<([^<>]+)>', generic, value.strip())


def declaration_method_name(signature):
    head = signature.partition('(')[0].strip()
    depth=0;start=len(head)
    for at in range(len(head)-1,-1,-1):
        char=head[at]
        if char=='>':depth+=1
        elif char=='<':depth-=1
        elif char.isspace() and depth==0:break
        start=at
    token=head[start:]
    # Generic arguments on an explicit interface qualifier belong to the name.
    if not token.endswith('>'):return token
    normalized=metadata_display_name(token)
    return re.sub(r'`[0-9]+$', '', normalized)


def declarations(dump, selected):
    rows = {}
    owners = {}
    for block in re.split(r'^// Namespace: ', dump, flags=re.M)[1:]:
        namespace, _, body = block.partition('\n')
        cls = re.search(r'^.*?\b(?:class|struct|interface|enum) (.+?)\s*(?:// TypeDefIndex: (\d+))\s*$', body, re.M)
        if cls is None:
            continue
        index = int(cls[2])
        if index not in selected:
            continue
        outer_namespace, display_name = selected[index]
        dump_name=metadata_display_name(cls[1].split(' : ',1)[0])
        # IL2CPP dump moves inherited generic parameters onto nested display types.
        same_name=re.sub(r'`[0-9]+','',dump_name)==re.sub(r'`[0-9]+','',display_name)
        same_arity=sum(map(int,re.findall(r'`([0-9]+)',dump_name)))==sum(map(int,re.findall(r'`([0-9]+)',display_name)))
        if not (same_name and same_arity) or namespace.strip() not in (outer_namespace, '' if '.' in display_name else outer_namespace):
            raise ValueError(f'Dump type disagrees with metadata: {cls[1]}')
        name = '.'.join(filter(None, (outer_namespace, display_name)))
        owners[name, int(cls[2])] = {
            int(offset, 16): (kind,field) for kind, field, offset in
            re.findall(r'^\s*(?:public|private|protected|internal) (?:readonly )?(bool|int|uint|float|Vector2|Color) (\w+); // 0x([0-9a-fA-F]+)',body,re.M)
        }
        for kind, prop, offset in re.findall(
                r'^\s*private (?:readonly )?(bool|int|uint|float|Vector2|Color) <(\w+)>k__BackingField; // 0x([0-9a-fA-F]+)', body, re.M):
            owners[name, index][int(offset, 16)] = (kind, 'recoveredBacking_' + prop)
        signatures = re.findall(r'// RVA: (0x[\dA-Fa-f]+|-1)[^\n]*\n\s*([^\n]+)', body)
        for ordinal, (slot, signature) in enumerate(signatures):
            if slot != '-1':
                key = (name, int(cls[2]), signature.strip())
                if key in rows:
                    raise ValueError(f'Duplicate method declaration: {key}')
                rows[key] = int(slot, 16), ordinal
    return rows, owners


def _access(body, cursor, opcode):
    if body[cursor:cursor+2] != bytes((opcode, 0)):
        raise ValueError('Expected byte field access with natural alignment')
    return _u32(body, cursor+2, len(body))


def lift_bool_accessor(body, fields, signature):
    """Translate a complete IL2CPP instance bool accessor, rejecting extra instructions."""
    def field(offset):
        if offset not in fields:
            raise ValueError(f'Unknown bool field at byte offset {offset}')
        return fields[offset]

    getter = bytes.fromhex('002000')
    setter = bytes.fromhex('0020002001')
    conditional = bytes.fromhex('0020012000')
    if body.startswith(getter) and re.search(r'\bbool get_\w+\(\)',signature) and 'static ' not in signature:
        offset, end = _access(body, len(getter), 0x2d)
        if body[end:] in (b'\x0b', b'\x0f\x0b'):
            return f'return {field(offset)};'
    is_setter = re.search(r'\bvoid set_\w+\(bool \w+\)',signature) and 'static ' not in signature
    if body.startswith(setter) and is_setter:
        offset, end = _access(body, len(setter), 0x3a)
        if body[end:] == b'\x0b':
            return f'{field(offset)}=value;'
    if body.startswith(conditional) and is_setter:
        offset, end = _access(body, len(conditional), 0x2d)
        branch = bytes.fromhex('47044020004101')
        if body[end:end+len(branch)] == branch:
            dirty, end = _access(body, end+len(branch), 0x3a)
            if body[end:end+4] == bytes.fromhex('20002001'):
                written, end = _access(body, end+4, 0x3a)
                if written==offset and dirty!=offset and body[end:] == b'\x0b\x0b':
                    return f'if(value!={field(offset)}){{{field(dirty)}=true;{field(offset)}=value;}}'
    raise ValueError('Unsupported bool accessor body or signature')


def lift_numeric_accessor(body, fields, signature):
    """Lift complete int32/uint32/float32 properties and signed mirrored stores."""
    if 'static ' in signature or not body.startswith(bytes.fromhex('002000')):
        raise ValueError('Expected an instance numeric accessor')
    getter = re.search(r'\b(int|uint|float) get_\w+\(\)', signature)
    setter = re.search(r'\bvoid set_\w+\((int|uint|float) value\)', signature)
    if not getter and not setter:
        raise ValueError('Unsupported numeric signature')
    kind = (getter or setter)[1]

    def access(cursor, opcode, expected):
        if body[cursor:cursor+2] != bytes((opcode, 2)):
            raise ValueError('Unsupported numeric field instruction or alignment')
        offset, cursor = _u32(body, cursor+2, len(body))
        target = fields.get(offset)
        if not target or target[0] != expected:
            raise ValueError(f'No matching {expected} field at offset {offset}')
        return target[1], cursor

    if getter:
        field, cursor = access(3, 0x2a if kind == 'float' else 0x28, kind)
        if body[cursor:] in (b'\x0b', b'\x0f\x0b'):
            return f'return {field};'
    elif body[3:5] == b'\x20\x01':
        field, cursor = access(5, 0x38 if kind == 'float' else 0x36, kind)
        if body[cursor:] == b'\x0b':
            return f'{field}=value;'
        mirror = bytes.fromhex('20002001b2')
        if kind == 'int' and body[cursor:cursor+len(mirror)] == mirror:
            second, cursor = access(cursor+len(mirror), 0x38, 'float')
            if body[cursor:] == b'\x0b':
                return f'{field}=value;{second}=value;'
    raise ValueError('Unsupported numeric accessor instructions')


def lift_uint_state(body, fields, signature):
    """Exact wrapping increment or equality against one declared uint field."""
    if 'static ' in signature:
        raise ValueError('Expected an instance uint state method')
    increment = re.fullmatch(r'[^()]*\bvoid\s+[A-Za-z_]\w*\(\)\s*\{\s*\}', signature)
    compare = re.fullmatch(r'[^()]*\bbool\s+[A-Za-z_]\w*\(uint (@?[A-Za-z_]\w*)\)\s*\{\s*\}', signature)
    prefix = bytes.fromhex('00200020002802') if increment else bytes.fromhex('0020002802')
    if not (increment or compare) or not body.startswith(prefix):
        raise ValueError('Unsupported uint state method')
    offset, cursor = _u32(body, len(prefix), len(body))
    field = fields.get(offset)
    if not field or field[0] != 'uint':
        raise ValueError('Expected an exact uint source field')
    if increment:
        if body[cursor:cursor+4] != bytes.fromhex('41016a36') or body[cursor+4:cursor+5] != b'\x02':
            raise ValueError('Expected increment by one and aligned store')
        target, cursor = _u32(body, cursor+5, len(body))
        if target == offset and body[cursor:] == b'\x0b':
            return f'unchecked {{ {field[1]}++; }}'
    elif body[cursor:] in (bytes.fromhex('2001460b'), bytes.fromhex('2001460f0b')):
        return f'return {field[1]}=={compare[1]};'
    raise ValueError('Unexpected uint state instructions')


def lift_struct_getter(body, fields, signature):
    """Match an entire IL2CPP hidden-return copy of one Vector2 or Color field."""
    match = re.search(r'\b(Vector2|Color) get_\w+\(\)', signature)
    if not match or 'static ' in signature or not body.startswith(bytes.fromhex('01017e')):
        raise ValueError('Expected a struct getter with one i64 temporary')
    words = 2 if match[1] == 'Vector2' else 4
    cursor = 3
    def consume(hex_bytes):
        nonlocal cursor
        instruction = bytes.fromhex(hex_bytes)
        if not body.startswith(instruction, cursor):
            raise ValueError('Unexpected struct copy instruction')
        cursor += len(instruction)

    base = None
    for pair in range(0, words, 2):
        for word in (pair, pair + 1):
            consume('20012802')  # load from this
            offset, cursor = _u32(body, cursor, len(body))
            if base is None:
                base = offset
            if offset != base + word * 4:
                raise ValueError('Noncontiguous source field')
            consume('ad')
        consume('422086842103')  # pack both words into the i64 temporary
        for word in (pair, pair + 1):
            consume('20002003' if word == pair else '20002003422088')
            consume('a73602')
            offset, cursor = _u32(body, cursor, len(body))
            if offset != word * 4:
                raise ValueError('Unexpected return buffer offset')
    field = fields.get(base)
    if body[cursor:] != b'\x0b' or not field or field[0] != match[1]:
        raise ValueError('Struct copy must exactly match the declared field')
    return f'return {field[1]};'


def lift_float_expression(body, fields, signature):
    """Lift side-effect-free f32 expressions using only named float arguments."""
    declaration = re.search(r'\bstatic float \w+\(([^()]*)\)', signature)
    if not declaration or not body.startswith(b'\x00') or len(body) > 256:
        raise ValueError('Expected a small static float expression without locals')
    parameters = []
    for arg in declaration[1].split(',') if declaration[1] else ():
        match = re.fullmatch(r'float ([@a-zA-Z_]\w*)(?: = -?\d+(?:\.\d+)?)?', arg.strip())
        if not match:
            raise ValueError('Expected a named float argument')
        parameters.append(match[1])
    stack = []
    cursor = 1
    operations = {0x92: '+', 0x93: '-', 0x94: '*', 0x95: '/'}
    while cursor < len(body):
        op = body[cursor]
        cursor += 1
        if op == 0x20:
            index, cursor = _u32(body, cursor, len(body))
            if index >= len(parameters):
                raise ValueError('Float expression reads an unknown local')
            stack.append(parameters[index])
        elif op == 0x43 and cursor + 4 <= len(body):
            value = struct.unpack_from('<f', body, cursor)[0]
            if not math.isfinite(value):
                raise ValueError('Unsupported float literal')
            stack.append(format(value, '.9g') + 'f')
            cursor += 4
        elif op == 0x8c and stack:
            operand = stack.pop()
            if operand.startswith('-'):
                operand = f'({operand})'
            stack.append(f'(-{operand})')
        elif op in operations and len(stack) >= 2:
            right = stack.pop()
            left = stack.pop()
            stack.append(f'({left} {operations[op]} {right})')
        elif ((op == 0x0b and cursor == len(body))
              or (op == 0x0f and body[cursor:] == b'\x0b')) and len(stack) == 1:
            return f'return {stack[0]};'
        else:
            raise ValueError('Unsupported float expression instruction or stack')
    raise ValueError('Missing float expression return')


def lift_void_noop(body, _fields, signature):
    """Recognize a complete empty WASM body with no locals or side effects."""
    declaration = re.fullmatch(r'[^()]*\bvoid\s+[A-Za-z_]\w*\(([^()]*)\)\s*\{\s*\}', signature)
    if (not declaration or re.search(r'\bout\s+', declaration[1])
            or not re.fullmatch(rb'\x00\x01*\x0b', body)):
        raise ValueError('Expected a complete empty void method')
    return 'return;'


def lift_integer_constant(body, _fields, signature):
    """Lift only a complete side-effect-free i32 constant return.

    Enum, reference, out-parameter and floating-point returns are deliberately
    excluded: a scalar WASM value alone does not establish their C# meaning.
    """
    declaration = re.fullmatch(r'[^()]*\b(bool|int|uint)\s+[A-Za-z_]\w*\(([^()]*)\)\s*\{\s*\}', signature)
    if (not declaration or re.search(r'\bout\s+', declaration[2])
            or not body.startswith(b'\x00\x41')):
        raise ValueError('Expected a complete primitive i32 constant return')
    value, cursor = _sleb(body, 2, 5)
    if not -(2**31) <= value < 2**31 or body[cursor:] not in (b'\x0b', b'\x0f\x0b'):
        raise ValueError('Invalid i32 constant body or trailing instructions')
    kind = declaration[1]
    if kind == 'bool':
        if value not in (0, 1):
            raise ValueError('Boolean constant must be zero or one')
        literal = 'true' if value else 'false'
    elif kind == 'uint':
        literal = str(value & 0xffffffff) + 'u'
    else:
        literal = str(value)
    return 'return ' + literal + ';'


def lift_null_reference(body, _fields, signature):
    """Only the two unambiguous reference return forms; never infer a struct."""
    match = re.fullmatch(r'[^()]*\b(string|byte\[\])\s+[A-Za-z_]\w*\(([^()]*)\)\s*\{\s*\}', signature)
    if not match or re.search(r'\bout\s+', match[2]) or body not in (b'\x00\x41\x00\x0b', b'\x00\x41\x00\x0f\x0b'):
        raise ValueError('Expected a complete null string or byte-array return')
    return 'return null;'


def lift_out_defaults(body, _fields, signature):
    """Exact ordered stores to every out-int argument, then void/bool return."""
    match = re.fullmatch(r'([^()]*)\b(void|bool)\s+[A-Za-z_]\w*\(([^()]*)\)\s*\{\s*\}', signature)
    if not match or not body.startswith(b'\x00'):
        raise ValueError('Expected an out-int default method')
    parameters = [re.fullmatch(r'out int (@?[A-Za-z_]\w*)', p.strip()) for p in match[3].split(',')]
    if not parameters or any(p is None for p in parameters):
        raise ValueError('Every parameter must be an out int')
    first = 0 if re.search(r'\bstatic\b', match[1]) else 1
    cursor = 1
    names = []
    for ordinal, parameter in enumerate(parameters):
        if cursor >= len(body) or body[cursor] != 0x20:
            raise ValueError('Missing out argument store')
        index, cursor = _u32(body, cursor+1, len(body))
        if index != first+ordinal or body[cursor:cursor+5] != b'\x41\x00\x36\x02\x00':
            raise ValueError('Out stores must be ordered, aligned i32 zero writes')
        cursor += 5
        names.append(parameter[1])
    if len(set(names)) != len(names):
        raise ValueError('Duplicate out parameter')
    tail = body[cursor:]
    if match[2] == 'void' and tail in (b'\x0b', b'\x0f\x0b'):
        result = ''
    elif match[2] == 'bool' and tail in (b'\x41\x00\x0b', b'\x41\x00\x0f\x0b', b'\x41\x01\x0b', b'\x41\x01\x0f\x0b'):
        result = 'return ' + ('true' if tail[1] else 'false') + ';'
    else:
        raise ValueError('Unexpected out default return or trailing instructions')
    return ''.join(name+'=0;' for name in names)+result


def translate_method(method, row, metadata, declared, fields, functions, replacement):
    owner = method.get('type', row['type']), method.get('typeIndex', row['typeIndex'])
    method_index = method['metadataMethodIndex']
    if not (0 <= owner[1] < len(metadata['types']) and 0 <= method_index < len(metadata['methods'])):
        raise ValueError('Invalid IL2CPP type or method index')
    type_row = metadata['types'][owner[1]]
    method_row = metadata['methods'][method_index]
    full_name = metadata['qualifiedNames'][owner[1]]
    method_name = declaration_method_name(method['signature'])
    ordinal = method_index - type_row['methodStart']
    generic_instance = metadata.get('selectedGenericInstances', {}).get((owner[1], ordinal))
    if method.get('genericInstance') != generic_instance or generic_instance is not None and 'lift' in method:
        raise ValueError('Generic instance identity differs or requests an unsafe field lift')
    if (owner[0] != full_name or method_row['token'] != method['token']
            or method_row['name'] != method_name or method_row['declaringType'] != owner[1]
            or not 0 <= ordinal < type_row['methodCount']):
        raise ValueError(f'Metadata owner or method identity mismatch: {method_name}')
    slot, dump_ordinal = declared.get((*owner, method['signature']), (None, None))
    if ordinal != dump_ordinal:
        raise ValueError(f'Method overload mismatch: {method_name}')
    body, raw, module_hash = functions.get(slot, (None, None, None))
    if (slot != method['slot'] or not body or body['sha256'] != method['sha256']
            or module_hash != method['segmentSha256'] or body['functionIndex'] != method['functionIndex']):
        raise ValueError(f'Method declaration or body mismatch: {method_name}')
    if 'lift' not in method:
        return replacement
    if method['lift'] not in ('bool-accessor','numeric-accessor','uint-state','struct-getter','float-expression','void-noop','integer-constant','null-reference','out-int-defaults'):
        raise ValueError(f'Unsupported method lift: {method["lift"]}')
    token = f'/*wasm:{method_index}*/'.encode()
    if replacement.count(token) != 1:
        raise ValueError(f'Expected exactly one translation token for {method_name}')
    start = body['offset']
    code = raw[start:start + body['bytes']]
    if method['lift'] == 'integer-constant':
        if body['typeSignature']['results'] != [0x7f]:
            raise ValueError('Constant lift requires an i32-returning WASM function')
        lifted = lift_integer_constant(code, fields[owner], method['signature'])
    elif method['lift'] in ('null-reference', 'out-int-defaults'):
        results = [] if re.search(r'\bvoid\s+', method['signature']) else [0x7f]
        if body['typeSignature']['results'] != results:
            raise ValueError('Default method WASM return type differs')
        lift = lift_null_reference if method['lift'] == 'null-reference' else lift_out_defaults
        lifted = lift(code, fields[owner], method['signature'])
    elif method['lift'] == 'void-noop':
        lifted = lift_void_noop(code, fields[owner], method['signature'])
    elif method['lift'] == 'numeric-accessor':
        lifted = lift_numeric_accessor(code, fields[owner], method['signature'])
    elif method['lift'] == 'uint-state':
        results = [] if re.search(r'\bvoid\s+', method['signature']) else [0x7f]
        if body['typeSignature']['results'] != results:
            raise ValueError('Uint state WASM return type differs')
        lifted = lift_uint_state(code, fields[owner], method['signature'])
    elif method['lift'] == 'float-expression':
        lifted = lift_float_expression(code, fields[owner], method['signature'])
    elif method['lift'] == 'struct-getter':
        lifted = lift_struct_getter(code, fields[owner], method['signature'])
    else:
        bool_fields = {k:name for k,(kind,name) in fields[owner].items() if kind=='bool'}
        lifted = lift_bool_accessor(code, bool_fields, method['signature'])
    return replacement.replace(token, lifted.encode())


def source_declarations(metadata, dump, spec, indices):
    selected = owner_names(metadata['types'], indices)
    metadata['qualifiedNames'] = {index: '.'.join(filter(None, pieces)) for index, pieces in selected.items()}
    declared, fields = declarations(dump, selected)
    from grea.recovery.code.wasm.generic_instantiations import bind
    declared.update(bind(dump, metadata, selected, spec.get('genericInstances', [])))
    metadata['selectedGenericInstances'] = {
        (r['typeIndex'], r['methodOrdinal']): r['instance'] for r in spec.get('genericInstances', [])}
    return declared, fields


def source_evidence(base, spec, indices, *, review_slots=None):
    if not spec['segments']:
        raise ValueError('Expected an ordered WASM segment list')
    metadata = _metadata_v29(pinned(base / spec['metadata']['path'],spec['metadata']['sha256']))
    dump = decode_dump(pinned(base / spec['dump']['path'], spec['dump']['sha256']))
    declared, fields = source_declarations(metadata, dump, spec, indices)
    functions = {}
    for segment in spec['segments']:
        raw = pinned(base / segment['path'], segment['sha256'])
        bodies, _, _ = _scan_wasm(raw)
        by_index = {body['functionIndex']: body for body in bodies}
        for slot, index in function_table(raw).items():
            body = by_index.get(index)
            functions[slot] = (body, raw, segment['sha256'])
            if review_slots is not None and slot in review_slots and body is not None:
                review_slots[slot].append((body, segment['sha256']))
    return metadata, declared, fields, functions


def _exclude_overlays(spec, records, paths):
    """Subtract matching method identities only within the selected source scope."""
    by_index = {r['metadataMethodIndex']: r for r in records}
    selected_types = {r['typeIndex'] for r in spec['types']}
    excluded = set()
    pins = [seg['sha256'] for seg in spec['segments']]
    for path in paths:
        overlay = json.loads(Path(path).read_text())
        if (overlay['metadata']['sha256'] != spec['metadata']['sha256']
                or overlay['dump']['sha256'] != spec['dump']['sha256']
                or [s['sha256'] for s in overlay['segments']] != pins):
            raise ValueError(f'Prior overlay belongs to different source inputs: {path}')
        for script in overlay['scripts']:
            for method in script['methods']:
                owner = method.get('typeIndex', script['typeIndex'])
                index = method['metadataMethodIndex']
                if owner not in selected_types and index not in by_index:
                    continue
                record = by_index.get(index)
                if (not record or record['typeIndex'] != owner
                        or record['type'] != method.get('type', script['type'])
                        or record.get('genericInstance') != method.get('genericInstance')
                        or any(record.get(k) != method[k] for k in (
                            'token','signature','slot','segmentSha256','functionIndex','sha256'))):
                    raise ValueError(f'Prior overlay method identity differs: {path} / {index}')
                excluded.add(index)
    return [r for r in records if r['metadataMethodIndex'] not in excluded]


def inventory(manifest, output, *, exclude_overlays=(), include_body_bytes=False):
    """Inventory all methods of selected TypeDefs without writing candidate scripts."""
    path = Path(manifest).resolve()
    spec = json.loads(path.read_text())
    requested = spec['types']
    indices = {row['typeIndex'] for row in requested}
    if not indices or len(indices) != len(requested):
        raise ValueError('Expected a nonempty, distinct list of TypeDefs')
    metadata, declared, fields, functions = source_evidence(path.parent, spec, indices)
    # Dump declarations can omit `where` clauses even for ordinary Unity Object
    # constraints. Keep the original metadata contract also for unresolved bodies.
    from grea.recovery.code.wasm.generic_declarations import type_parameters, method_parameters
    raw_metadata = None
    generic_instances = {(r['typeIndex'], r['methodOrdinal']): r['instance'] for r in spec.get('genericInstances', [])}
    by_ordinal = {(index, ordinal): (signature, slot) for (_, index, signature), (slot, ordinal) in declared.items()}
    records = []
    for selection in requested:
        index = selection['typeIndex']
        owner = metadata['qualifiedNames'][index], index
        if selection['type'] != owner[0]:
            raise ValueError(f'Selected type disagrees with metadata: {owner}')
        row = metadata['types'][index]
        owner_parameters = None
        for ordinal in range(row['methodCount']):
            mi = row['methodStart'] + ordinal
            method = metadata['methods'][mi]
            record = dict(type=owner[0], typeIndex=index, name=method['name'], token=method['token'],
                          metadataMethodIndex=mi, status='unresolved',
                          methodFlags=method['flags'], implementationFlags=method['implementationFlags'],
                          abstract=bool(method['flags'] & 0x400),
                          external=bool(method['flags'] & 0x2000 or method['implementationFlags'] & 0x1000
                                        or method['implementationFlags'] & 3 == 3),
                          genericDeclaration=method['genericContainerIndex'] >= 0 or row['genericContainerIndex'] >= 0)
            records.append(record)
            if record['genericDeclaration']:
                if raw_metadata is None:
                    raw_metadata = pinned(path.parent / spec['metadata']['path'], spec['metadata']['sha256'])
                if owner_parameters is None:
                    owner_parameters = type_parameters(raw_metadata, row)
                record['genericContract'] = dict(
                    typeParameters=owner_parameters,
                    methodParameters=method_parameters(raw_metadata, method))
            slot_row = by_ordinal.get((index, ordinal))
            if slot_row is None:
                record['reason'] = 'no-addressed-declaration'
                continue
            signature, slot = slot_row
            if method['declaringType'] != index or declaration_method_name(signature) != method['name']:
                raise ValueError(f'Method ordinal disagrees with metadata: {owner} / {mi}')
            record.update(signature=signature, slot=slot)
            if (index, ordinal) in generic_instances:
                record['genericInstance'] = generic_instances[index, ordinal]
            body, raw, module_hash = functions.get(slot, (None, None, None))
            if not body:
                record['reason'] = 'no-local-body-at-slot'
                continue
            record.update(status='needs-review', segmentSha256=module_hash, functionIndex=body['functionIndex'],
                          sha256=body['sha256'])
            # Shared layouts/rgctx depend on type arguments; ordinary field lifts
            # cannot be reused just because one instantiated body happens to match.
            if 'genericInstance' in record:
                continue
            code = raw[body['offset']:body['offset']+body['bytes']]
            owner_fields = fields[owner]
            bool_fields = {offset:name for offset,(kind,name) in owner_fields.items() if kind=='bool'}
            candidates = [('integer-constant', lift_integer_constant, owner_fields), ('null-reference', lift_null_reference, owner_fields), ('out-int-defaults', lift_out_defaults, owner_fields), ('void-noop', lift_void_noop, owner_fields), ('float-expression', lift_float_expression, owner_fields)]
            candidates.append(('uint-state', lift_uint_state, owner_fields))
            if method['name'].startswith(('get_', 'set_')):
                candidates.extend([('bool-accessor',lift_bool_accessor,bool_fields),
                                       ('numeric-accessor',lift_numeric_accessor,owner_fields),
                                       ('struct-getter',lift_struct_getter,owner_fields)])
            for kind, lift, layout in candidates:
                if kind in ('integer-constant', 'null-reference') and body['typeSignature']['results'] != [0x7f]:
                    continue
                if kind in ('out-int-defaults', 'uint-state') and body['typeSignature']['results'] != ([] if re.search(r'\bvoid\s+', signature) else [0x7f]):
                    continue
                try:
                    expression = lift(code, layout, signature)
                except ValueError:
                    continue
                record.update(status='automatic', lift=kind, source=expression)
                break
    selected_count = len(records)
    if exclude_overlays:
        records = _exclude_overlays(spec, records, exclude_overlays)
    if include_body_bytes:
        for record in records:
            if 'sha256' not in record:
                continue
            body, raw, _ = functions[record['slot']]
            offset = body['offset']
            code = raw[offset:offset + body['bytes']]
            if digest(code) != record['sha256']:
                raise ValueError(f"WASM body hash mismatch at slot {record['slot']}")
            record.update(bodyOffset=offset, bodyHex=code.hex())
    report = dict(metadataSha256=spec['metadata']['sha256'], dumpSha256=spec['dump']['sha256'],
                  segmentHashes=[s['sha256'] for s in spec['segments']], methods=records)
    if exclude_overlays:
        report.update(selectedMethods=selected_count, excludedMethods=selected_count-len(records))
    write_owned(Path(output), json.dumps(report, indent=2, ensure_ascii=False).encode())
    return dict(methods=len(records), automatic=sum(r['status']=='automatic' for r in records),
                unresolved=sum(r['status']=='unresolved' for r in records), output=str(output))


def native_signature(script, method, *, normalize_generics=False):
    """Preserve dump parameter types and by-reference direction for Editor readback."""
    signature = method['signature']
    match = re.fullmatch(r'([^()]+)\((.*)\)\s*(?:\{\s*\}|;)', signature)
    if not match:
        raise ValueError(f'Unsupported native method signature: {signature}')
    text = match[1].strip()
    depth = 0
    split = None
    for index in range(len(text)-1, -1, -1):
        if text[index] == '>':
            depth += 1
        elif text[index] == '<':
            depth -= 1
        elif text[index].isspace() and depth == 0:
            split = index
            break
    head = [text[:split].strip(), text[split+1:]] if split is not None else [text]
    if len(head) != 2:
        raise ValueError(f'Missing return type or method name: {signature}')
    modifiers_and_return, name = head
    result = re.sub(r'^(?:(?:public|private|internal|protected|static|abstract|new|virtual|override|sealed|extern|unsafe)\s+)+', '', modifiers_and_return)
    result = re.sub(r'\s+', '', result)
    params = []
    current = []
    depth = 0
    quote = None
    escaped = False
    for char in match[2] + ',':
        if char == ',' and depth == 0 and quote is None:
            arg = ''.join(current).strip()
            current.clear()
            if arg:
                decl = arg.partition('=')[0].strip()
                part = re.fullmatch(r'(.+?)\s+@?\w+', decl)
                # Roslyn may omit the metadata name of a local function's closure parameter.
                if re.fullmatch(r'ref [\w.]+\.<>c__DisplayClass\d+_\d+', decl):
                    parameter_type = decl
                elif part:
                    parameter_type = part[1].removeprefix('params ').strip()
                else:
                    raise ValueError(f'Unsupported native parameter: {decl}')
                direction = re.match(r'(ref|out|in)\s+', parameter_type)
                prefix = direction[1] + ' ' if direction else ''
                if direction:
                    parameter_type = parameter_type[direction.end():]
                params.append(prefix + re.sub(r'\s+', '', parameter_type))
            continue
        current.append(char)
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = None
        elif char in ('"', "'"):
            quote = char
        elif char in '<[(':
            depth += 1
        elif char in '>])':
            depth -= 1
    if depth or quote or current:
        raise ValueError(f'Unsupported native method signature: {signature}')
    result = dict(scriptGuid=script['guid'], owner=method.get('type',script['type']),
                index=method['metadataMethodIndex'], name=name, result=result,
                isStatic='static' in modifiers_and_return.split() or name=='.cctor', parameters=params)
    if 'abstract' in modifiers_and_return.split():
        result['checkAbstract'] = True
    if script.get('sharedSource'):
        result['sharedSource'] = True
    generic = re.fullmatch(r'([A-Za-z_]\w*)<([A-Za-z_]\w*(?:,\s*[A-Za-z_]\w*)*)>', name)
    if generic and normalize_generics:
        result.update(name=generic[1], genericArity=len(generic[2].split(',')))
    native = method.get('native')
    if native is not None:
        if ('<' not in name or set(native) not in ({'owner', 'name', 'isStatic'}, {'owner', 'name', 'isStatic', 'parameterTypes'})
                or type(native['isStatic']) is not bool
                or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', native['owner'])
                or not re.fullmatch(r'[A-Za-z_]\w*', native['name'])):
            raise ValueError('Explicit native mapping is limited to compiler-generated source methods')
        if native['owner'] != script['type'] and not native['owner'].startswith(script['type']+'.'):
            raise ValueError('Native mapping must remain inside the selected component type')
        types = native.get('parameterTypes', {})
        if not isinstance(types, dict):
            raise ValueError('Expected explicit closure type mappings')
        used = set()
        mapped = []
        for parameter in params:
            direction = re.match(r'(ref|out|in) ', parameter)
            prefix = direction[0] if direction else ''
            source_type = parameter[len(prefix):]
            if source_type in types:
                target_type = types[source_type]
                if (not re.fullmatch(re.escape(script['type']) + r'\.<>c__DisplayClass[0-9]+_[0-9]+', source_type)
                        or not isinstance(target_type, str)
                        or not re.fullmatch(re.escape(script['type']) + r'\.[A-Za-z_]\w*', target_type)):
                    raise ValueError('Only same-component compiler closure parameter types may be mapped')
                used.add(source_type)
                source_type = target_type
            mapped.append(prefix + source_type)
        if used != set(types):
            raise ValueError('Unused compiler closure type mapping')
        binding = {k: v for k, v in native.items() if k != 'parameterTypes'}
        result.update(sourceOwner=result['owner'], sourceName=name, explicitNativeBinding=True, **binding)
        if types:
            result.update(sourceParameters=params, parameters=mapped, explicitClosureTypes=types)
    return result
