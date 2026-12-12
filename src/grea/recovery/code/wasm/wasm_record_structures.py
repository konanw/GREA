"""Static typed lowering for bounded record control flow; no source execution.

Only source fields, array elements and explicitly bound buffer/record calls are
expressible. Structured WASM branches become native C# labels; no interpreter,
linear memory, function tables or WASM runtime enter the generated project.
"""
from dataclasses import dataclass
import json
import math
import re
import struct

from grea.recovery.code.wasm.wasm_code_sources import _u32
from grea.recovery.code.wasm.wasm_code_semantics import _sleb
from grea.recovery.code.wasm.wasm_record_codec import LOADS

# Switch dispatch and exception handlers can nest dozens of empty blocks. Bound
# the tree below the recursion limit of the lowering passes that consume it.
MAX_CONTROL_DEPTH = 64
MAX_RECORD_INSTRUCTIONS = 8192
MAX_SWITCH_BLOCKS = 256
INSTRUCTIONS_PER_SWITCH_BLOCK = 64
MAX_MEMORY_EFFECT_BYTES = 512 * 1024
MAX_MEMORY_EFFECT_INSTRUCTIONS = 256 * 1024


def switch_label_blocks(code):
    """Identify adjacent block openers that a br_table actually targets."""
    active, labels = [], set()
    for pos, row in enumerate(code):
        op = row[0]
        if op in (0x02, 0x03, 0x04):
            active.append(pos)
        elif op == 0x0b and active:
            active.pop()
        elif op == 0x0e:
            targets = {*row[1], row[2]}
            if not targets or min(targets) < 0 or max(targets) > len(active):
                continue
            blocks = {active[-1-depth] for depth in targets
                      if depth < len(active) and code[active[-1-depth]][0] == 0x02}
            if len(blocks) >= 2 and max(blocks) - min(blocks) + 1 == len(blocks):
                labels.update(blocks)
    return labels


@dataclass(frozen=True)
class Expr:
    kind: str
    value: object
    type: str = 'int'


@dataclass(frozen=True)
class RecordCall:
    kind: str
    index: int
    type_index: int
    owner: str
    method: str
    uses_stack: bool
    uses_info: bool = False


