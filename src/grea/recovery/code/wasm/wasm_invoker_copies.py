"""Bounded symbolic byte provenance for an invoker-local value copy.

Only typed loads, disjoint frame writes and lossless byte packing are accepted.
No source instruction is executed. The consumer must prove that every copied
byte belongs to the entire original by-value parameter, not a ref/out target."""


def direct_value_copy(body, signature):
    """Identify a direct wrapper which replaces only by-value pointers with private copies."""
    from .wasm_record_structures import instructions
    from .wasm_state_frames import extract

    if len(body) > 192 or signature['results'] or not 1 <= len(signature['params']) <= 16:
        return None
    try:
        rows, _ = instructions(body, object_abi=True, typed_locals=True, state_constants=True)
        if rows[-2:] == [(0x0f,), (0x0b,)]:
            rows = rows[:-2] + [(0x0b,)]
        if (sum(r[0] == 0x23 for r in rows) != 1 or sum(r[0] == 0x24 for r in rows) != 2
                or len(rows) < 11 or rows[-6][0] != 0x10):
            return None
        code, frame = extract(rows)
    except (ValueError, IndexError):
        return None
    count = len(signature['params'])
    if not frame or frame['local'] < count:
        return None
    proof = copy_tail(code, 0, {n: ('param', n) for n in range(count)}, range(count), None, frame, direct=True)
    return dict(proof, frame=frame) if proof and proof['copies'] else None


def _dispatch_arguments(values, lead, writes, frame):
    """Account for every forwarded parameter and each byte stored in the private frame."""
    copied = []
    literals = []
    used = set()
    forwarded = 0
    for position, value in enumerate(values):
        if value[0] == 'constant':
            literals.append(dict(leadIndex=position, opcode=value[2], value=value[1]))
            continue
        if forwarded == len(lead):
            return None
        parameter = lead[forwarded]
        forwarded += 1
        if value == ('param', parameter):
            continue
        if not frame or value[0] != 'frame':
            return None
        start = value[1]
        size = 0
        while writes.get(start+size) == ('source', parameter, size):
            size += 1
        occupied = range(start, start+size)
        if not size or not used.isdisjoint(occupied):
            return None
        used.update(occupied)
        copied.append(dict(leadIndex=position, sourceParameter=parameter, bytes=size))
    if forwarded != len(lead):
        return None

    # A second, unpassed private range is harmless only when it contains an
    # entire copy of one of the values actually passed to the registered call.
    by_parameter = {copy['sourceParameter']: copy for copy in copied}
    remaining = writes.keys() - used
    while remaining:
        start = min(remaining)
        origin = writes[start]
        if not isinstance(origin, tuple) or origin[2] != 0:
            return None
        copy = by_parameter.get(origin[1])
        if copy is None:
            return None
        extent = range(start, start+copy['bytes'])
        if any(at not in remaining or writes[at] != ('source', origin[1], at-start) for at in extent):
            return None
        copy.setdefault('duplicateFrameOffsets', []).append(start)
        remaining.difference_update(extent)
    result = dict(copies=copied)
    if literals:
        result['literals'] = literals
    return result


def copy_tail(code,pos,env,lead,data,frame,*,direct=False):
    env=dict(env);stack=[];writes={};reads=set()
    if frame:
        if frame['local']in env:return None
        env[frame['local']]=('frame',0)
    def address(v):
        if v[0]=='param':return ('param',v[1],0)
        if v[0]in ('frame','arg-address'):return v
        raise ValueError('unknown address')
    def plus(v,n):
        if v[0]=='param':return ('arg-address',v[1],n)
        if v[0]=='arg-address':return (v[0],v[1],v[2]+n)
        if v[0]=='frame':return ('frame',v[1]+n)
        raise ValueError('unknown address addition')
    try:
        for j in range(pos,len(code)):
            r=code[j];op=r[0]
            if op==0x20:stack.append(env[r[1]])
            elif op in (0x21,0x22):
                value=stack.pop()
                if frame and r[1]==frame['local']:return None
                env[r[1]]=value
                if op==0x22:stack.append(value)
            elif op in (0x41,0x42):stack.append(('constant',r[1],op))
            elif op==0x6a:
                b=stack.pop();a=stack.pop()
                if b[0]!='constant' or b[2]!=0x41:return None
                stack.append(plus(a,b[1]))
            elif op in (0x28,0x29,0x2a,0x2b):
                v=stack.pop();width=8 if op in (0x29,0x2b)else 4
                if r[1]not in (2,3)or r[1]> (3 if width==8 else 2):return None
                if v==('data',)and op==0x28 and r[1]==2 and r[2]in (0,4):stack.append(('function'if r[2]==0 else'method',))
                else:
                    a=address(v)
                    if a[0]not in ('param','arg-address'):return None
                    at=a[2]+r[2]
                    if at<0 or at+width>128:return None
                    sources=tuple(('source',a[1],at+n)for n in range(width))
                    if direct:reads.update(sources)
                    stack.append(('bits',sources))
            elif op==0xad:
                v=stack.pop()
                if v[0]!='bits'or len(v[1])!=4:return None
                stack.append(('bits',v[1]+(0,)*4))
            elif op==0x86:
                count=stack.pop();v=stack.pop()
                if count!=('constant',32,0x42)or v[0]!='bits'or len(v[1])!=8:return None
                stack.append(('bits',(0,)*4+v[1][:4]))
            elif op==0x84:
                b=stack.pop();a=stack.pop()
                if a[0]!=b[0]or a[0]!='bits'or len(a[1])!=len(b[1]):return None
                merged=[]
                for x,y in zip(a[1],b[1]):
                    if x!=0 and y!=0:return None
                    merged.append(x or y)
                stack.append(('bits',tuple(merged)))
            elif op in (0x36,0x37,0x38,0x39):
                value=stack.pop();a=stack.pop();width=8 if op in (0x37,0x39)else 4
                if not frame or a[0]!='frame'or value[0]!='bits'or len(value[1])!=width or r[1]not in (2,3)or r[1]>(3 if width==8 else 2):return None
                at=a[1]+r[2]
                if at<0 or at+width>frame['size']or any(at+n in writes for n in range(width)):return None
                for n,v in enumerate(value[1]):writes[at+n]=v
            elif op==0x10 and direct:
                if code[j+1:] not in ([(0x0b,)],[(0x0f,),(0x0b,)]):return None
                arguments = _dispatch_arguments(stack, lead, writes, frame)
                if not arguments or arguments.get('literals') or reads!=set(writes.values()):return None
                return dict(functionIndex=r[1], **arguments)
            elif op==0x11 and not direct:
                if r[2]!=0 or code[j+1:]not in ([(0x0b,)],[(0x0f,),(0x0b,)]):return None
                if stack[-2:]!=[('method',),('function',)]:return None
                arguments = _dispatch_arguments(stack[:-2], lead, writes, frame)
                return dict(typeIndex=r[1], **arguments) if arguments is not None else None
            else:return None
    except (KeyError,IndexError,ValueError):return None
    return None
