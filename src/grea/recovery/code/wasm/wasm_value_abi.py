"""Managed value records crossing a proven scalar WASM signature.

The layout is necessary but not sufficient: callers must compare the resulting
WASM signature with the registered function before accepting generated code.
"""


def direct_value_member(member, type_index, *, store):
    """An accessible original field that can be emitted as a direct member."""
    return (member.get('declaringTypeIndex') == type_index and member.get('sourceFieldVisibility') == 6
            and member.get('metadataFieldIndex') is not None and member.get('target')
            and not any(member.get(k) for k in ('sourceExplicitLayout', 'targetApiAdapter', 'getter',
                                               'valueSetter', 'callSetter', 'eventBackingField'))
            and not (store and (member.get('sourceFieldReadonly') or member.get('readOnly'))))


def scalar_record_field(fields, instance_count, has_default_constructor):
    # Start with a single 64-bit integer payload. No padding/other member can
    # supply hidden state, and object initialization must not invoke user code.
    if instance_count != 1 or set(fields) != {0} or has_default_constructor:
        return None
    field = fields[0]
    if (field.get('storage') not in ('long', 'ulong')
            or field.get('sourceFieldVisibility') != 6
            or field.get('sourceFieldReadonly')
            or field.get('targetApiAdapter')
            or field.get('eventBackingField')):
        return None
    return dict(field)


def opaque_i64_payload(fields, instance_count, size, layout_flags):
    """Identify a whole-value i64 carrier without exposing its private member."""
    if instance_count != 1 or size != 8 or layout_flags & 0x18 != 0x08 or set(fields) != {0}:
        return None
    field = fields[0]
    if (field['storage'] in ('long', 'ulong') and field.get('sourceFieldVisibility') == 1
            and not any(field.get(key) for key in ('byRef', 'sourceExplicitLayout', 'targetApiAdapter'))):
        return field.get('metadataFieldIndex')


def i64_identity_conversion(body, signature):
    """An i64 conversion that preserves every payload bit and ignores MethodInfo."""
    return (signature == dict(params=[0x7e, 0x7f], results=[0x7e])
            and body in (b'\x00\x20\x00\x0b', b'\x00\x20\x00\x0f\x0b'))


def opaque_i64_conversion_body(parameter, result, field, owner):
    """Express a proved identity conversion inside its original value type."""
    if (field.get('storage') not in ('long', 'ulong') or field.get('type') != field['storage']
            or field.get('declaringTypeIndex') != owner or field.get('offset') != 0
            or field.get('metadataFieldIndex') is None or not field.get('target')
            or any(field.get(key) for key in ('byRef', 'sourceExplicitLayout', 'targetApiAdapter',
                                             'getter', 'accessViaSourceSetter', 'valueSetter'))
            or parameter.get('byRef') or result.get('byRef')):
        return None

    def payload(desc):
        return (desc.get('storage') == 'struct' and desc.get('typeDefinitionIndex') == owner
                and desc.get('opaqueI64') == field['metadataFieldIndex'])

    name = '@' + parameter['name'].lstrip('@')
    target = '.@' + field['target']
    if payload(parameter) and result['storage'] == field['storage']:
        return 'return '+name+target+';', 'toBits'
    if payload(result) and parameter['storage'] == field['storage'] and not field.get('sourceFieldReadonly'):
        local = 'greaScalarValue' if name != '@greaScalarValue' else 'greaScalarResult'
        return ('var '+local+' = default('+result['type']+');\n'+local+target+' = '+name+';\nreturn '+local+';',
                'fromBits')
    return None