def instructions(body, *, constant_initializers=False, state_constants=False, typed_locals=False, object_abi=False,
                 spans=None, wide_switch=False, memory_effects=False):
    max_bytes = MAX_MEMORY_EFFECT_BYTES if memory_effects else 65536
    max_locals = 16384 if memory_effects else 256 if object_abi else 32
    if len(body)>max_bytes: raise ValueError('Structured record body exceeds budget')
    groups,pos=_u32(body,0,len(body));locals_count=0;local_types=[]
    if groups>32: raise ValueError('Too many record local groups')
    for _ in range(groups):
        n,pos=_u32(body,pos,len(body))
        if pos>=len(body) or body[pos] not in ((0x7f,0x7d,0x7e,0x7c) if object_abi else (0x7f,0x7d) if state_constants else (0x7f,0x7e) if constant_initializers else (0x7f,)): raise ValueError('Unsupported record local type')
        locals_count+=n
        if locals_count>max_locals: raise ValueError('Too many record locals')
        local_types.extend([body[pos]]*n);pos+=1
    code=[];depth=1
    limit = MAX_RECORD_INSTRUCTIONS
    if memory_effects:
        limit = MAX_MEMORY_EFFECT_INSTRUCTIONS
    elif wide_switch:
        limit += MAX_SWITCH_BLOCKS * INSTRUCTIONS_PER_SWITCH_BLOCK
    plain = {0x01,0x05,0x0b,0x0f,0x1a,0x45,0x46,0x47,0x48,0x49,0x4a,0x4b,0x4c,
             0x4d,0x4e,0x4f,0x6a,0x6b,0x6c,0x71,0x72,0x74}
    if state_constants:
        plain.update((0x1b,0x5b,0x5c,0x5d,0x5e,0x5f,0x60,0x73,0x75,0x76,0x8b,0x8c,0x91,
                      0x92,0x93,0x94,0x95,0xb2,0xb3))
    if constant_initializers:
        plain.update((0x88,0xa7))
    if object_abi:
        plain.update(range(0x45,0xc5))
        plain.add(0x00)
    while pos<len(body):
        start=pos
        op=body[pos];pos+=1;args=[]
        if op==0x41 or op==0x42 and (constant_initializers or object_abi):
            bits=32 if op==0x41 else 64;v,pos=_sleb(body,pos,5 if bits==32 else 10)
            if not -(2**(bits-1))<=v<2**(bits-1): raise ValueError('Invalid integer constant')
            args=[v]
        elif op == 0x43 and state_constants:
            if pos+4>len(body):raise ValueError('Truncated f32 constant')
            args=[struct.unpack_from('<I',body,pos)[0]];pos+=4
        elif op == 0x44 and object_abi:
            if pos+8>len(body):raise ValueError('Truncated f64 constant')
            args=[struct.unpack_from('<Q',body,pos)[0]];pos+=8
        elif op==0x0e and object_abi:
            count,pos=_u32(body,pos,len(body))
            if count>(1024 if object_abi else 16):raise ValueError('State dispatch table exceeds budget')
            labels=[]
            for _ in range(count+1):v,pos=_u32(body,pos,len(body));labels.append(v)
            args=[tuple(labels[:-1]),labels[-1]]
        elif op in (0x0c,0x0d,0x10,0x20,0x21,0x22) + ((0x23,0x24) if object_abi else ()):
            v,pos=_u32(body,pos,len(body));args=[v]
        elif op in (0x11,0x28,0x29,0x2a,0x2c,0x2d,0x2e,0x2f,0x36,0x38,0x3a,0x3b) + ((0x2b,0x30,0x31,0x32,0x33,0x34,0x35,0x37,0x39,0x3c,0x3d,0x3e) if object_abi else ()):
            for _ in range(2):v,pos=_u32(body,pos,len(body));args.append(v)
        elif op in (0x02,0x03,0x04):
            if pos>=len(body):raise ValueError('Truncated WASM block type')
            if memory_effects:
                _,pos=_sleb(body,pos,5)
            elif body[pos]==0x40:
                pos+=1
            else:raise ValueError('Only void record control blocks supported')
            depth+=1
        elif memory_effects and op in (0x3f,0x40):
            index,pos=_u32(body,pos,len(body))
            args=[index]
        elif memory_effects and op==0xfc:
            sub,pos=_u32(body,pos,len(body))
            if sub>17:raise ValueError('Unsupported WASM memory extension: '+str(sub))
            args=[sub]
            argc=2 if sub in (8,10,12,14) else int(sub>=9)
            for _ in range(argc):
                operand,pos=_u32(body,pos,len(body));args.append(operand)
        elif op not in plain:
            raise ValueError('Unsupported structured record instruction: '+hex(op))
        if op==0x0b:
            depth-=1
            if depth==0 and pos!=len(body): raise ValueError('Trailing structured record bytes')
        if op!=1:
            code.append((op,*args))
            if spans is not None:spans.append((start,pos))
        if len(code)>limit:raise ValueError('Structured record instruction budget exceeded')
    if depth:raise ValueError('Missing structured function end')
    if not memory_effects and len(code) > MAX_RECORD_INSTRUCTIONS:
        credit = min(len(switch_label_blocks(code)), MAX_SWITCH_BLOCKS)
        if len(code) > MAX_RECORD_INSTRUCTIONS + credit * INSTRUCTIONS_PER_SWITCH_BLOCK:
            raise ValueError('Structured record instruction budget exceeded')
    return code,tuple(local_types) if typed_locals else locals_count


def tree(code, *, max_depth=MAX_CONTROL_DEPTH, wide_switch=False):
    # A compiler nests switch labels even when the case bodies are siblings.
    # Only these exact openers receive separate depth credit, on their own path.
    labels = switch_label_blocks(code) if wide_switch and code.count((0x02,)) >= max_depth else ()
    def seq(pos,depth,case_depth=0):
        if depth>max_depth or case_depth>MAX_SWITCH_BLOCKS:raise ValueError('Structured record nesting exceeded')
        nodes=[]
        while pos<len(code):
            row=code[pos];pos+=1;op=row[0]
            if op in (0x05,0x0b):return nodes,pos,op
            if op in (0x02,0x03,0x04):
                case = pos-1 in labels
                yes,pos,end=seq(pos,depth+int(not case),case_depth+int(case));no=[]
                if end==0x05:
                    if op!=0x04:raise ValueError('Else outside if')
                    no,pos,end=seq(pos,depth+1,case_depth)
                if end!=0x0b:raise ValueError('Missing block end')
                nodes.append((op,yes,no))
            else:nodes.append(row)
        raise ValueError('Missing function end')
    nodes,pos,end=seq(0,0)
    if pos!=len(code)or end!=0x0b:raise ValueError('Malformed structured function')
    return nodes


