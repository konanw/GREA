"""Managed value records crossing a proven scalar WASM signature.

The layout is necessary but not sufficient: callers must compare the resulting
WASM signature with the registered function before accepting generated code.
"""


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


def wasm_type(desc):
    if desc.get('byRef'):
        return 0x7f
    storage = desc.get('scalarAbiField', desc)['storage']
    return {'float': 0x7d, 'double': 0x7c, 'long': 0x7e, 'ulong': 0x7e}.get(storage, 0x7f)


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


def record_initializer(desc,values):
    tree={}
    for at,f in sorted(desc['components'].items()):
        path=f.get('componentPath',[dict(target=f['target'],type=f['type'])]);node=tree
        for p in path[:-1]:node=node.setdefault(p['target'],dict(type=p['type'],members={}))['members']
        node[path[-1]['target']]=dict(value=values[at])
    def render(typename,node):
        return 'new '+typename+' { '+', '.join('@'+name+' = '+(d['value']if 'value'in d else render(d['type'],d['members']))for name,d in node.items())+' }'
    return render(desc['type'],tree)
