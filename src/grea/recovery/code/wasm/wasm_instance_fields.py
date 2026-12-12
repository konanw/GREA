"""Emit source-owned field accessors with visibility appropriate to their callers."""
import re

from .wasm_generic_facts import closed
from .wasm_state_methods import MEMORY
from .wasm_state_ir import csharp_type


def internal_signature(td, assembly, types, assembly_of, enclosing, *, public=False):
    if not closed(td):
        return False
    def visible(value):
        if 'definition' in value:
            return visible(value['definition']) and all(visible(a) for a in value['arguments'])
        if 'element' in value:
            return visible(value['element'])
        ti=value.get('typeDefinitionIndex')
        visited=set()
        while ti is not None:
            if ti in visited or not 0<=ti<len(types):
                return False
            visited.add(ti)
            t=types[ti]
            access=t['flags']&7
            same=not public and assembly_of(ti)==assembly
            parent=t['declaringIl2CppTypeIndex']
            if parent<0:
                return access==1 or access==0 and same
            if access!=2 and not (same and access in (5,7)):
                return False
            ti=enclosing.get(parent)
            if ti is None:
                return False
        return True
    return visible(td)


def accessor_key(item):
    if 'readMethod' in item:
        return 'field-method',item['metadataFieldIndex'],item['readMethod']['metadataMethodIndex']
    if 'readPath' in item:
        return 'field-path',item['metadataFieldIndex'],item['readPath']['metadataFieldIndex']
    kind='field-write' if item.get('valueSetter') else 'field-read' if item.get('valueGetter') else 'field'
    return kind,item['metadataFieldIndex']


def scalar_read_chain(code, receiver, lookup):
    """Verify the exact receiver type of each native read in a pure word-valued method."""
    stack, reads = [], []
    for row in code:
        if row == (0x20,0):
            stack.append(('reference',receiver))
        elif row[0] == 0x28 and row[1] == 2 and stack and stack[-1][0] == 'reference':
            _, ti = stack.pop()
            field = lookup(ti,row[2]) if ti is not None else None
            if not field or field['storage'] not in ('reference','int','uint') or MEMORY[field['storage']][:2] != row[:2]:
                return None
            stack.append((field['storage'],field.get('typeDefinitionIndex')))
            reads.append(dict(receiverTypeIndex=ti,declaringTypeIndex=field['declaringTypeIndex'],
                              metadataFieldIndex=field['metadataFieldIndex'],offset=row[2],type=field['type']))
        elif row == (0x6a,) and len(stack) >= 2 and all(item[0] in ('int','uint') for item in stack[-2:]):
            stack[-2:] = [('int',None)]
        else:
            return None
    if reads and len(stack)==1 and stack[0][0] in ('int','uint'):
        return reads


def declaration(text,tokens,braces,owner,item):
    idx=item['metadataFieldIndex']
    read_value=item.get('valueGetter',False)
    write_value=item.get('valueSetter',False)
    member=('GreaWriteField' if write_value else 'GreaReadField' if read_value else 'GreaInstanceField')+str(idx)
    field=item['target']
    typename=csharp_type(item['type'])
    path=item.get('readPath')
    method=item.get('readMethod')
    read_type, expression=typename,'this.@'+field
    if method:
        index=method['metadataMethodIndex']
        read_type=csharp_type(method['type'])
        if (path or not read_value or write_value or type(index) is not int or index<0
                or read_type not in ('int','uint') or not re.fullmatch(r'[A-Za-z_]\w*',method['name'])):
            raise ValueError('Cross-assembly scalar method projection differs')
        member+='Method'+str(index)
        expression+='.@'+method['name']+'()'
    elif path:
        leaf=path['metadataFieldIndex']
        read_type=csharp_type(path['type'])
        if (not read_value or write_value or type(leaf) is not int or leaf<0 or not read_type
                or not re.fullmatch(r'[A-Za-z_]\w*',path['target'])):
            raise ValueError('Cross-assembly scalar field path differs')
        member+='Member'+str(leaf)
        expression+='.@'+path['target']
    if (type(idx) is not int or idx<0 or item['member']!=member or not typename
            or write_value and (read_value or item.get('readonly'))
            or not re.fullmatch(r'[A-Za-z_]\w*',field)):
        raise ValueError('Inaccessible source field identity differs')
    readonly='readonly ' if item.get('readonly') else ''
    if write_value:
        result='    public '+typename+' '+member+' { set { this.@'+field+' = value; } }\n'
    elif read_value:
        result='    public '+read_type+' '+member+' { get { return '+expression+'; } }\n'
    else:
        result='    internal ref '+readonly+typename+' '+member+' { get { return ref this.@'+field+'; } }\n'
    start,end=owner['open'],owner['close']
    already=False
    # At this class depth a field must have its exact declaration and visibility. Skip
    # all method, property and nested-type bodies, including references to the accessor.
    top=[]
    i=start+1
    while i<end:
        token=tokens[i]['value']
        if token=='{':
            i=braces[i]+1
            top.append(';')
        else:
            if token.removeprefix('@')==member:
                line=text.rfind('\n',0,tokens[i]['start'])+1
                if already or not text.startswith(result,line):
                    raise ValueError('Source field accessor collides with an existing member')
                already=True
            top.append(token)
            i+=1
    top=' '.join(top)
    type_tokens=re.findall(r'[A-Za-z_]\w*|[^\s]',typename)
    spelling=r'\s*'.join(re.escape(t) for t in type_tokens)
    vis={1:'private',2:'private protected',3:'internal',4:'protected',5:'protected internal'}.get(item['visibility'])
    if not vis or len(re.findall(r'\b'+vis+r'\s+'+readonly+spelling+r'\s+@?'+re.escape(field)+r'\s*(?=;|=)',top))!=1:
        raise ValueError('Original field declaration differs from its registered storage')
    return '' if already else result
