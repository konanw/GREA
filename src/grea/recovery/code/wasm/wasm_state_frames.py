"""Recognize a balanced, bounded compiler scratch frame; never emulate memory."""


def stack_pointer_globals(bindings):
    """Return the registered mutable wasm32 stack-pointer imports."""
    identities = {('primary', 'global$0', 0x7f, 1), ('env', '__stack_pointer', 0x7f, 1)}
    return frozenset(index for index, entry in enumerate(bindings.get('globals', ()))
                     if tuple(entry.get(key) for key in ('module', 'name', 'type', 'mutable')) in identities)


def private_zero_word(code, frame, prove_zero):
    """Fold one private word initialized at entry and only ever cleared or read."""
    fp = (0x20, frame['local'])
    if (len(code) < 4 or code[:2] != [fp, (0x41, 0)] or code[2][:2] != (0x36, 2)
            or not 0 <= code[2][2] <= frame['size'] - 4 or code[2][2] % 4):
        return code, None
    offset = code[2][2]
    read = [fp, (0x28, 2, offset)]
    address = [fp, (0x41, offset), (0x6a,)] if offset else [fp]
    clear = [*address, (0x41, 4)]
    output, helpers = [], []
    reads = depth = 0
    i = 3
    while i < len(code):
        row = code[i]
        if code[i:i+2] == read:
            output.append((0x41, 0))
            reads += 1
            i += 2
            continue
        end = i + len(clear)
        if code[i:end] == clear and end < len(code) and code[end][0] == 0x10:
            proof = prove_zero(('direct', code[end][1], 0), offset, 4)
            if not proof:
                return code, None
            helpers.append(proof)
            i = end + 1
            continue
        # Every call must be a proven fill of this word. No address may escape
        # and no branch may leave the function ahead of the stack restoration.
        op = row[0]
        if (row == fp or not 0 < op <= 0xff or op in (0x0e, 0x0f, 0x10, 0x11, 0x23, 0x24)
                or op in (0x21, 0x22) and row[1] == frame['local']
                or op in (0x0c, 0x0d) and row[1] >= depth):
            return code, None
        if op in (0x02, 0x03, 0x04):
            depth += 1
        if op == 0x0b:
            depth -= 1
        output.append(row)
        i += 1
    if not helpers or not reads or depth != -1:
        return code, None
    return output, dict(offset=offset, bytes=4, reads=reads, zeroFills=helpers)


def immediate_box_operands(rows, store, call, frame_local, offset):
    """Only the class load and this exact private address separate a spill from its box."""
    if not 3 < call-store <= 7 or rows[call][0] not in (0x10,0x11):
        return False
    operands = rows[store+1:call]
    if rows[call][0] == 0x11:
        if not operands or operands[-1][0] != 0x41 or rows[call][2] != 0:
            return False
        operands = operands[:-1]
    address = [(0x20,frame_local)]
    if offset:
        address += [(0x41,offset),(0x6a,)]
    return (len(operands) == 2 + len(address) and operands[0][0] == 0x41
            and operands[1] == (0x28,2,0) and operands[2:] == address)


def strip_dispatch_register(code, register=3):
    """Binaryen passes an indirect call target through a global just before call_indirect:
    `value; global.set R; global.get R; call_indirect` or `i32.const K; global.set R; i32.const K;
    call_indirect`. Drop those transparent writes only when every use of R has one of these shapes."""
    uses=[i for i,r in enumerate(code) if r[0] in (0x23,0x24) and r[1]==register]
    if not uses:return code
    drop=set();i=0
    while i<len(code):
        r=code[i]
        if r==(0x24,register) and code[i+1:i+2]==[(0x23,register)] and i+2<len(code) and code[i+2][0]==0x11:drop.update((i,i+1));i+=2;continue
        if r==(0x24,register) and i>0 and code[i-1][0]==0x41 and code[i+1:i+2]==[code[i-1]] and i+2<len(code) and code[i+2][0]==0x11:drop.update((i-1,i));i+=1;continue
        i+=1
    if set(uses)-drop:return code
    return [r for i,r in enumerate(code) if i not in drop]


