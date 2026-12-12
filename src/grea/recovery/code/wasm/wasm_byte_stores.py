"""Prove a sequence of subfield zero writes in one straight-line WASM block."""
from bisect import bisect_right

SIZES = {'bool':1, 'byte':1, 'sbyte':1, 'char':2, 'short':2, 'ushort':2, 'int':4, 'uint':4}
STORE_BYTES = {0x3a:1, 0x3b:2, 0x36:4}
PURE = {0x20, 0x21, 0x22, 0x41, 0x42, 0xa7, 0x76, 0x88}


def split_field_clear(nodes, first, layout):
    """Return the exact writes covering the first split field. Every intervening access
    must be a known scalar store to the same receiver. A call, read or branch ends the proof.
    """
    if not layout or nodes[first][0] not in (0x3a,0x3b):
        return None
    offsets = sorted(layout)
    def member_at(offset, width):
        pos = bisect_right(offsets,offset)-1
        if pos < 0:
            return None
        at = offsets[pos]
        f = layout[at]
        size = SIZES.get(f['storage'])
        if (not size or f.get('offset')!=at or at%size or offset+width>at+size or
                pos+1<len(offsets) and offsets[pos+1]<at+size or
                f.get('metadataFieldIndex') is None or f.get('declaringTypeIndex') is None or
                any(f.get(k) for k in ('sourceExplicitLayout','sourceFieldReadonly','sourceFieldVolatile',
                    'byRef','eventBackingField','targetApiAdapter','getter','callSetter','valueSetter',
                    'accessViaSourceSetter','enumUnderlying'))):
            return None
        return at,size

    target = member_at(nodes[first][2],STORE_BYTES[nodes[first][0]])
    if not target or target[1]<=STORE_BYTES[nodes[first][0]]:
        return None
    start = first
    while start>max(0,first-192) and (nodes[start-1][0] in PURE or nodes[start-1][0] in STORE_BYTES):
        start-=1
    stack, locals_ = [], {}
    writes, covered, receiver = [], 0, None
    def pop():
        return stack.pop() if stack else None
    for i in range(start,min(len(nodes),first+192)):
        op,*args = nodes[i]
        if op in (0x41,0x42):
            bits=32 if op==0x41 else 64
            stack.append((bits,args[0] % (1<<bits)))
        elif op==0x20:
            stack.append(locals_.get(args[0],('local',args[0])))
        elif op in (0x21,0x22):
            if receiver==('local',args[0]):
                break
            value=pop()
            locals_[args[0]]=value if value and value[0] in (32,64) else ('local',args[0])
            if op==0x22:
                stack.append(value)
        elif op==0xa7:
            value=pop()
            stack.append((32,value[1]&0xffffffff) if value and value[0]==64 else None)
        elif op in (0x76,0x88):
            shift,value=pop(),pop()
            bits=32 if op==0x76 else 64
            stack.append((bits,value[1]>>(shift[1] % bits)) if value and shift and
                         value[0]==shift[0]==bits else None)
        elif op in STORE_BYTES:
            value,address=pop(),pop()
            if i<first:
                continue
            width=STORE_BYTES[op]
            if (not address or address[0]!='local' or receiver and receiver!=address or
                    not value or value[0]!=32 or value[1] % (1<<(8*width)) or args[0]>width.bit_length()-1):
                break
            receiver=address
            member=member_at(args[1],width)
            if not member:
                break
            if member==target:
                covered |= ((1<<width)-1)<<(args[1]-target[0])
                writes.append((i,args[1],width))
                if covered==(1<<target[1])-1:
                    return target[0], writes
        else:
            break
    return None