def whole_field_i64_lanes(nodes, load_index, start, size):
    """An uninterrupted load/store pair for each lane of one value field."""
    if not 16 <= size <= 256 or size % 8 or load_index < 2:
        return None
    receiver, frame = nodes[load_index-2:load_index]
    if receiver[0] != 0x20 or frame[0] != 0x20 or frame == receiver:
        return None
    pairs = nodes[load_index-2:load_index-2+size//8*4]
    if len(pairs) != size//8*4:
        return None
    fields = set()
    copied = set()
    for i in range(0, len(pairs), 4):
        obj, src, load, store = pairs[i:i+4]
        if (obj != receiver or src != frame or len(load) != 3 or len(store) != 3
                or load[0] != 0x29 or store[0] != 0x37 or load[1] not in (2,3) or store[1] not in (2,3)):
            return None
        lane = load[2]-start
        copied.add(lane)
        fields.add(store[2]-lane)
    if len(fields) == 1 and copied == set(range(0,size,8)):
        return fields.pop(), len(pairs)-3


def wasm_type(desc):
    if desc.get('byRef'):
        return 0x7f
    if desc['storage'] == 'managed-i64':
        return 0x7e
    storage = desc.get('scalarAbiField', desc)['storage']
    return {'float': 0x7d, 'double': 0x7c, 'long': 0x7e, 'ulong': 0x7e}.get(storage, 0x7f)


def opaque_result_abi(desc, results):
    """Keep the managed identity of a registered, opaque single-i64 result."""
    if 'opaqueI64' in desc and results == [0x7e]:
        return dict(desc, storage='managed-i64')
    return desc


def opaque_method_abi(parameters, result, signature, static, owner, unboxed_fields, *, has_class_initializer):
    """Bind method entry and return i64 lanes to their exact registered records."""
    prefix = [] if static else [0x7f]
    if result.get('components'):
        prefix = [0x7f, *prefix]
    native_parameters = signature['params']
    if len(native_parameters) != len(prefix) + len(parameters) + 1:
        return parameters, result

    def opaque(desc):
        return desc['storage'] == 'struct' and not desc.get('byRef') and 'opaqueI64' in desc

    def bind(desc, *, write):
        if not opaque(desc):
            return desc
        declaring = desc['typeDefinitionIndex']
        # A foreign payload is observed through a proved conversion/getter.
        # Invoking it must not add a managed type-initialization effect.
        if declaring != owner and has_class_initializer(declaring):
            return desc
        member = unboxed_fields.get(0, {})
        if (declaring == owner and set(unboxed_fields) == {0}
                and member.get('metadataFieldIndex') == desc['opaqueI64']
                and member.get('declaringTypeIndex') == owner
                and member.get('storage') in ('long', 'ulong') and member.get('target')
                and not any(member.get(k) for k in ('byRef', 'sourceExplicitLayout', 'targetApiAdapter',
                                                   'getter', 'valueSetter', 'callSetter', 'eventBackingField'))
                and not (write and (member.get('sourceFieldReadonly') or member.get('readOnly')))):
            return dict(desc, scalarAbiField=member)
        return dict(desc, storage='managed-i64')

    bound = [bind(p, write=False) for p in parameters]
    ret = bind(result, write=True)
    expected_parameters = [*prefix, *(wasm_type(p) for p in bound), 0x7f]
    expected_results = [] if result.get('components') or result['storage'] == 'void' else [wasm_type(ret)]
    if native_parameters != expected_parameters or signature['results'] != expected_results:
        return parameters, result
    return bound, ret


def closed_word_fields(components, size):
    """Prove the payload of a sequential wasm32 record with one managed word per field."""
    from .wasm_generic_facts import closed
    if not components or 4 * len(components) != size:return None
    fields = []
    for index, desc in components:
        kind = desc['typeKind']
        if not closed(desc) or not (kind in (8,9,12,14,18,20,28,29)
                                     or kind == 21 and desc['definition']['typeKind'] == 18):
            return None
        fields.append(dict(metadataFieldIndex=index,type=desc['name']))
    return fields


_BINARY = dict(op_Addition='+', op_Subtraction='-', op_Multiply='*',
               op_Division='/', op_Modulus='%', op_BitwiseAnd='&',
               op_BitwiseOr='|', op_ExclusiveOr='^', op_LeftShift='<<',
               op_RightShift='>>', op_Equality='==', op_Inequality='!=',
               op_LessThan='<', op_GreaterThan='>', op_LessThanOrEqual='<=',
               op_GreaterThanOrEqual='>=')
_UNARY = dict(op_UnaryNegation='-', op_UnaryPlus='+', op_LogicalNot='!',
              op_OnesComplement='~')


def operator_contract(name, flags, parameters, result):
    """C# syntax for an exact registered operator, never a name-based target lookup."""
    if not name.startswith('op_'):
        return {}
    if not flags & 0x10 or any(p.get('byRef') for p in parameters) or result['identity'] == 'void':
        raise ValueError('operator callee shape differs')
    if name not in ('op_Equality', 'op_Inequality') and not flags & 0x800:
        raise ValueError('operator callee lacks SpecialName metadata')
    if name in _BINARY and len(parameters) == 2:
        if name in ('op_Equality', 'op_Inequality', 'op_LessThan', 'op_GreaterThan', 'op_LessThanOrEqual', 'op_GreaterThanOrEqual') and result['identity'] != 'bool':
            raise ValueError('comparison operator result differs')
        return dict(operatorToken=_BINARY[name])
    if name in _UNARY and len(parameters) == 1:
        return dict(unaryOperatorToken=_UNARY[name])
    if name in ('op_Implicit', 'op_Explicit') and len(parameters) == 1:
        return dict(conversionOperator=True)
    raise ValueError('operator callee requires separate lowering')


_SIZES={'float':4,'int':4,'uint':4,'long':8,'ulong':8,'double':8}

def supports_generic_value_copy(fields, payload_size, layout_flags):
    """A closed generic argument may use a private copy of a complete sequential value."""
    if not fields or layout_flags & 0x18 != 0x08:
        return False
    end = 0
    for offset, field in sorted(fields.items()):
        width = _SIZES.get(field['storage'])
        if (width is None or offset != end or field.get('sourceFieldVisibility') != 6
                or field.get('sourceFieldReadonly') or field.get('sourceExplicitLayout') or field.get('targetApiAdapter')):
            return False
        end += width
    return end == payload_size


def packed_constant_fields(layout, offset, width, value):
    """Split a wasm32 constant store only when named fields cover every byte."""
    if value is None or width not in (2,4,8) or not layout:
        return []
    sizes = {'bool':1, 'byte':1, 'sbyte':1, 'short':2, 'ushort':2, 'char':2}
    if width == 8:
        if offset % 4:
            return []
        sizes.update(int=4, uint=4, enum=4, float=4, reference=4)
    fields = []
    at = offset
    while at < offset + width:
        field = layout.get(at, {})
        storage = field.get('storage')
        size = sizes.get(storage)
        if (not size or at+size > offset+width or field.get('sourceExplicitLayout')
                or field.get('metadataFieldIndex') is None or field.get('declaringTypeIndex') is None
                or field.get('targetApiAdapter') or any(at+n in layout for n in range(1,size))):
            return []
        if width == 8:
            if (field.get('offset') != at or at % size or field.get('byRef')
                    or any(field.get(k) for k in ('eventBackingField','valueSetter','callSetter','accessViaSourceSetter'))):
                return []
            if field.get('enumUnderlying') or storage == 'enum':
                underlying = 'int' if storage == 'enum' else storage
                kind = {'sbyte':4, 'byte':5, 'short':6, 'ushort':7, 'int':8, 'uint':9}.get(underlying)
                proof = field.get('enumLayout') or {}
                if (kind is None or field.get('enumUnderlying') != underlying or proof.get('underlyingKind') != kind
                        or proof.get('typeDefinitionIndex') != field.get('typeDefinitionIndex')
                        or proof.get('metadataFieldIndex') is None):
                    return []
        bits = (value >> (8*(at-offset))) & ((1 << (8*size))-1)
        if storage == 'bool' and bits not in (0,1) or storage == 'reference' and bits != 0:
            return []
        fields.append((at,bits))
        at += size
    if (len(fields) < 2 or len({layout[k]['declaringTypeIndex'] for k,_ in fields}) != 1
            or len({layout[k]['metadataFieldIndex'] for k,_ in fields}) != len(fields)):
        return []
    return fields


def scalar_getter_offset(body, opcode, alignment):
    """Unboxed receiver offset of a getter that performs only the requested load."""
    from .wasm_record_structures import instructions
    try:
        ops, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (IndexError, ValueError):
        return None
    if (not locals_ and len(ops) in (3, 4) and ops[0] == (0x20, 0) and ops[1][:2] == (opcode, alignment)
            and ops[2:] in ([(0x0b,)], [(0x0f,), (0x0b,)])):
        return ops[1][2]
    return None


def float_getter_offset(body):
    return scalar_getter_offset(body,0x2a,2)


def member_copy_call(body, offset, size, *, write):
    """Read the complete native accessor of a hidden-return or by-value struct property."""
    from .wasm_record_structures import instructions
    try:
        ops, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError, IndexError):
        return None
    add=[(0x41,offset),(0x6a,)] if offset else []
    prefix=[(0x20,0),*add,(0x20,1)] if write else [(0x20,0),(0x20,1),*add]
    prefix.append((0x41,size))
    if locals_ or ops[:len(prefix)]!=prefix:
        return None
    return _copy_tail(ops[len(prefix):])


