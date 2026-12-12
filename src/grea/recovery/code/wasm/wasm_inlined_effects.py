"""Recognise a straight-line method the compiler inlined, by what it does to its receiver.

LLVM inlines short instance methods and then reorders and shares their instructions, so the caller
rarely contains the callee's instructions verbatim. When the method only reads and writes fields of
`this` and computes with pure integer or float operators, its meaning is a finite summary:

    stores  {field -> value expression over the receiver's fields at entry}
    result  value expression, when the method returns one

The same summary is computed for a run of caller instructions that starts at a read of the receiver.
Equal summaries mean the run is one call of the method. Expressions are compared after operands of
commutative operators are put in a fixed order; nothing else is rewritten.

A summary is refused when it meets a call, control flow, a global, an access through any pointer
other than the receiver, a narrow or overlapping re-read of a stored field, or a value that does not
come from the receiver or a constant.
"""

LOADS = {0x28: 4, 0x29: 8, 0x2A: 4, 0x2B: 8, 0x2C: 1, 0x2D: 1, 0x2E: 2, 0x2F: 2}
STORES = {0x36: 4, 0x37: 8, 0x38: 4, 0x39: 8, 0x3A: 1, 0x3B: 2}
# A full-width store read back by the load of the same type yields the stored value.
READS_BACK = {0x36: 0x28, 0x37: 0x29, 0x38: 0x2A, 0x39: 0x2B}
CONSTANTS = (0x41, 0x42, 0x43, 0x44)
UNARY = {0x45, 0x50, 0x67, 0x68, 0x69, 0x79, 0x7A, 0x7B, 0x8B, 0x8C, 0x99, 0x9A, 0xA7, 0xAC, 0xAD}
COMMUTATIVE = {0x6A, 0x6C, 0x71, 0x72, 0x73, 0x46, 0x47, 0x7C, 0x7E, 0x83, 0x84, 0x85, 0x51, 0x52,
               0x92, 0x94, 0xA0, 0xA2, 0x5B, 0x5C, 0x61, 0x62}
# Division and remainder can trap; they are part of the meaning and compared like any operator.
BINARY = COMMUTATIVE | set(range(0x48, 0x50)) | set(range(0x53, 0x5B)) | set(range(0x5D, 0x61)) | set(range(0x63, 0x67)) | {
    0x6B, 0x6D, 0x6E, 0x6F, 0x70, 0x74, 0x75, 0x76, 0x77, 0x78, 0x7D, 0x7F, 0x80, 0x81, 0x82, 0x86, 0x87, 0x88,
    0x93, 0x95, 0xA1, 0xA3}
THIS = ('this',)
NULLABLE_BOOLEAN_STORE = 0x110
WIDE_NULLABLE_FIELD_STORE = 0x121


def private_nullable_store(code, frame, initialized):
    """Replace a private two-byte constructor temporary used only for its final field store."""
    get = (0x20, frame['local'])
    uses = [i for i, row in enumerate(code) if row == get]
    if len(uses) != 4:
        return code
    i = uses[0]
    if uses != [i, i+6, i+9, i+13] or i+16 > len(code):
        return code
    clear, metadata, value, receiver, load, store = (code[i+k] for k in (2,3,10,12,14,15))
    if clear[:2] != (0x3b,1) or code[i+1] != (0x41,0):
        return code
    at = clear[2]
    if (not 0 <= at <= frame['size']-2 or at%2 or metadata[0] != 0x41 or metadata[1] not in initialized
            or code[i+4:i+6] != [(0x28,2,0),(0x1a,)] or code[i+7:i+9] != [(0x41,1),(0x3a,0,at)]
            or code[i+11] != (0x3a,0,at+1) or load != (0x2f,1,at) or store[:2] != (0x3b,1)
            or receiver[0] != 0x20 or value[0] not in (0x20,0x41) or value[0] == 0x41 and value[1] not in (0,1)):
        return code
    return code[:i] + [receiver, value, (NULLABLE_BOOLEAN_STORE, metadata[1], at, store[2])] + code[i+16:]