def _private_byte_frames(code):
    """Find balanced instruction runs that only write zero and copy it back to the same byte."""
    for at in range(len(code) - 16):
        head = code[at:at + 6]
        if head[0][0] != 0x23 or head[1][0] != 0x41 or head[2] != (0x6b,) or head[3][0] != 0x21:
            continue
        stack, size, local = head[0][1], head[1][1], head[3][1]
        fp = (0x20, local)
        if head[4:] != [fp, (0x24, stack)] or not 0 < size <= 1024 or size % 16:
            continue
        init, copy, restore = code[at + 6:at + 9], code[at + 9:at + 13], code[at + 13:at + 17]
        if init[:2] != [fp, (0x41, 0)]:
            continue
        store = init[2]
        if store[:2] != (0x3a, 0) or not 0 <= store[2] < size:
            continue
        if copy == [fp, fp, (0x2d, 0, store[2]), store] and restore == [fp, (0x41, size), (0x6a,), (0x24, stack)]:
            yield at, size, local, stack, store[2]


def _without_private_subframes(code, stack, outer_local):
    """Discard balanced, straight-line subframes that only initialize and read back a private scalar."""
    removed = set()
    for at, _, local, stack_index, _ in _private_byte_frames(code):
        if local != outer_local and stack_index == stack:
            removed.update(range(at, at + 17))
    # An erased temporary must be private to these runs, including after each restore.
    locals_ = {code[at][1] for at in removed if code[at][0] == 0x21}
    if any(row[0] in (0x20, 0x21, 0x22) and row[1] in locals_ and at not in removed
           for at, row in enumerate(code)):
        return code
    return [row for at, row in enumerate(code) if at not in removed] if removed else code


def isolated_byte_frames(code, local_webs, stack_globals):
    """Erase a self-contained frame only when the frame-pointer definition dies with it."""
    from .wasm_record_structures import tree

    if not stack_globals or any(row[0] >= 0x100 for row in code):
        return code, []
    candidates = [candidate for candidate in _private_byte_frames(code) if candidate[3] in stack_globals]
    if not candidates:
        return code, []
    occurrences = [tuple(list(row)) for row in code]
    _, definitions, webs = local_webs(tree(occurrences, wide_switch=True))
    removed, proof = set(), []
    for at, size, local, stack, offset in candidates:
        definition = id(occurrences[at + 3])
        if definition not in definitions:
            continue
        web = webs[definitions[definition]]
        origin = web['writes'][definition]
        internal = {id(row) for row in occurrences[at:at + 17]}
        if any(origin in origins and read not in internal for read, origins in web['reads'].items()):
            continue
        removed.update(range(at, at + 17))
        proof.append(dict(kind='isolated-private-byte-frame', instruction=at, size=size, local=local,
                          globalIndex=stack, offset=offset))
    return [row for at, row in enumerate(code) if at not in removed], proof


def _restorations(local, size, stack):
    return ([(0x20, local), (0x41, size), (0x6a,), (0x24, stack)],
            [(0x20, local), (0x41, -size), (0x6b,), (0x24, stack)])


def has_final_restoration(code, frame, *, scalar_result=False, pure_suffix=False):
    """Prove that every normal exit reaches the final stack-pointer restore."""
    local, size, stack = frame['local'], frame['size'], frame['globalIndex']
    end = len(code) - (2 if code[-2:] == [(0x0f,), (0x0b,)] else 1)
    if pure_suffix:
        # A return expression can follow release. No frame operand, memory
        # operation, call or branch may run in that suffix.
        while end and (code[end-1][0] in (0x20, 0x21, 0x22, 0x41, 0x42, 0x43, 0x44)
                       or 0x45 <= code[end-1][0] <= 0xc4) and code[end-1] != (0x20, local):
            end -= 1
    elif scalar_result and end and code[end-1][0] in (0x20, 0x41, 0x42, 0x43, 0x44) and code[end-1] != (0x20, local):
        end -= 1
    if code[end-4:end] not in _restorations(local, size, stack):
        return False
    start = 5 if code[3][0] == 0x22 else 6
    depth = 0
    for row in code[start:end-4]:
        op = row[0]
        if op in (0x02, 0x03, 0x04):
            depth += 1
        elif op == 0x0b:
            depth -= 1
        elif op == 0x0f or row == (0x24, stack) or pure_suffix and op >= 0x100:
            return False
        elif op in (0x0c, 0x0d) and row[1] >= depth:
            return False
        elif op == 0x0e and max((*row[1], row[2])) >= depth:
            return False
    return depth == 0


