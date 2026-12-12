"""Prove a constructor's terminal direct-base call from its original identity.

Constant field initializers must stay before the base call in the emitted C#.
"""
import re

from grea.recovery.code.wasm.wasm_record_structures import instructions
from grea.recovery.code.wasm.wasm_value_abi import record_initializer


def replace_empty_construction(statements, origin, typename, arguments, private_locals, guarded):
    """Bind an explicit overload to its own allocation before any observed use of the new reference."""
    empty = 'var '+origin+' = new '+typename+'();'
    escaped = 'Object IR constructor call after the fresh object escaped'
    if empty not in statements:
        raise ValueError(escaped)
    start = statements.index(empty)
    aliases = {origin}
    copies, evaluations = [], []
    local_write = False
    for line in statements[start+1:]:
        copy = re.fullmatch(r'var (\w+) = (\w+);',line) or re.fullmatch(r'var (\w+) = \(\('+re.escape(typename)+r'\)(\w+)\);',line)
        assign = re.fullmatch(r'(\w+) = (\w+);',line)
        if copy and copy[2] in aliases:
            aliases.add(copy[1])
            copies.append(line)
        elif assign and assign[1] in private_locals and assign[2] in aliases:
            local_write = True
            aliases.add(assign[1])
            copies.append(line)
        elif any(re.search(r'\b'+name+r'\b',line) for name in aliases):
            raise ValueError(escaped)
        else:
            evaluations.append(line)
    # A receiver stored in a method-wide variable may be visible across a jump
    # or to an exception handler. Only move that write past pure local snapshots.
    if local_write and (guarded or any(not re.fullmatch(r'var \w+ = @?\w+;',line) for line in evaluations)):
        raise ValueError(escaped)
    if any(re.search(r'\b'+name+r'\b',arguments) for name in aliases):
        raise ValueError('Object IR constructor argument uses the fresh object')
    statements[start:] = evaluations + ['var '+origin+' = new '+typename+'('+arguments+');'] + copies


def base_only(body, binding):
    code,locals_count=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    dispatch=binding['dispatch']
    tail=[(0x10,dispatch['index'])]if dispatch['kind']=='direct'else[(0x41,dispatch['index']),(0x11,dispatch['typeIndex'],0)]
    if locals_count or code!=[(0x20,0),(0x41,0),*tail,(0x0b,)]:
        raise ValueError('Constructor is not an exact base-only source call')
    return dict(kind='source-base-constructor',source='',fields=[],baseConstructor=binding,dependenciesNotClaimedRestored=[binding['metadataMethodIndex']])


def constant_fields(body, binding, fields):
    """Keep constant field initializers before the proven native base call."""
    code,local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    d=binding['dispatch'];tail=[(0x20,0),(0x41,0)]+([(0x10,d['index'])]if d['kind']=='direct'else[(0x41,d['index']),(0x11,d['typeIndex'],0)])+[(0x0b,)]
    if code[-len(tail):]!=tail:raise ValueError('Constant initializer lacks terminal base call')
    return _constant_fields(code[:-len(tail)], local_types, fields, binding)


def inlined_constant_base(code, local_types, base_body, binding, fields, base_fields):
    """The parent's original stores form a full, independently evaluable suffix."""
    tail, base_locals = instructions(base_body, state_constants=True, typed_locals=True, object_abi=True)
    if len(tail) <= 1 or code[-len(tail):] != tail:
        raise ValueError('Original base constructor is not a complete instruction suffix')
    # A re-used Wasm temporary is local to each half only when both programs
    # initialize it themselves. Validate the two halves with separate stacks.
    _constant_fields(tail[:-1], base_locals, base_fields, binding)
    prefix = code[:-len(tail)]
    if prefix:
        return _constant_fields(prefix, local_types, fields, binding)
    return dict(kind='source-base-constructor', source='', fields=[], implicitBaseCall=True, baseConstructor=binding,
                dependenciesNotClaimedRestored=[binding['metadataMethodIndex']])


def _constant_fields(code, local_types, fields, binding):
    # The optimizer can split a packed word across several components of an
    # inline value record and interleave those stores with other owned fields.
    # Only pure constants are reordered when reconstructing the field declarations.
    leaves = {}
    ambiguous = set()
    for start, field in fields.items():
        for relative, component in (field.get('components') or {0: field}).items():
            at = start + relative
            if at in leaves:
                ambiguous.add(at)
            leaves[at] = start, relative, component
    stack=[];locals_={};values={};written=set()
    for op,*a in code:
        if op==0x20:
            if a[0]==0:stack.append(('this',0))
            elif a[0]in locals_:stack.append(locals_[a[0]])
            else:raise ValueError('Constructor initializer reads a parameter or unknown local')
        elif op in (0x41,0x42,0x43):stack.append(('i64'if op==0x42 else'f32'if op==0x43 else'i32',a[0]))
        elif op in (0x21,0x22):
            if not 2<=a[0]<2+len(local_types):raise ValueError('Constructor initializer rewrites source parameter')
            locals_[a[0]]=stack.pop()
            if local_types[a[0]-2] != {'this':0x7f,'i32':0x7f,'i64':0x7e,'f32':0x7d}.get(locals_[a[0]][0]):
                raise ValueError('Constructor initializer temporary has a different source type')
            if op==0x22:stack.append(locals_[a[0]])
        elif op==0x88:
            shift=stack.pop();v=stack.pop()
            if shift[0]!=v[0]or v[0]!='i64':raise ValueError('Constructor constant shift ABI differs')
            stack.append(('i64',(v[1]&0xffffffffffffffff)>>(shift[1]&63)))
        elif op==0xa7:
            v=stack.pop()
            if v[0]!='i64':raise ValueError('Constructor constant wrap ABI differs')
            stack.append(('i32',v[1]&0xffffffff))
        elif op in (0x36,0x38,0x3a):
            v=stack.pop();base=stack.pop();at=a[1];bits=v[1]&0xffffffff
            if base[0]!='this' or at not in leaves or at in ambiguous or at in written:
                raise ValueError('Constructor initializer receiver/field is unproved')
            start, relative, f = leaves[at]
            if f['storage']=='float'and (op,a[0],v[0])in ((0x36,2,'i32'),(0x38,2,'f32')):expression='System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))'%bits
            elif f['storage']in ('int','uint','enum')and(op,a[0],v[0])==(0x36,2,'i32'):expression='unchecked(('+f['type']+')0x%08Xu)'%bits
            elif f['storage']=='bool'and(op,a[0],v[0])==(0x3a,0,'i32')and bits in (0,1):expression='true'if bits else'false'
            else:raise ValueError('Constructor initializer type or store width differs')
            values.setdefault(start, {})[relative] = expression
            written.add(at)
        else:raise ValueError('Constructor initializer is not constant field data')
    if stack or not values:raise ValueError('Constructor initializer stack or field set is incomplete')
    initializers = []
    for start, parts in values.items():
        field = fields[start]
        if field.get('components'):
            if parts.keys() != field['components'].keys():
                raise ValueError('Constructor record initializer is incomplete')
            expression = record_initializer(field, parts)
        else:
            expression = parts[0]
        initializers.append(dict(name=field['target'], expression=expression))
    return dict(kind='source-field-initializers',source='\n'.join('this.@'+v['name']+' = '+v['expression']+';'for v in initializers),fields=list(values),fieldInitializers=initializers,baseConstructor=binding,dependenciesNotClaimedRestored=[binding['metadataMethodIndex']])