def private_wide_nullable_store(code, frame, initialized):
    """Fold a private 16-byte Nullable temporary after checking both lanes of the final copy."""
    get = (0x20, frame['local'])
    uses = [index for index, row in enumerate(code) if row == get]
    if len(uses) != 6:
        return code
    start = uses[0]
    head = code[start:start+13]
    if len(head) != 13 or frame['size'] < 16 or head[2][:2] != (0x37, 3):
        return code
    offset = head[2][2] - 8
    metadata = head[6]
    if (offset < 0 or offset % 8 or offset + 16 > frame['size']
            or metadata[0] != 0x41 or metadata[1] not in initialized
            or head != [get, (0x42, 0), (0x37, 3, offset+8), get, (0x42, 0), (0x37, 3, offset),
                        metadata, (0x28, 2, 0), (0x1a,), get, (0x41, 1), (0x3a, 0, offset), get]):
        return code
    value_start = start + 13
    if value_start >= len(code) or code[value_start][0] not in (0x20, 0x42, 0x44):
        return code
    store = value_start + 1
    if code[store:store+1] in ([(0xac,)], [(0xad,)], [(0xb7,)], [(0xb8,)]):
        store += 1
    tail = code[store:store+9]
    if (len(tail) != 9 or tail[0] not in ((0x37, 3, offset+8), (0x39, 3, offset+8))
            or tail[1][0] != 0x20 or tail[8][:2] != (0x37, 3)
            or uses != [start, start+3, start+9, start+12, store+2, store+6]):
        return code
    receiver, destination = tail[1], tail[8][2]
    if tail[1:] != [receiver, get, (0x29, 3, offset+8), (0x37, 3, destination+8),
                    receiver, get, (0x29, 3, offset), (0x37, 3, destination)]:
        return code
    marker = (WIDE_NULLABLE_FIELD_STORE, metadata[1], offset, destination, tail[0][0])
    return code[:start] + [receiver, *code[value_start:store], marker] + code[store+9:]


class _Refused(Exception):
    pass


class _Machine:
    """Symbolic execution of straight-line instructions over one receiver."""

    def __init__(self, local, temporary):
        self.local, self.temporary, self.stack, self.stores, self.written = local, temporary, [], {}, {}

    def pop(self):
        if not self.stack:
            raise _Refused
        return self.stack.pop()

    def step(self, row):
        op = row[0]
        if op == 0x20:
            self.stack.append(self.local(row[1], self.written))
        elif op in (0x21, 0x22):
            value = self.pop()
            if not self.temporary(row[1]):
                raise _Refused
            self.written[row[1]] = value
            if op == 0x22:
                self.stack.append(value)
        elif op in CONSTANTS:
            self.stack.append(('const', op, row[1]))
        elif op in LOADS:
            if self.pop() != THIS:
                raise _Refused
            self.stack.append(self.read(op, row[1], row[2]))
        elif op in STORES:
            value = self.pop()
            if self.pop() != THIS:
                raise _Refused
            offset, size = row[2], STORES[op]
            for (other, other_op, _), _value in self.stores.items():
                if other != offset and other < offset + size and offset < other + STORES[other_op]:
                    raise _Refused
            if any(other == offset and other_op != op for other, other_op, _ in self.stores):
                raise _Refused
            self.stores[offset, op, row[1]] = value
        elif op in UNARY:
            self.stack.append(('op', op, self.pop()))
        elif op in BINARY:
            right, left = self.pop(), self.pop()
            if op in COMMUTATIVE and repr(right) < repr(left):
                left, right = right, left
            self.stack.append(('op', op, left, right))
        elif op == 0x1A:
            self.pop()
        else:
            raise _Refused

    def read(self, op, align, offset):
        size = LOADS[op]
        for (other, store_op, _), value in self.stores.items():
            if other < offset + size and offset < other + STORES[store_op]:
                if other == offset and READS_BACK.get(store_op) == op:
                    return value
                raise _Refused
        return ('field', offset, op, align)


def _trivial(result):
    """A bare field read is an ordinary accessor, bound elsewhere; `this` or a constant proves nothing."""
    return result is None or result[0] in ('field', 'this', 'const')


def method_effect(code, parameter_count=0):
    """Summary of a whole method body (metadata guard removed), or None when it is not straight-line.

    Local 0 is `this`. The entry value of an explicit parameter or of the hidden MethodInfo parameter
    may not be read; the MethodInfo slot is often reused as a temporary after the compiler's local
    coalescing, which is an ordinary write followed by reads.
    """
    rows = [tuple(r) for r in code]
    while rows and rows[-1] in ((0x0B,), (0x0F,)):
        rows.pop()

    def local(index, written):
        if index == 0:
            return THIS
        if index not in written:
            raise _Refused
        return written[index]

    machine = _Machine(local, lambda index: index > parameter_count)
    try:
        for row in rows:
            machine.step(row)
    except _Refused:
        return None
    if len(machine.stack) > 1:
        return None
    result = machine.stack[0] if machine.stack else None
    if not machine.stores and _trivial(result):
        return None
    return dict(stores=dict(machine.stores), result=result)