def normalize_reused_frame(code, fresh_local, stack_globals, local_webs, copy_result):
    """Normalize one registered frame only after proving its normal restoration."""
    from .wasm_frame_addresses import rematerialize

    if len(code) < 10 or code[0][0] != 0x23 or code[0][1] not in stack_globals or code[1][0] != 0x41:
        return code, []
    stack = code[0][1]
    size = code[1][1] if code[2] == (0x6b,) else -code[1][1] if code[2] == (0x6a,) else 0
    if not 0 < size <= 4096 or size % 16 or code[3][0] not in (0x21, 0x22):
        return code, []
    local = code[3][1]
    if code[3][0] == 0x22:
        valid = code[4] == (0x24, stack)
    else:
        valid = code[4:6] == [(0x20, local), (0x24, stack)]
    if not valid:
        return code, []
    moved = any(row[0] in (0x21,0x22) and row[1] == local for row in code[6:])
    # A tee's prologue is only five instructions, so include the first body row.
    moved |= code[3][0] == 0x22 and code[5] in ((0x21,local),(0x22,local))
    frame = dict(local=local, size=size, globalIndex=stack)
    if moved or not has_final_restoration(code, frame, scalar_result=True):
        normalized, evidence = rematerialize(code, frame, local_webs, allocation=3,
                                             private_local=fresh_local, copy_result=copy_result)
        if normalized is code:
            return code, []
        frame = dict(frame, local=fresh_local)
    else:
        normalized, evidence = code, []
    if not has_final_restoration(normalized, frame, scalar_result=True, pure_suffix=True):
        return code, []
    return normalized, [dict(kind='balanced-scratch-frame', **frame, sourceLocal=local), *evidence]


def extract(code, *, frame_limit=1024):
    if not any(r[0] in (0x23,0x24) for r in code):return code,None
    spill_positions=set()
    for i in range(1,len(code)-2):
        if code[i:i+2]==[(0x24,3),(0x23,3)]and code[i-1]==(0x28,2,12)and code[i+2][0]==0x11:spill_positions.update((i,i+1))
    if all(r[0]not in (0x23,0x24)or i in spill_positions for i,r in enumerate(code)):return code,None
    if len(code)<10 or code[0][0]!=0x23 or code[1][0]!=0x41 or code[2]not in ((0x6b,),(0x6a,)):
        raise ValueError('Object IR scratch frame prologue is unproved')
    global_index,size=code[0][1],code[1][1] * (1 if code[2]==(0x6b,)else -1)
    if size<=0 or size>frame_limit or size%16:raise ValueError('Object IR scratch frame size is unproved')
    if code[3][0]==0x21 and code[4]==(0x20,code[3][1]) and code[5]==(0x24,global_index):start=6
    elif code[3][0]==0x22 and code[4]==(0x24,global_index):start=5
    else:raise ValueError('Object IR scratch frame assignment is unproved')
    local=code[3][1]
    restores=_restorations(local,size,global_index)
    # The stack pointer is restored with the exact same sequence wherever LLVM releases the
    # frame (after its last use on that path, possibly before computing the result). These
    # writes have no C# form; the frame local itself must never be rewritten (checked below).
    body=_without_private_subframes(code[start:],global_index,local);middle=[];i=0;restored=0
    while i<len(body):
        if body[i:i+4]in restores:
            restored+=1;i+=4;continue
        middle.append(body[i]);i+=1
    if not restored or middle[-1:]!=[(0x0b,)]:raise ValueError('Object IR scratch frame restoration is unproved: '+('no restore'if not restored else'restore not at end'))
    middle=middle[:-1]
    allowed=set()
    for i in range(1,len(middle)-2):
        if middle[i:i+2]==[(0x24,3),(0x23,3)] and middle[i-1]==(0x28,2,12) and middle[i+2][0]==0x11 and global_index!=3:
            allowed.update((i,i+1))
    if any(r[0] in (0x23,0x24) and i not in allowed or r[0] in (0x21,0x22) and r[1]==local for i,r in enumerate(middle)):
        raise ValueError('Object IR scratch frame escapes balanced lifetime: '+('global access'if any(r[0] in (0x23,0x24) and i not in allowed for i,r in enumerate(middle))else'frame local rewritten'))
    return middle+[(0x0b,)],dict(local=local,size=size,globalIndex=global_index)