def entry_reads(body, parameter_count=5):
    """Conservative definite-assignment analysis of original parameter reads."""
    code,local_count=instructions(body);used=set()
    def walk(nodes,assigned):
        assigned=set(assigned)
        for op,*a in nodes:
            if op==0x20 and a[0]<parameter_count and a[0]not in assigned:used.add(a[0])
            elif op in (0x21,0x22):assigned.add(a[0])
            elif op in (0x02,0x03,0x04):
                walk(a[0],assigned)
                if op==0x04:walk(a[1],assigned)
                # Do not infer writes across branch/loop exits (safe overapproximation).
        return assigned
    walk(tree(code),set(range(parameter_count,parameter_count+local_count)))
    return used


def render(e):
    if e.kind in ('value','field','buffer','receiver','stack'):return str(e.value)
    if e.kind=='constant':return str(e.value)
    if e.kind=='add':return '('+integer(e.value[0])+' + '+integer(e.value[1])+')'
    if e.kind=='scale':return '('+integer(e.value[0])+' * '+str(e.value[1])+')'
    raise ValueError('Cannot emit raw pointer or unresolved source expression')


def integer(e):
    if e.type not in ('byte','short','ushort','int','uint'):raise ValueError('Record expression is not i32')
    s=render(e)
    return 'unchecked((int)('+s+'))'if e.type=='uint'else s


def truth(e):return '('+integer(e)+' != 0)'


def address(e,fields,extra=0):
    """Resolve source wasm32 object/array offsets into typed C# lvalues."""
    parts=[];offset=extra
    def split(x):
        nonlocal offset
        if x.kind=='add':split(x.value[0]);split(x.value[1])
        elif x.kind=='constant':offset+=x.value
        else:parts.append(x)
    split(e)
    if len(parts)==1 and parts[0].kind=='receiver'and offset in fields:
        kind,name=fields[offset];return Expr('field','this.@'+name,kind)
    arrays=[x for x in parts if x.kind=='field'and x.type.endswith('[]')]
    if len(arrays)==1 and len(parts)==2 and offset==16:
        array=arrays[0];index=next(x for x in parts if x is not array);kind=array.type[:-2]
        size={'byte':1,'short':2,'ushort':2,'int':4,'uint':4,'float':4,'long':8,'ulong':8,'string':4}.get(kind,4)
        if index.kind=='scale'and index.value[1]==size:index=index.value[0]
        elif size!=1:raise ValueError('Array stride disagrees with source element type')
        return Expr('field',render(array)+'['+integer(index)+']',kind)
    raise ValueError('Unresolved record address or array header/stride')


def load(base,op,alignment,offset,fields):
    value=address(base,fields,offset)
    expected=LOADS.get(value.type,(0x28,2)if value.type.endswith('[]')or '.'in value.type else None)
    if expected!=(op,alignment):raise ValueError('Record load width/signedness differs from source field')
    return value


def index_calls(calls):
    result={}
    for c in calls:result.setdefault((c.kind,c.index,c.type_index if c.kind=='indirect'else 0),[]).append(c)
    return result


