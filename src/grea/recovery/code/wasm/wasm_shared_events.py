"""Evidence for reference-shared event bodies in v29 IL2CPP wasm32 builds."""
import re
import struct

from .wasm_generic_facts import closed, type_key
from .wasm_record_structures import instructions


def table_binding(left, right):
    tables = left['tables'][:1]
    if not tables or tables != right['tables'][:1] or tables[0]['elementType'] != 0x70:
        raise ValueError('Shared event requires the same imported funcref table zero')
    return tables[0]


def split_forwarder(body, abi, functions, bindings, types):
    """Only accept the WASM-split wait stub shadowed by the later active element."""
    ops, locals_ = instructions(body, typed_locals=True, object_abi=True)
    prefix = [(0x20,n) for n in range(len(abi['params']))]
    if (locals_ or len(ops) != len(prefix)+4 or ops[0][0] != 0x10 or ops[1:-3] != prefix or ops[-3][0] != 0x23
            or ops[-2][0] != 0x11 or ops[-2][2] != 0 or ops[-1] != (0x0b,) or types.get(ops[-2][1]) != abi):
        raise ValueError('Shadowed event slot is not an argument-preserving split forwarder')
    wait = functions.get(ops[0][1])
    index = ops[-3][1]
    if (not wait or (wait['module'], wait['name']) != ('wasm_split','wait')
            or wait['signature'] != dict(params=[],results=[]) or not 0 <= index < len(bindings['globals'])
            or bindings['globals'][index] != dict(module='wasm_split', name='__wasm_split_waitTableId', type=127, mutable=1)):
        raise ValueError('Unproved split wait or dispatch global')
    return dict(waitImport=wait, tableIdGlobal=index)


def specialization_bindings(specs, registered, arity, method_spec, reference, sharing):
    """Cover every known closed MethodSpec and the reference-canonical open implementation."""
    if not registered or len(specs) > 256 or not set(registered) <= set(specs):
        raise ValueError('Missing or unbounded shared event specifications')
    arguments = {}
    for n in specs:
        _, args, method_args = method_spec(n)
        if method_args or len(args) != arity or not all(closed(a) and reference(a) for a in args):
            raise ValueError('Shared event has a nonreference specialization')
        arguments[n] = args
    canonical = [n for n in registered if all(a['typeKind'] == 28 for a in arguments[n])]
    if len(canonical) != 1:
        raise ValueError('Shared event lacks a unique canonical reference implementation')
    bindings = []
    for n,args in sorted(arguments.items()):
        via = n if n in registered else canonical[0]
        proof = sharing(arguments[via], args)
        if proof is None:
            raise ValueError('Event specialization differs from its registered implementation')
        bindings.append(dict(methodSpecIndex=n, classArguments=[a['name'] for a in args],
                             implementationMethodSpec=via, argumentSharing=proof))
    return bindings


def effective_entries(entries, slots, functions, modules, data, types, imports, bindings, *, abi=None):
    """Follow the active table writes in manifest order, with proof for each shadowed body."""
    if not entries or len(entries) > 256:
        raise ValueError('Missing or unbounded registered shared implementations')
    result = {}
    registered = {(spec,sh,fn) for spec,_,sh,fn in entries}
    if abi is None:
        abi = dict(params=[0x7f]*3, results=[])
    for spec, _, sh, fn in sorted(set(entries)):
        slot = slots.get(spec)
        effective, _, final_sh = functions.get(slot, (None,None,None))
        cb = modules[sh][fn]
        if (not effective or (spec,final_sh,effective['functionIndex']) not in registered
                or effective['typeSignature'] != abi or cb['typeSignature'] != abi):
            raise ValueError('Shared implementation slot or ABI differs')
        key = (spec, slot, final_sh, effective['functionIndex'])
        shadowed = result.setdefault(key, [])
        if (sh,fn) == (final_sh,effective['functionIndex']):
            continue
        table = table_binding(bindings[sh],bindings[final_sh])
        if cb['bytes'] > 64:
            raise ValueError('Unexpected implementation shadowed by shared slot')
        code = data[sh][cb['offset']:cb['offset']+cb['bytes']]
        proof = split_forwarder(code, abi, imports[sh], bindings[sh], types[sh])
        shadowed.append(dict(segmentSha256=sh, functionIndex=fn, sha256=cb['sha256'], tableImport=table, **proof))
    return result