def inlined_region(rows, start, receiver_local, effects):
    """The longest run rows[start:start+width] whose summary equals exactly one of `effects`.

    The receiver value is already on the operand stack at rows[start]; `receiver_local` is the local
    it was read from, so later reads of that local are the same object. `effects` is a list of
    (summary, target). Returns (target, width, temporaries) or None; `temporaries` are the rows that
    write a local inside the run, whose values must not be used outside it.
    """
    def local(index, written):
        if index == receiver_local:
            return THIS
        if index not in written:
            raise _Refused
        return written[index]

    machine = _Machine(local, lambda index: index != receiver_local)
    machine.stack.append(THIS)
    found = None
    for width, row in enumerate(rows[start:], 1):
        if row[0] in (0x02, 0x03, 0x04):
            break
        try:
            machine.step(tuple(row))
        except _Refused:
            break
        if len(machine.stack) > 1:
            continue
        result = machine.stack[0] if machine.stack else None
        if not machine.stores and _trivial(result):
            continue
        hits = [target for effect, target in effects if effect['stores'] == machine.stores and effect['result'] == result]
        if hits:
            found = (hits, width)
    if not found:
        return None
    hits, width = found
    if len({target['metadataMethodIndex'] for target in hits}) != 1:
        return None
    region = rows[start:start + width]
    return hits[0], width, [row for row in region if row[0] in (0x21, 0x22)]


def prefixed_store_body(code, accessible, parameter_count):
    """Split off a literal local initialization in a void straight-line write to private state.

    Matching the initialization *and* the tail in the caller preserves the literal, receiver,
    local identity and write order. The tail cannot write a local that escapes the match.
    """
    if (len(code) < 6 or code[0][0] not in (0x41,0x42) or code[1][0]!=0x21
            or code[1][1]<=parameter_count or code[2]!=(0x20,0) or code[-1]!=(0x0b,)
            or any(r[0] not in (*STORES,0x20,0x41,0x42,0xa7,0x76,0x88) for r in code[2:-1])):
        return None
    effect = method_effect(code,parameter_count)
    if effect and effect['result'] is None and any(at not in accessible for at,_,_ in effect['stores']):
        return code[:2], code[2:]
    return None


def field_update(code, accessible):
    """One unchecked Int32 receiver-field operation with an immediate, writing back to the same word."""
    if (len(code) == 7 and code[0] == code[1] == (0x20, 0) and code[2][:2] == (0x28, 2)
            and code[2][2] not in accessible and code[3][0] == 0x41 and code[4] in ((0x6a,), (0x6b,), (0x71,), (0x72,), (0x73,))
            and code[5] == (0x36, 2, code[2][2]) and code[6] == (0x0b,)):
        return dict(offset=code[2][2], opcode=code[4][0], immediate=code[3][1])
    return None


def equivalent_store_target(candidates):
    """An inlined sequence may have several names for byte-identical, unconditional private writes, or for one
    getter body (ICF folds `id => _id | counter << 16` and `uniqueId => ...` into one function)."""
    if (all(c.get('propertyKind')=='get' and not c.get('parameters') and not c.get('propertyIndexParameters')
            and c['result']['identity']!='void' for c in candidates)
            and len({c['result']['identity'] for c in candidates})==1):
        kind='equivalentGetterMethods'
    elif not all(not c.get('parameters') and c['result']['identity']=='void'
                 and not c.get('propertyKind') and not c.get('eventAccessor') for c in candidates):
        return None
    elif all(c.get('literalPrefix') for c in candidates):
        kind='equivalentConstantStoreMethods'
    elif candidates[0].get('fieldUpdate') and all(c.get('fieldUpdate')==candidates[0]['fieldUpdate'] for c in candidates):
        kind='equivalentFieldUpdateMethods'
    else:
        return None
    identities={(c['receiverTypeIndex'],c['evidence']['segmentSha256'],c['evidence']['functionIndex'],
                 c['evidence']['sha256']) for c in candidates}
    if len(identities)!=1:
        return None
    ordered=sorted(candidates,key=lambda c:c['metadataMethodIndex'])
    aliases=[dict(metadataMethodIndex=c['metadataMethodIndex'],functionIndex=c['evidence']['functionIndex']) for c in ordered]
    proof=dict(ordered[0]['evidence'],**{kind:aliases})
    if kind=='equivalentFieldUpdateMethods':
        proof['fieldUpdate']=ordered[0]['fieldUpdate']
    return dict(ordered[0],evidence=proof)