def lower(body,fields,buffer_calls,record_calls,direction,*,error_type,buffer_name,version_name,stack_name,call_index=None):
    code,nlocals=instructions(body);nodes=tree(code);count=5+nlocals
    if any(op[0]in(0x20,0x21,0x22)and op[1]>=count for op in code):raise ValueError('Record local outside source ABI')
    if any(op[0]in(0x21,0x22)and op[1]in(0,1)for op in code):raise ValueError('Record receiver/buffer reassignment unsupported')
    locals_={0:Expr('receiver','this','owner'),1:Expr('buffer',buffer_name,'buffer'),2:Expr('value','greaLocal2'),3:Expr('stack',stack_name,'stack'),4:Expr('value','unknownMethodInfo','info')}
    used=entry_reads(body)
    for i in (3,4):
        if i not in used:locals_[i]=Expr('value','greaLocal'+str(i))
    locals_.update({i:Expr('value','greaLocal'+str(i))for i in range(5,count)})
    lines=['int greaLocal2 = unchecked((int)'+version_name+');']+['int greaLocal'+str(i)+' = 0;'for i in range(3,count)]
    operations=[];label_count=0;branch_count=0;loop_count=0
    call_index=index_calls(buffer_calls+record_calls)if call_index is None else call_index
    def call(stack,op,args):
        nonlocal operations
        index=args[0]
        if op==0x11:
            slot=stack.pop()
            if slot.kind!='constant'or args[1]!=0:raise ValueError('Unbound record indirect call')
            matches=call_index.get(('indirect',slot.value,index),[])
        else:matches=call_index.get(('direct',index,0),[])
        if not matches:raise ValueError('Unbound structured record call')
        candidates=[]
        for binding in matches:
            n=5 if isinstance(binding,RecordCall)else 4 if binding.limit else 3
            if len(stack)<n:continue
            a=stack[-n:]
            try:
                if isinstance(binding,RecordCall):
                    if binding.method != ('unpack' if direction=='read' else 'pack'):continue
                    if a[0].type!=binding.owner or a[0].kind!='field'or a[1].kind!='buffer'or binding.uses_info:continue
                    ver='unchecked((uint)('+integer(a[2])+'))';st=render(a[3])if binding.uses_stack and a[3].kind=='stack'else'null'
                    if binding.uses_stack and a[3].kind!='stack':continue
                    expr=render(a[0])+'.'+binding.method+'('+buffer_name+', '+ver+', '+st+')';row=dict(kind='nested-record',owner=binding.owner,method=binding.method,receiver=render(a[0]))
                else:
                    if binding.direction!=direction or a[0].kind!='buffer'or a[-1]!=Expr('constant',0):continue
                    field=address(a[1],fields)if direction=='read'else a[1]
                    if field.kind!='field'or field.type!=binding.field_type:continue
                    arg=('out 'if direction=='read'else'')+render(field)
                    if binding.limit:
                        if a[2].kind!='constant':continue
                        arg+=', '+str(a[2].value)
                    expr=buffer_name+'.'+binding.method+'('+arg+')';row=dict(kind='buffer-field',field=render(field),method=binding.method)
                candidates.append((n,expr,row))
            except ValueError:continue
        unique={repr(x):x for x in candidates}
        if len(unique)!=1:raise ValueError('Ambiguous or mistyped structured record call')
        n,expr,row=next(iter(unique.values()));del stack[-n:];stack.append(Expr('value','(int)'+expr));operations.append(row)
    def emit(seq,labels,localmap):
        nonlocal label_count,branch_count,loop_count
        stack=[]
        for op,*a in seq:
            if op==0x41:stack.append(Expr('constant',a[0]))
            elif op==0x20:stack.append(localmap[a[0]])
            elif op in(0x21,0x22):
                value=stack.pop();s=integer(value);localmap[a[0]]=Expr('value','greaLocal'+str(a[0]));lines.append(render(localmap[a[0]])+' = '+s+';')
                if op==0x22:stack.append(localmap[a[0]])
            elif op in(0x28,0x29,0x2a,0x2c,0x2d,0x2e,0x2f):stack.append(load(stack.pop(),op,a[0],a[1],fields))
            elif op in(0x10,0x11):call(stack,op,a)
            elif op in(0x6a,0x6b,0x6c,0x71,0x72,0x74):
                right,left=stack.pop(),stack.pop()
                if op==0x6a:stack.append(Expr('add',(left,right)))
                elif op==0x74 and right.kind=='constant'and 0<=right.value<=3:stack.append(Expr('scale',(left,1<<right.value)))
                else:
                    symbol={0x6b:'-',0x6c:'*',0x71:'&',0x72:'|',0x74:'<<'}[op];stack.append(Expr('value','unchecked(('+integer(left)+') '+symbol+' ('+integer(right)+'))'))
            elif op==0x45:stack.append(Expr('value','('+integer(stack.pop())+' == 0 ? 1 : 0)'))
            elif 0x46<=op<=0x4f:
                right,left=stack.pop(),stack.pop();unsigned=op in(0x49,0x4b,0x4d,0x4f);fmt=lambda e:'unchecked((uint)('+integer(e)+'))'if unsigned else integer(e)
                symbol={0x46:'==',0x47:'!=',0x48:'<',0x49:'<',0x4a:'>',0x4b:'>',0x4c:'<=',0x4d:'<=',0x4e:'>=',0x4f:'>='}[op];stack.append(Expr('value','(('+fmt(left)+') '+symbol+' ('+fmt(right)+') ? 1 : 0)'))
            elif op in(0x02,0x03,0x04):
                cond=truth(stack.pop())if op==0x04 else None
                if stack:raise ValueError('Nonempty stack at record control boundary')
                label_count+=1;label='greaLabel'+str(label_count);before=dict(localmap);yes=dict(before);no=dict(before)
                if op==0x03:loop_count+=1;lines.append(label+':;')
                if op==0x04:branch_count+=1;lines.append('if '+cond+' {')
                emit(a[0],labels+[label],yes)
                if op==0x04:
                    lines.append('} else {');emit(a[1],labels+[label],no);lines.append('}')
                if op!=0x03:lines.append(label+':;')
                for i in range(count):
                    # Integer locals remain integer through all merges. Entry pointer
                    # arguments cannot merge with newly assigned integers.
                    after=yes[i]if op!=0x04 else yes[i]if yes[i]==no[i]else before[i]
                    if yes[i]!=before[i]and before[i].type not in('int','uint'):
                        raise ValueError('Pointer argument reassigned across control boundary')
                    localmap[i]=after
            elif op in(0x0c,0x0d):
                cond=truth(stack.pop())if op==0x0d else None
                if stack or a[0]>=len(labels):raise ValueError('Invalid record branch target/stack')
                lines.append(('if '+cond+' 'if cond else'')+'goto '+labels[-1-a[0]]+';')
            elif op==0x0f:
                value=stack.pop()
                if stack:raise ValueError('Record return leaves extra stack values')
                lines.append('return ('+error_type+')('+integer(value)+');')
            else:raise ValueError('Unmapped structured record instruction')
        return stack
    try:stack=emit(nodes,[],locals_)
    except (KeyError,IndexError)as error:raise ValueError('Malformed structured record stack/local')from error
    if stack:
        if len(stack)!=1:raise ValueError('Malformed record result stack')
        lines.append('return ('+error_type+')('+integer(stack[0])+');')
    elif not lines[-1].startswith('return '):raise ValueError('Missing structured record result')
    # Remove only unused labels and unused declarations with pure initializers.
    # Source assignments/calls are never removed by this presentation cleanup.
    text='\n'.join(lines)
    labels=set(re.findall(r'\bgoto (greaLabel\d+);',text))
    lines=[line for line in lines if not re.fullmatch(r'greaLabel\d+:;',line)or line[:-2]in labels]
    text='\n'.join(lines)
    lines=[line for line in lines if not (re.match(r'int (greaLocal\d+) = ',line)
           and len(re.findall(r'\b'+re.match(r'int (greaLocal\d+) = ',line)[1]+r'\b',text))==1)]
    return dict(kind='structured-codec',source='\n'.join(lines),operations=operations,loops=loop_count,branches=branch_count)


