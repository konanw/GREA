"""Bounded instance-state source patterns; emits native members, not an interpreter."""
import re
from grea.recovery.code.wasm.wasm_record_structures import instructions
from grea.recovery.code.wasm.wasm_code_sources import _u32

MEMORY = {'char':(0x2f,1,0x3b),'sbyte':(0x2c,0,0x3a),'long':(0x29,3,0x37),'ulong':(0x29,3,0x37),'double':(0x2b,3,0x39), 'bool':(0x2d,0,0x3a), 'byte':(0x2d,0,0x3a),
          'short':(0x2e,1,0x3b), 'ushort':(0x2f,1,0x3b),
          'int':(0x28,2,0x36), 'uint':(0x28,2,0x36),
          'float':(0x2a,2,0x38), 'reference':(0x28,2,0x36),
          'enum':(0x28,2,0x36)}


class FieldWidthMismatch(ValueError):
    def __init__(self, storage, opcode, store):
        super().__init__('State field access width or alignment differs: '+str(storage)+' op '+hex(opcode)+(' store'if store else''))
        self.storage=storage


# A read narrower than, or reinterpreting, a registered scalar field observes exactly these bits of its value
# (wasm32 is little-endian): (registered storage, load opcode) -> (C# result type, expression template).
REINTERPRETED_READS={
    **{(s,0x28):('int','unchecked((int)({}))') for s in ('long','ulong')},
    **{(s,op):(kind,'unchecked(('+kind+')({}))') for s in ('int','uint','long','ulong','enum')
       for op,kind in ((0x2c,'sbyte'),(0x2d,'byte'),(0x2e,'short'),(0x2f,'ushort'))},
    ('float',0x28):('int','System.BitConverter.SingleToInt32Bits({})'),
    ('double',0x29):('long','System.BitConverter.DoubleToInt64Bits({})'),
}


def field_at(fields, offset, opcode, alignment, *, store=False):
    field=fields.get(offset)
    if not field:raise ValueError('Unproved source field offset')
    memory=MEMORY.get(field['storage'])
    if not memory or (memory[2 if store else 0],memory[1])!=(opcode,alignment):
        raise FieldWidthMismatch(field.get('storage'),opcode,store)
    return field


def expression(field):return 'this.@'+field['target']