def selected_field_stores(code, accessible, count):
    """A literal, the original receiver flag and an argument select whether to write a group of fields."""
    if (len(code)<11 or code[0][0]!=0x41 or code[1]!=(0x20,0) or code[2][:2]!=(0x2d,0)
            or code[2][2] in accessible or code[3][0]!=0x20 or not 1<=code[3][1]<=count
            or code[4:6]!=[(0x1b,),(0x04,)] or code[-2:]!=[(0x0b,),(0x0b,)]):
        return False
    body=code[6:-2]
    if len(body)%3 or not body:
        return False
    inputs={code[3][1]}
    for receiver,argument,store in zip(body[::3],body[1::3],body[2::3]):
        if (receiver!=(0x20,0) or argument[0]!=0x20 or not 1<=argument[1]<=count
                or store[0] not in (0x36,0x38,0x3a,0x3b) or store[2]<8):
            return False
        inputs.add(argument[1])
    return inputs==set(range(1,count+1))


def guarded_field_setter(code, accessible):
    """An instance method compares its argument with the same word it conditionally writes."""
    if (len(code)!=10 or code[:2]!=[(0x20,1),(0x20,0)] or code[2][:2]!=(0x28,2)
            or not 0x46<=code[3][0]<=0x4f):
        return False
    _,align,offset=code[2]
    return offset not in accessible and code[4:]==[
        (0x04,),(0x20,0),(0x20,1),(0x36,align,offset),(0x0b,),(0x0b,)]


def inverse_field_comparison(code, accessible):
    """Complement of an original comparison of a private i32 field and an argument."""
    if (len(code)!=5 or code[0]!=(0x20,0) or code[1][:2]!=(0x28,2) or
            code[1][2] in accessible or code[2]!=(0x20,1) or code[4]!=(0x0b,)):
        return None
    # Equality is sign independent. Relational complements preserve signedness.
    return {0x46:0x47,0x47:0x46,0x48:0x4e,0x49:0x4f,0x4a:0x4c,0x4b:0x4d,
            0x4c:0x4a,0x4d:0x4b,0x4e:0x48,0x4f:0x49}.get(code[3][0])


def nonzero_field_load(code):
    """A getter returns exactly whether one i32 field load from its receiver is nonzero."""
    body = code[:-2] if code[-2:] == [(0x0f,), (0x0b,)] else code[:-1]
    if (code[-1:] == [(0x0b,)] and len(body) == 4 and body[0] == (0x20, 0)
            and body[1][0] in (0x28, 0x2c, 0x2d, 0x2e, 0x2f)
            and body[2:] in ([(0x41, 0), (0x47,)], [(0x45,), (0x45,)])):
        return body[1]


def nullable_member_loads(code):
    """A managed reference reader that returns null when its intermediate link is null."""
    if len(code)!=13 or code[0]!=(0x20,0) or code[1][:2]!=(0x28,2) or code[2][0]!=0x21:
        return None
    read=(0x20,code[2][1])
    if (code[3:10]==[read,(0x45,),(0x04,),(0x41,0),(0x0f,),(0x0b,),read]
            and code[10][:2]==(0x28,2) and code[11:]==[(0x0f,),(0x0b,)]):
        return code[1],code[10]


def nullable_return_width(rows, start, loads):
    """The branch writes its result on both paths and returns it immediately."""
    region=rows[start:start+6]
    if len(region)!=6 or region[0]!=loads[0] or region[1][0]!=0x21 or region[4][0]!=0x20 or region[5]!=(0x0f,):
        return 0
    link=(0x20,region[1][1])
    write=(0x21,region[4][1])
    yes,no=[link,loads[1],write],[(0x41,0),write]
    return 5 if region[2]==link and region[3]==(0x04,yes,no) else 0


def preceding_i32_constant(rows, end):
    """Evaluate the last i32 operand within this basic block, including a local's last literal write."""
    floor = max(0,end-32)
    def operand(pos, depth):
        if pos <= floor or depth > 8:
            raise ValueError
        op,*args = rows[pos-1]
        if op in (0x41,0x42):
            width = 32 if op==0x41 else 64
            return args[0] % (1<<width),width,pos-1
        if op==0x20:
            for n in range(pos-2,floor-1,-1):
                previous = rows[n]
                if previous[0] in (0x00,0x02,0x03,0x04,0x0c,0x0d,0x0e,0x0f):
                    break
                if previous[0] in (0x21,0x22) and previous[1]==args[0]:
                    value,width,_ = operand(n,depth+1)
                    return value,width,pos-1
        if op==0xa7:
            value,width,n = operand(pos-1,depth+1)
            if width==64:
                return value & 0xffffffff,32,n
        if op in (0x76,0x88):
            shift,width,n = operand(pos-1,depth+1)
            value,left_width,n = operand(n,depth+1)
            if left_width==width==(32 if op==0x76 else 64):
                return value >> (shift % width),width,n
        raise ValueError
    try:
        value,width,_ = operand(end,0)
    except ValueError:
        return None
    return value if width==32 else None