def initialize(body,fields,helpers,resolve_usage,constructors,empty_constructors=()):
    """Exact fixed-array and nested-object initializer shapes under reviewed ABI."""
    code,_=instructions(body);at=0;usages=set();initializers=[];lines=[]
    if len(code)>=4 and code[0][0]==0x41 and code[1]==(0x2d,0,0)and code[2]==(0x45,)and code[3]==(0x04,):
        flag=code[0][1];at=4
        while at+1<len(code)and code[at][0]==0x41 and code[at+1]==(0x10,helpers.get('initializeMetadata')):
            usages.add(code[at][1]);at+=2
        if not usages or code[at:at+4]!=[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]:
            raise ValueError('Unproved constructor metadata initialization guard')
        at+=4
    def usage(pos):
        if code[pos][0]!=0x41 or code[pos+1]!=(0x28,2,0)or code[pos][1]not in usages:
            raise ValueError('Constructor allocation type was not source-initialized')
        row=resolve_usage(code[pos][1])
        if row['kind']!='type-info':raise ValueError('Allocation requires exact source TypeInfo')
        return row['type']['name']
    while at<len(code)-1:
        if code[at]==(0x20,0)and code[at+1][0]==0x21:
            # Compiler reuses receiver/MethodInfo slots as array loop temporaries.
            receiver=code[at+1][1];pos=at+2
            if code[pos]!=(0x41,0)or code[pos+1][0]!=0x21:raise ValueError('Unknown object-array loop initialization')
            index=code[pos+1][1];pos+=2
            if code[pos:pos+2]!=[(0x03,),(0x20,index)]or code[pos+2][0]!=0x41 or code[pos+3:pos+5]!=[(0x48,),(0x04,)]:
                raise ValueError('Object-array loop bound/control differs')
            size=code[pos+2][1];pos+=5
            if code[pos]!=(0x20,receiver)or code[pos+1][0:2]!=(0x28,2)or code[pos+2][0]!=0x21:raise ValueError('Object-array loop receiver differs')
            field=fields.get(code[pos+1][2]);array_local=code[pos+2][1];pos+=3
            kind=usage(pos)
            if not field or field[0]!=kind+'[]'or not any(r.get('field')==field[1]and r.get('length')==size for r in initializers):
                raise ValueError('Object-array loop does not match a source allocation')
            if code[pos+2]!=(0x10,helpers.get('newObject'))or code[pos+3][0]!=0x21:raise ValueError('Object-array element allocation differs')
            item_local=code[pos+3][1];pos+=4
            if code[pos]==(0x20,item_local)and code[pos+1][0]in(0x20,0x41)and code[pos+2][0]==0x10:
                if constructors.get(code[pos+2][1],{}).get(kind)is not False:raise ValueError('Object-array constructor is not source-bound')
                pos+=3
            elif kind not in empty_constructors:raise ValueError('Omitted array-element constructor is not empty')
            tail=[(0x20,array_local),(0x20,item_local),(0x10,helpers.get('arrayTypeCheck')),
                  (0x20,array_local),(0x20,index),(0x41,2),(0x74,),(0x6a,),(0x20,item_local),(0x36,2,16),
                  (0x20,index),(0x41,1),(0x6a,),(0x21,index),(0x0c,1),(0x0b,),(0x0b,)]
            if code[pos:pos+len(tail)]!=tail:raise ValueError('Object-array store/check/increment differs')
            loop_name='greaElement'+str(len(initializers));lines.append('for (int '+loop_name+' = 0; '+loop_name+' < '+str(size)+'; '+loop_name+'++) this.@'+field[1]+'['+loop_name+'] = new '+kind+'();')
            initializers.append(dict(field=field[1],type=kind+'[]',initializedElements=size));at=pos+len(tail)
        elif code[at]==(0x20,0)and at+5<len(code):
            kind=usage(at+1)
            if not kind.endswith('[]'):
                if (kind not in empty_constructors or code[at+3]!=(0x10,helpers.get('newObject'))
                        or code[at+4][0:2]!=(0x36,2)):
                    raise ValueError('Omitted nested constructor is not source-empty')
                field=fields.get(code[at+4][2])
                if not field or field[0]!=kind:raise ValueError('Nested initializer field differs')
                lines.append('this.@'+field[1]+' = new '+kind+'();');initializers.append(dict(field=field[1],type=kind));at+=5
                continue
            if (not kind.endswith('[]')or code[at+3][0]!=0x41 or code[at+4]!=(0x10,helpers.get('newArray'))
                    or code[at+5][0:2]!=(0x36,2)):
                raise ValueError('Unsupported array initializer shape')
            size=code[at+3][1];field=fields.get(code[at+5][2])
            if not field or field[0]!=kind or not 0<=size<=4096:raise ValueError('Source array type, field or length differs')
            lines.append('this.@'+field[1]+' = new '+kind[:-2]+'['+str(size)+'];');initializers.append(dict(field=field[1],type=kind,length=size));at+=6
        elif code[at][0]==0x41 and at+9<len(code):
            kind=usage(at)
            if code[at+2]!=(0x10,helpers.get('newObject'))or code[at+3][0]!=0x21:raise ValueError('Unsupported nested allocation')
            local=code[at+3][1]
            if local==0 or code[at+4]!=(0x20,local)or code[at+5][0]not in(0x20,0x41)or code[at+6][0]!=0x10:
                raise ValueError('Unsupported nested constructor arguments')
            target=constructors.get(code[at+6][1],{})
            if target.get(kind) is not False:raise ValueError('Nested constructor identity or MethodInfo use differs')
            if code[at+7:at+9]!=[(0x20,0),(0x20,local)]or code[at+9][0:2]!=(0x36,2):raise ValueError('Nested initializer store differs')
            field=fields.get(code[at+9][2])
            if not field or field[0]!=kind:raise ValueError('Nested initializer field differs')
            lines.append('this.@'+field[1]+' = new '+kind+'();');initializers.append(dict(field=field[1],type=kind));at+=10
        else:raise ValueError('Unsupported source record initialization')
    if code[at:]!=[(0x0b,)]or not initializers:raise ValueError('Incomplete record initialization')
    return dict(kind='record-initializer',source='\n'.join(lines),operations=initializers)