def array_copy_call(body, stride):
    """Identify the copy callee of a complete SZArray element store."""
    from .wasm_record_structures import instructions
    try:
        ops, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError, IndexError):
        return None
    prefix = [(0x20,0),(0x20,1),(0x41,stride),(0x6c,),(0x6a,),(0x41,16),(0x6a,),
              (0x20,2),(0x41,stride)]
    if locals_ or not 8 < stride <= 256 or stride % 4 or ops[:len(prefix)] != prefix:
        return None
    return _copy_tail(ops[len(prefix):])


def _copy_tail(tail):
    if tail[-3:]==[(0x1a,),(0x0f,),(0x0b,)]:
        tail=tail[:-3]
    elif tail[-2:]==[(0x1a,),(0x0b,)]:
        tail=tail[:-2]
    else:
        return None
    if len(tail)==1 and tail[0][0]==0x10:
        return 'direct',tail[0][1],0
    if len(tail)==2 and tail[0][0]==0x41 and tail[1][0]==0x11 and tail[1][2]==0:
        return 'indirect',tail[0][1],tail[1][1]
    return None


def wide_property_transform(body):
    """Operations after an exact i64 payload read in a side-effect-free value getter."""
    from .wasm_record_structures import instructions
    try:
        ops, locals_ = instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    except (IndexError,ValueError):
        return None
    if locals_ or ops[:2] != [(0x20,0),(0x29,3,0)] or ops[-1:] != [(0x0b,)]:
        return None
    transform = ops[2:-2] if ops[-2:-1] == [(0x0f,)] else ops[2:-1]
    if not transform:
        return ()
    if (len(transform)==3 and transform[0] in ((0xb9,),(0xba,)) and transform[1][0]==0x44
            and transform[2]==(0xa2,)):
        return tuple(transform)
    return None