def template_field(decl, raw, image, registration, block, event, offset, object_definition):
    """Inflate a zero-offset reference-class template from its declared wasm32 fields.

    The supported root is System.Object. Value-record alignment must agree with
    independently registered boxed component offsets and instance size.
    """
    md, resolver, owner = decl.md, decl.resolver, decl.row
    type_start, = struct.unpack_from('<I',raw,8+19*8)
    type_count, types = image.words(registration+24,2)
    offset_count, offsets = image.words(registration+40,2)
    size_count, sizes = image.words(registration+48,2)
    if offset_count != len(md['types']) or size_count != offset_count or not all((types,offsets,sizes)):
        raise ValueError('Missing generic event layout registration')

    def natural(t):
        bits, = struct.unpack_from('<I',raw,type_start+t['index']*88+80)
        return not t['flags'] & 0x10 and bits & 0xc00 == 0xc00 and not bits & (0xf << 6 | 0xf << 12 | 1 << 17)

    def size_of(t):
        ptr = image.word(sizes+t['index']*4)
        if not ptr:
            raise ValueError('Missing registered type size')
        return image.word(ptr)

    def instance_fields(t):
        if not 0 < t['fieldCount'] <= 128:
            raise ValueError('Unsupported generic event instance field count')
        ptr = image.word(offsets+t['index']*4)
        if not ptr:
            raise ValueError('Missing original field offsets')
        for n in range(t['fieldCount']):
            f = md['fields'][t['fieldStart']+n]
            index = f['typeIndex']
            if not 0 <= index < type_count:
                raise ValueError('Invalid generic instance field type')
            attrs = image.word(image.word(types+index*4)+4) & 0xffff
            if not attrs & 0x10:
                yield f, attrs, image.word(ptr+n*4), resolver.registered_type(index)

    scalar = {2:1,3:2,4:1,5:1,6:2,7:2,8:4,9:4,10:8,11:8,12:4,13:8,24:4,25:4}
    def align(n, boundary):
        return (n+boundary-1)//boundary*boundary

    def storage(td):
        kind = td['typeKind']
        if td.get('byRef') or td.get('pinned'):
            raise ValueError('Unsupported by-reference generic field')
        if kind in scalar:
            return scalar[kind], scalar[kind]
        if kind == 19:
            decl.parameter(td)
            return 4,4
        if kind in (14,18,28,29) or td.get('definition',{}).get('typeKind') == 18:
            return 4,4
        if kind != 17:
            raise ValueError('Unproved field width in generic event owner')
        t = md['types'][td['typeDefinitionIndex']]
        if t['genericContainerIndex'] >= 0 or not natural(t) or t['flags'] & 0x18 != 8:
            raise ValueError('Value record lacks a supported sequential layout')
        end, alignment = 0, 0
        for _,_,registered,part in instance_fields(t):
            width = scalar.get(part['typeKind'])
            if not width or part.get('byRef') or part.get('pinned') or registered != 8+align(end,width):
                raise ValueError('Value record components disagree with registered layout')
            end, alignment = registered-8+width, max(alignment,width)
        if not alignment or align(end,alignment) != size_of(t)-8:
            raise ValueError('Value record size differs from its registered fields')
        return align(end,alignment), alignment

    parent = resolver.registered_type(owner['parentTypeIndex']) if owner['parentTypeIndex'] >= 0 else {}
    if (not natural(owner) or owner['flags'] & 0x20 or parent.get('typeKind') != 28 or object_definition['fieldCount']
            or size_of(object_definition) != 8 or size_of(owner) != 0):
        raise ValueError('Unsupported base or layout for zero-offset generic instance')
    declared = {name:int(at,16) for name,at in re.findall(
        r'^\s*(?:public|private|internal|protected) (?:[^;\n]+ )([\w]+); // 0x([0-9a-fA-F]+)$', block, re.M)}
    end, field, layout = 8, None, []
    handler = resolver.registered_type(event['sourceTypeIndex'])
    for f,attrs,registered,td in instance_fields(owner):
        if registered != 0 or declared.get(f['name']) != 0:
            raise ValueError('Mixed or unconfirmed template field offsets')
        width, alignment = storage(td)
        pos = align(end,alignment)
        end = pos+width
        layout.append(dict(metadataFieldIndex=f['index'], offset=pos, size=width, alignment=alignment))
        if f['name'] == event['name']:
            if (field is not None or pos != offset or attrs & 7 != 1 or attrs & 0x60
                    or type_key(td) != type_key(handler)):
                raise ValueError('Inflated event field differs from the source update')
            field = dict(decl.type(f['typeIndex']), sourceName=f['name'], sourceTypeIndex=f['typeIndex'],
                         sourceFieldVisibility=attrs&7, sourceFieldReadonly=False, declaringTypeIndex=owner['index'],
                         metadataFieldIndex=f['index'], offset=pos, target='recoveredEvent_'+f['name'],
                         sourceEventIndex=event['eventIndex'], sourceEventToken=event['token'])
    if not field:
        raise ValueError('Original event backing field is missing')
    return field, dict(kind='inflated-reference-layout', baseTypeIndex=object_definition['index'], headerBytes=8, fields=layout)