def data_initializer(body,fields,helpers,resolve_usage,parameters):
    """Fold source constant packing and typed argument stores, without host calls."""
    code,nlocals=instructions(body,constant_initializers=True);at=0;usages=set()
    if code[:1] and code[0][0]==0x41 and code[1:4]==[(0x2d,0,0),(0x45,),(0x04,)]:
        flag=code[0][1];at=4
        while code[at][0]==0x41 and code[at+1]==(0x10,helpers.get('initializeMetadata')):
            usages.add(code[at][1]);at+=2
        if not usages or code[at:at+4]!=[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]:raise ValueError('Unproved data initializer guard')
        at+=4
    local={0:('this',None)}|{i+1:('argument',(kind,name))for i,(kind,name)in enumerate(parameters)}
    stack=[];lines=[];ops=[]
    for op,*a in code[at:]:
        if op in (0x41,0x42):stack.append(('constant',a[0]&((1<<(32 if op==0x41 else 64))-1)))
        elif op==0x20:
            if a[0]not in local:raise ValueError('Unknown initializer local')
            stack.append(local[a[0]])
        elif op==0x21:
            if a[0]<len(parameters)+2 or a[0]>=len(parameters)+2+nlocals:raise ValueError('Initializer argument reassigned')
            local[a[0]]=stack.pop()
        elif op==0xa7:
            kind,v=stack.pop()
            if kind!='constant':raise ValueError('Nonconstant packed initializer')
            stack.append(('constant',v&0xffffffff))
        elif op==0x88:
            rk,right=stack.pop();lk,left=stack.pop()
            if rk!='constant'or lk!='constant':raise ValueError('Nonconstant initializer shift')
            stack.append(('constant',(left&0xffffffffffffffff)>>(right&63)))
        elif op==0x28:
            kind,v=stack.pop()
            if kind!='constant'or a!=[2,0]or v not in usages:raise ValueError('Unproved initializer literal pointer')
            literal=resolve_usage(v)
            if literal['kind']!='string-literal':raise ValueError('Initializer is not a source string literal')
            stack.append(('string',literal['text']))
        elif op==0x36:
            value=stack.pop();base=stack.pop()
            if base!=('this',None)or a[0]!=2 or a[1]not in fields:raise ValueError('Initializer store is not a source field')
            kind,name=fields[a[1]];category,v=value
            if category=='argument':
                if v[0]!=kind:raise ValueError('Initializer parameter type differs')
                expr=v[1]
            elif category=='string'and kind=='string':expr=json.dumps(v,ensure_ascii=True)
            elif category=='constant'and kind in ('int','uint','float'):
                v&=0xffffffff
                if kind=='float':
                    number=struct.unpack('<f',struct.pack('<I',v))[0]
                    if not math.isfinite(number):raise ValueError('Nonfinite field initializer unsupported')
                    expr=format(number,'.9g')
                    if '.'not in expr and 'e'not in expr:expr+='.0'
                    expr+='f'
                else:expr=str(v if kind=='uint'or v<2**31 else v-2**32)+('u'if kind=='uint'else'')
            elif category=='constant'and v==0 and kind=='string':expr='null'
            else:raise ValueError('Unsupported initializer field value')
            lines.append('this.@'+name+' = '+expr+';');ops.append(dict(field=name,type=kind,expression=expr))
        elif op==0x0b:
            if stack:raise ValueError('Initializer leaves source stack values')
        else:raise ValueError('Unsupported data initializer instruction')
    return dict(kind='data-initializer',source='\n'.join(lines),operations=ops)