def float_setter_offset(body):
    """Unboxed receiver offset of a setter that stores its sole float argument unchanged."""
    from .wasm_record_structures import instructions
    try:
        ops, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (IndexError, ValueError):
        return None
    if (not locals_ and len(ops) in (4, 5) and ops[:2] == [(0x20, 0), (0x20, 1)]
            and ops[2][:2] == (0x38, 2) and ops[3:] in ([(0x0b,)], [(0x0f,), (0x0b,)])):
        return ops[2][2]
    return None


def packed_store_offset(rows, index):
    """Both i64 halves must reach adjacent fields of the very same receiver without effects between them."""
    if index<2 or index+7>=len(rows):
        return None
    receiver,word=rows[index-2:index]
    store=rows[index+1]
    if receiver[0]==word[0]==0x20 and rows[index]==(0xa7,) and store[:2]==(0x36,2):
        offset=store[2]
        if rows[index+2:index+8]==[receiver,word,(0x42,32),(0x88,),(0xa7,),(0x36,2,offset+4)]:
            return offset
    return None


def mixed_record(fields, instance_count, payload_size, flags, *, include_reference_only=False, allow_auto=False):
    """Flat wasm32 records with a reference and natural padding verified by registration."""
    from .wasm_state_methods import MEMORY
    layout = flags & 0x18
    if (not 1 < len(fields) == instance_count <= 16 or not 4 < payload_size <= 128
            or (layout != 0x08 and not (allow_auto and layout == 0))):
        return None
    end, alignment = 0, 1
    kinds = {f['storage'] for f in fields.values()}
    if 'reference' not in kinds or (len(kinds) < 2 and not include_reference_only):
        return None
    for offset, f in sorted(fields.items()):
        if (f['storage'] not in MEMORY or f.get('sourceFieldVisibility') != 6 or f.get('byRef')
                or f.get('sourceFieldReadonly') or f.get('targetApiAdapter') or f.get('eventBackingField')):
            return None
        size = 1 << MEMORY[f['storage']][1]
        if offset != (end + size - 1) // size * size:
            return None
        alignment = max(alignment, size)
        end = offset + size
    if (end + alignment - 1) // alignment * alignment != payload_size:
        return None
    return dict(size=payload_size, alignment=alignment, fields=fields)