def short_circuit_getter(code, accessible):
    """A parameterless boolean getter with a single result local and private receiver reads."""
    if (len(code)<11 or code[:1]!=[(0x41,0)] or code[1][0]!=0x21 or code[1][1]==0
            or code[2:4]!=[(0x02,),(0x20,0)] or code[4][0] not in LOADS or code[4][2] in accessible):
        return False
    result = code[1][1]
    if code[-4:]!=[(0x21,result),(0x0b,),(0x20,result),(0x0b,)]:
        return False
    return all(r in ((0x20,0),(0x0d,0)) or r[0] in LOADS or r[0] in (0x41,0x45,0x46,0x47)
               for r in code[3:-4]) and (0x0d,0) in code[3:-4]


def conjunction_getter(code, accessible):
    """Two i32 receiver reads: return false on a zero first field, else test the second."""
    if (len(code)==12 and code[0]==code[7]==(0x20,0) and code[1][0]==code[8][0]==0x28
            and code[1][2] not in accessible and code[2:7]==[(0x45,),(0x04,),(0x41,0),(0x0f,),(0x0b,)]
            and code[9:]==[(0x41,0),(0x47,),(0x0b,)]):
        return code[1],code[8]
    return None


def conjunction_region(rows,index,receiver,loads):
    """Inlined form materializes the same boolean into one local on both paths."""
    if index+2>=len(rows) or rows[index+1]!=loads[0] or rows[index+2][0]!=0x04:
        return None
    _,yes,no = rows[index+2]
    if (len(yes)==5 and yes[:4]==[(0x20,receiver),loads[1],(0x41,0),(0x47,)]
            and yes[-1][0]==0x21 and no==[(0x41,0),yes[-1]]):
        return yes[-1][1]
    return None


def coalesced_fields(code, accessible):
    """A complete early return of the first nonnull reference field or the receiver's second field."""
    if len(code)!=12 or code[0]!=code[8] or code[0]!=(0x20,0) or code[2][0]!=0x21 or code[2][1]==0:
        return None
    first,second=code[1],code[9]
    read=(0x20,code[2][1])
    if (first[:2]==second[:2]==(0x28,2) and first!=second and any(r[2] not in accessible for r in (first,second))
            and code[3:8]==[read,(0x04,),read,(0x0f,),(0x0b,)] and code[10:]==[(0x0f,),(0x0b,)]):
        return first,second
    return None


def coalesced_region(rows,index,receiver,loads):
    """The inliner uses a local and exits a single block to keep the first reference."""
    part=rows[index:index+4]
    if len(part)!=4 or part[0]!=(0x20,receiver) or part[1]!=loads[0] or part[2][0]!=0x21 or part[2][1]==receiver:
        return None
    dest=part[2]
    read=(0x20,dest[1])
    fallback=[(0x20,receiver),loads[1],dest]
    if part[3] in ((0x02,[read,(0x04,[(0x0c,1)],[])]+fallback,[]),
                   (0x02,[read,(0x0d,0)]+fallback,[])):
        return dest[1],4
    if part[3]==read and rows[index+4:index+5]==[(0x04,[],fallback)]:
        return dest[1],5
    return None


def hidden_field_access(code, accessible_offsets, count):
    """Some load or store on `this` targets a field outside `accessible_offsets`: proof that a matched body is an
    inlined method, since the caller cannot name that field. A store may take one pushed value, a constant or one of
    the `count` parameters, between `this` and the store."""
    for k in range(len(code)-1):
        if code[k]!=(0x20,0):
            continue
        if 0x28<=code[k+1][0]<=0x3e and code[k+1][2] not in accessible_offsets:
            return True
        pushed=code[k+1][0] in (0x41,0x42,0x43,0x44) or code[k+1][0]==0x20 and 1<=code[k+1][1]<=count
        if pushed and k+2<len(code) and 0x36<=code[k+2][0]<=0x3e and code[k+2][2] not in accessible_offsets:
            return True
    return False