def array_touches(body,fields):
    """Preserve source residual array loads after empty child calls were inlined."""
    code,nlocals=instructions(body);at=0;lines=[];operations=[]
    while at<len(code)-1:
        if code[at]!=(0x41,0)or code[at+1][0]!=0x21:raise ValueError('Unknown void record operation')
        index=code[at+1][1];pos=at+2
        if index==0 or index>=2+nlocals or code[pos:pos+2]!=[(0x03,),(0x20,index)]or code[pos+2][0]!=0x41:
            raise ValueError('Unknown array touch loop')
        length=code[pos+2][1];pos+=3
        if not 0<=length<=4096 or code[pos:pos+3]!=[(0x48,),(0x04,),(0x20,0)]or code[pos+3][0:2]!=(0x28,2):
            raise ValueError('Unknown array touch condition/field')
        field=fields.get(code[pos+3][2]);pos+=4
        if not field or not field[0].endswith('[]')or field[0][:-2]in ('byte','short','ushort','long','ulong'):
            raise ValueError('Array touch source type differs')
        tail=[(0x20,index),(0x41,2),(0x74,),(0x6a,),(0x28,2,16),(0x1a,),
              (0x20,index),(0x41,1),(0x6a,),(0x21,index),(0x0c,1),(0x0b,),(0x0b,)]
        if code[pos:pos+len(tail)]!=tail:raise ValueError('Array touch body differs')
        var='greaElement'+str(len(operations));lines.append('for (int '+var+' = 0; '+var+' < '+str(length)+'; '+var+'++) { _ = this.@'+field[1]+'['+var+']; }');operations.append(dict(field=field[1],length=length));at=pos+len(tail)
    if code[at:]!=[(0x0b,)]or not operations:raise ValueError('Incomplete array touch method')
    return dict(kind='array-touch',source='\n'.join(lines),operations=operations)