def record_components(fields,instance_count,has_default_constructor,decorate):
    if not fields or len(fields)!=instance_count or has_default_constructor:return {}
    flat={}
    for offset,raw in sorted(fields.items()):
        if raw.get('sourceFieldVisibility')!=6 or raw.get('sourceFieldReadonly')or raw.get('targetApiAdapter'):return {}
        f=decorate(raw)
        if f.get('scalarAbiField'):
            inner=f['scalarAbiField'];items={0:dict(inner,componentPath=[dict(target=inner['target'],type=inner['type'])])}
        elif f.get('components'):items=f['components']
        elif f['storage']in _SIZES:items={0:dict(f,componentPath=[])}
        else:return {}
        for at,leaf in items.items():
            path=[dict(target=raw['target'],type=raw['type'])]+leaf.get('componentPath',[dict(target=leaf['target'],type=leaf['type'])])
            absolute=offset+at
            if absolute in flat:return {}
            flat[absolute]=dict(leaf,target='.@'.join(p['target']for p in path),componentPath=path)
    end=0
    for at,f in sorted(flat.items()):
        size=_SIZES.get(f['storage'])
        if not size or at!=end:return {}
        end+=size
    return flat if len(flat)<=16 else {}


def array_value_fields(type_index, layout):
    """Project addressable scalar members of inline array elements, including nested value fields."""
    def collect(ti, ancestors):
        if ti in ancestors or len(ancestors) >= 8:
            return 0, {}
        size, fields = layout(ti)
        offsets = sorted(fields)
        if not 0 < size <= 1024 or any(at < 0 or at >= size for at in offsets):
            return 0, {}
        result = {}
        for at, limit in zip(offsets, offsets[1:]+[size]):
            field = fields[at]
            if (field.get('sourceFieldVisibility') != 6 or field.get('sourceExplicitLayout')
                    or field.get('byRef') or field.get('targetApiAdapter') or field.get('eventBackingField')):
                continue
            member = field['metadataFieldIndex']
            readonly = bool(field.get('sourceFieldReadonly'))
            width = _SIZES.get(field['storage'])
            if width and field['storage'] != 'reference' and width <= limit-at:
                result[at] = dict(field, arrayMemberPath=[member], sourceFieldReadonly=readonly)
            elif field['storage'] == 'struct' and field.get('typeDefinitionIndex') is not None:
                inner_size, inner = collect(field['typeDefinitionIndex'], ancestors | {ti})
                if inner_size <= limit-at:
                    for relative, leaf in inner.items():
                        result[at+relative] = dict(leaf, target=field['target']+'.@'+leaf['target'],
                            arrayMemberPath=[member, *leaf['arrayMemberPath']],
                            sourceFieldReadonly=readonly or leaf['sourceFieldReadonly'])
        return size, result

    return collect(type_index, set())[1]


def record_initializer(desc,values):
    tree={}
    for at,f in sorted(desc['components'].items()):
        path=f.get('componentPath',[dict(target=f['target'],type=f['type'])]);node=tree
        for p in path[:-1]:node=node.setdefault(p['target'],dict(type=p['type'],members={}))['members']
        node[path[-1]['target']]=dict(value=values[at])
    def render(typename,node):
        return 'new '+typename+' { '+', '.join('@'+name+' = '+(d['value']if 'value'in d else render(d['type'],d['members']))for name,d in node.items())+' }'
    return render(desc['type'],tree)