def scalar(body, fields, parameters, result, *, constructor=False, static=False, result_storage=None):
    """Exact getters, typed constructor/setter stores, and enum equality tests."""
    code,locals_count=instructions(body,state_constants=True)
    if locals_count:raise ValueError('Scalar state pattern does not use locals')
    if code[-2:]==[(0x0f,),(0x0b,)]:code=code[:-2]+[(0x0b,)]
    if not constructor and code==[(0x0b,)] and result=='void':
        return dict(kind='source-noop',source='',fields=[])
    if not constructor and len(code)==2 and code[1]==(0x0b,):
        op,value=code[0]
        if op==0x41:
            if result=='bool'and value in (0,1):text='true'if value else'false'
            elif result in ('int','uint'):text='unchecked(('+result+')('+str(value)+'))'
            elif value==0 and result_storage=='reference':text='null'
            else:raise ValueError('Literal differs from source return type')
            return dict(kind='source-constant',source='return '+text+';',fields=[])
        if op==0x43 and result=='float':
            return dict(kind='source-constant',source='return System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu));'%value,fields=[])
        if op==0x20:
            parameter=value-(0 if static else 1)
            if 0<=parameter<len(parameters)and parameters[parameter]['identity']==result:
                return dict(kind='parameter-return',source='return @'+parameters[parameter]['name'].lstrip('@')+';',fields=[])
    if static:raise ValueError('Static state access requires source static-field bindings')
    if len(code)==3 and code[0]==(0x20,0) and len(code[1])==3:
        op,align,offset=code[1];f=field_at(fields,offset,op,align)
        if parameters or result!=f['identity']:raise ValueError('Getter return type differs from source field')
        return dict(kind='field-getter',source='return '+expression(f)+';',fields=[offset])
    if len(code)==5 and code[0]==(0x20,0)and len(code[1])==3 and code[2][0]==0x41 and code[3]==(0x46,):
        op,align,offset=code[1];f=field_at(fields,offset,op,align)
        if parameters or result!='bool' or f['storage']not in ('int','uint','enum'):
            raise ValueError('State equality type differs')
        return dict(kind='state-equality',source='return unchecked((int)'+expression(f)+') == '+str(code[2][1])+';',fields=[offset])
    fluent=result=='owner' and not constructor
    if fluent:
        if code[-2:]!=[(0x20,0),(0x0b,)]:raise ValueError('Fluent state method must return the same receiver')
        code=code[:-2]+[(0x0b,)]
    elif result!='void':raise ValueError('State writes require void or same-owner result')
    stack=[];lines=[];used=[]
    for op,*args in code:
        if op==0x20:
            index=args[0]
            if index==0:stack.append(('this',None,None))
            elif 1<=index<=len(parameters):
                p=parameters[index-1];stack.append(('value','@'+p['name'].lstrip('@'),p['identity']))
            else:raise ValueError('State body uses MethodInfo or unknown local')
        elif op==0x41:stack.append(('constant',args[0],None))
        elif op==0x43:stack.append(('value','System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))'%args[0],'float'))
        elif op in (0x28,0x2a,0x2d,0x2e,0x2f):
            base=stack.pop();f=field_at(fields,args[1],op,args[0])
            if base[0]=='this' and f.get('members'):
                stack.append(('nested',expression(f),f));used.append(args[1])
            elif base[0]=='value' and base[2]=='owner':
                stack.append(('value',base[1]+'.@'+f['target'],f['identity']));used.append(args[1])
            else:raise ValueError('Only proved same-owner or nested field reads supported')
        elif op in (0x36,0x38,0x3a,0x3b):
            value=stack.pop();base=stack.pop()
            if base[0]=='this':f=field_at(fields,args[1],op,args[0],store=True);target=expression(f);used.append(args[1])
            elif base[0]=='nested':
                f=field_at(base[2]['members'],args[1],op,args[0],store=True);target=base[1]+'.@'+f['target']
            else:raise ValueError('State write targets a foreign object')
            category,v,identity=value
            if category=='value':
                if identity!=f['identity']:raise ValueError('State parameter/field identity differs')
                text=v
            elif category=='constant':
                if f['storage']=='reference'and v==0:text='null'
                elif f['storage']=='bool'and v in (0,1):text='true'if v else'false'
                elif f['storage']in ('int','uint','enum'):
                    text='unchecked(('+f['type']+')('+str(v)+'))'
                else:raise ValueError('Unsupported state constant or noncanonical boolean')
            else:raise ValueError('Unresolved state value')
            lines.append(target+' = '+text+';')
            if stack:raise ValueError('State store with pending reads requires ordered expression IR')
        elif op==0x0b:
            if stack:raise ValueError('State method leaves extra stack values')
        else:raise ValueError('Unknown state instruction')
    if not lines and not constructor:raise ValueError('Empty state mutation requires separate no-op evidence')
    if fluent:lines.append('return this;')
    return dict(kind='fluent-stores'if fluent else'empty-constructor'if not lines else'constructor-stores'if constructor else'field-stores',source='\n'.join(lines),fields=sorted(set(used)))


def word_copy_getter(body, size):
    """Prove a struct-returning getter copies one value field word for word: `return this.<field>;`.

    The IL2CPP ABI is (result pointer, this, method). Each 8-byte word is one
    `local.get 0; local.get 1; [i32.const -k; i32.sub;] i64.load a; i64.store b`
    group, in any order; the loaded source offsets must be `base + b` for every
    destination word 0, 8, ..., size-8 exactly once. Returns `base`; raises otherwise.
    """
    if size<=0 or size%8:raise ValueError('Word copy needs whole 8-byte words')
    code,_=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    if not code or code[-1]!=(0x0b,):raise ValueError('Word copy getter lacks its end')
    pairs={};i=0;ops=code[:-1]
    while i<len(ops):
        if ops[i:i+2]!=[(0x20,0),(0x20,1)]:raise ValueError('Word copy group shape differs')
        i+=2;bias=0
        if i+1<len(ops) and ops[i][0]==0x41 and ops[i+1]==(0x6b,):
            bias=-ops[i][1];i+=2
        if i+1>=len(ops) or ops[i][:2]!=(0x29,3) or ops[i+1][:2]!=(0x37,3):raise ValueError('Word copy load/store shape differs')
        source=bias+ops[i][2];destination=ops[i+1][2];i+=2
        if destination in pairs:raise ValueError('Word copy stores one destination twice')
        pairs[destination]=source
    if sorted(pairs)!=list(range(0,size,8)):raise ValueError('Word copy does not cover the whole value')
    bases={source-destination for destination,source in pairs.items()}
    if len(bases)!=1:raise ValueError('Word copy reads more than one field')
    base=bases.pop()
    if base<8:raise ValueError('Word copy source is not an instance field')
    return base