def copy_fields(body,fields,helpers,resolve_usage,owner,parameter,empty_constructors):
    """Source ref-target allocation plus ordered same-field bit copies only."""
    code,_=instructions(body);at=0
    if code[0][0]!=0x41 or code[1:4]!=[(0x2d,0,0),(0x45,),(0x04,)]:raise ValueError('Copy lacks source type initialization')
    flag=code[0][1]
    if code[4][0]!=0x41:raise ValueError('Copy type address missing')
    usage=code[4][1];prefix=[(0x10,helpers.get('initializeMetadata')),(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]
    if code[5:10]!=prefix:raise ValueError('Copy metadata guard differs')
    info=resolve_usage(usage)
    if info['kind']!='type-info'or info['type']['name']!=owner or owner not in empty_constructors:raise ValueError('Copy target allocation is not source-empty owner')
    at=10
    if code[at:at+2]!=[(0x20,1),(0x28,2,0)]or code[at+2][0]!=0x21:raise ValueError('Copy target must be ref parameter')
    target=code[at+2][1];at+=3
    if target in (0,1)or target>=3:raise ValueError('Unexpected copy target local')
    null_case=[(0x20,target),(0x45,),(0x04,),(0x20,1),(0x41,usage),(0x28,2,0),(0x10,helpers.get('newObject')),
               (0x36,2,0),(0x20,1),(0x28,2,0),(0x21,target),(0x0b,)]
    if code[at:at+len(null_case)]!=null_case:raise ValueError('Copy allocation/null branch differs')
    at+=len(null_case);lines=['if ('+parameter+' == null) '+parameter+' = new '+owner+'();'];operations=[]
    widths={'byte':((0x2d,0),(0x3a,0)),'short':((0x2f,1),(0x3b,1)),'ushort':((0x2f,1),(0x3b,1)),
            'int':((0x28,2),(0x36,2)),'uint':((0x28,2),(0x36,2)),'float':((0x2a,2),(0x38,2)),'string':((0x28,2),(0x36,2))}
    while at<len(code)-1:
        if code[at:at+2]!=[(0x20,target),(0x20,0)]or len(code[at+2])!=3 or len(code[at+3])!=3:raise ValueError('Copy is not an ordered source field store')
        read,write=code[at+2:at+4];field=fields.get(read[2])
        if not field or read[2]!=write[2]or widths.get(field[0])!=(read[:2],write[:2]):raise ValueError('Copy field type/offset/width differs')
        lines.append(parameter+'.@'+field[1]+' = this.@'+field[1]+';');operations.append(dict(field=field[1],type=field[0]));at+=4
    if code[at:]!=[(0x0b,)]or not operations:raise ValueError('Incomplete field copy')
    return dict(kind='record-copy',source='\n'.join(lines),operations=operations)