def struct_accessor(body, fields, parameters, result, *, payload_words=None):
    """Match bit-preserving IL2CPP packed-word copies of Unity value types."""
    if not body.startswith(bytes.fromhex('01017e')):raise ValueError('Expected one i64 packing temporary')
    getter=not parameters;cursor=3;loads=[];stores=[]
    def consume(hex_bytes):
        nonlocal cursor
        token=bytes.fromhex(hex_bytes)
        if not body.startswith(token,cursor):raise ValueError('Struct accessor copy shape differs')
        cursor+=len(token)
    def offset():
        nonlocal cursor
        value,cursor=_u32(body,cursor,len(body));return value
    words={'UnityEngine.Vector2':2,'UnityEngine.Vector3':3,'UnityEngine.Vector4':4,
           'UnityEngine.Color':4,'UnityEngine.Quaternion':4}
    for word in range(0,4,2):
        if cursor==len(body)-1:break
        # Odd trailing word has a direct i32 copy instead of an i64 pair.
        if body.startswith(bytes.fromhex('200020012802'),cursor):
            consume('200020012802');loads.append(offset());consume('3602');stores.append(offset());break
        for _ in range(2):consume('20012802');loads.append(offset());consume('ad')
        consume('422086842103')
        for half in range(2):
            consume('20002003'if half==0 else'20002003422088');consume('a73602');stores.append(offset())
    if body[cursor:]!=b'\x0b' or not loads or len(loads)!=len(stores):raise ValueError('Incomplete struct accessor copy')
    base=loads[0]if getter else stores[0];f=fields.get(base)
    count=payload_words if payload_words is not None else words.get(f['type']) if f else None
    if not f or count!=len(loads):raise ValueError('Packed copy is not a supported source value type')
    if loads!=[base+i*4 if getter else i*4 for i in range(count)]or stores!=[i*4 if getter else base+i*4 for i in range(count)]:
        raise ValueError('Reordered or incomplete struct field copy')
    if getter and result==f['identity']:
        return dict(kind='struct-getter',source='return '+expression(f)+';',fields=[base])
    if not getter and len(parameters)==1 and result=='void'and parameters[0]['identity']==f['identity']:
        return dict(kind='struct-setter',source=expression(f)+' = '+'@'+parameters[0]['name'].lstrip('@')+';',fields=[base])
    raise ValueError('Struct accessor signature disagrees with source field')


def resource_transition(body, fields, parameters, result, binding):
    """Exact replace/dispose ownership patterns under a reviewed virtual ABI.

    Identity comparison and dispose-before-clear order are deliberate. Callback
    exceptions and re-entrant mutations must remain observable in native tests.
    """
    code,nlocals=instructions(body)
    if nlocals or result!='void' or len(parameters)>1:raise ValueError('Unsupported resource transition ABI')
    slot=binding['slot'];helper=binding['functionIndex'];offset=binding['fieldOffset'];f=fields.get(offset)
    if not f or f['storage']!='reference':raise ValueError('Resource transition field must be a reference')
    method=binding['method']
    if not re.fullmatch(r'[A-Za-z_]\w*',method):raise ValueError('Invalid bound virtual method name')
    if parameters:
        if parameters[0]['identity']!=f['identity']:raise ValueError('Resource replacement argument differs')
        expected=[(0x20,0),(0x28,2,offset),(0x21,2),(0x20,2),(0x20,1),(0x47,),(0x04,),
                  (0x20,0),(0x41,offset),(0x6a,),(0x21,0),(0x20,2),(0x04,),
                  (0x41,slot),(0x20,2),(0x10,helper),(0x20,0),(0x41,0),(0x36,2,0),(0x0b,),
                  (0x20,0),(0x20,1),(0x36,2,0),(0x0b,),(0x0b,)]
        if code!=expected:raise ValueError('Replace/dispose source control shape differs')
        target=expression(f);arg='@'+parameters[0]['name'].lstrip('@')
        source='var greaPrevious = '+target+';\nif (!object.ReferenceEquals(greaPrevious, '+arg+')) {\n    if (!object.ReferenceEquals(greaPrevious, null)) { greaPrevious.'+method+'(); '+target+' = null; }\n    '+target+' = '+arg+';\n}'
        return dict(kind='resource-replace',source=source,fields=[offset])
    state_offset=binding['stateOffset'];state=fields.get(state_offset);value=binding['stateValue']
    if not state or state['storage']not in ('int','enum'):raise ValueError('Resource final state must be an exact int32 field')
    expected=[(0x20,0),(0x28,2,offset),(0x21,1),(0x20,1),(0x04,),
              (0x41,slot),(0x20,1),(0x10,helper),(0x20,0),(0x41,offset),(0x6a,),(0x41,0),(0x36,2,0),(0x0b,),
              (0x20,0),(0x41,value),(0x36,2,state_offset),(0x0b,)]
    if code!=expected:raise ValueError('Dispose/final-state source control shape differs')
    target=expression(f);source='var greaPrevious = '+target+';\nif (!object.ReferenceEquals(greaPrevious, null)) { greaPrevious.'+method+'(); '+target+' = null; }\n'+expression(state)+' = ('+state['type']+')'+str(value)+';'
    return dict(kind='resource-dispose',source=source,fields=[offset,state_offset])
