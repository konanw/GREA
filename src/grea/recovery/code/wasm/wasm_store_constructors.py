"""Match a complete constructor inlined as consecutive stores on a fresh object."""


STORES = {0x36, 0x37, 0x38, 0x39, 0x3A, 0x3B}
LOADS = {0x28, 0x29, 0x2A, 0x2B, 0x2C, 0x2D, 0x2E, 0x2F}
OPERANDS = {0x20, 0x41, 0x42, 0x43, 0x44}


def pure_single_float_argument(rows):
    """An f32 expression on pre-existing local values and constants, after the receiver copy."""
    receiver = None
    if rows and rows[0][0] == 0x22:
        receiver = rows[0][1]
        rows = rows[1:]
    elif len(rows) >= 2 and rows[0][0] == 0x21 and rows[1] == (0x20, rows[0][1]):
        receiver = rows[0][1]
        rows = rows[2:]
    height = 0
    for op, *operands in rows:
        if op in (0x41, 0x43) or op == 0x20 and operands[0] != receiver:
            height += 1
        elif op in (0xB2, 0xB3) and height >= 1:
            continue
        elif op in (0x92, 0x93, 0x94, 0x95) and height >= 2:
            height -= 1
        else:
            return False
    return height == 1


def initializes_fresh_fields(code):
    """A parameterless ctor that only writes constants to its own new instance."""
    rows = code[:-1] if code[-1:] == [(0x0b,)] else code
    if rows[-1:] == [(0x0f,)]:
        rows = rows[:-1]
    stack, constants, written = [], set(), False
    for op,*args in rows:
        if op == 0x20 and args[0] == 0:
            stack.append('this')
        elif op in (0x41,0x42,0x43,0x44) or op == 0x20 and args[0] in constants:
            stack.append('bits')
        elif op == 0x21 and args[0] >= 2 and stack[-1:] == ['bits']:
            stack.pop()
            constants.add(args[0])
        elif op == 0xa7 and stack[-1:] == ['bits']:
            continue
        elif op == 0x88 and stack[-2:] == ['bits','bits']:
            stack.pop()
        elif op in STORES and args[1] >= 8 and stack[-2:] == ['this','bits']:
            del stack[-2:]
            written = True
        else:
            return False
    return written and not stack


def store_pattern(code, parameters):
    """Only stores of constants, parameters or field reads from parameters, in source order."""
    if code[-2:] == [(0x0F,), (0x0B,)]:
        code = code[:-2]
    elif code[-1:] == [(0x0B,)]:
        code = code[:-1]
    else:
        return None
    i = 0
    stores = []
    while i + 2 < len(code) and code[i] == (0x20, 0):
        if code[i+1][0] in (0x41,0x42,0x43,0x44):
            store = code[i+2]
            compatible = {0x41:(0x36,0x3a,0x3b),0x42:(0x37,),0x43:(0x38,),0x44:(0x39,)}
            if store[0] not in compatible[code[i+1][0]] or store[2] < 8:
                return None
            stores.append((None,code[i+1],store))
            i += 3
            continue
        if code[i+1][0] != 0x20:
            return None
        param = code[i+1][1] - 1
        if not 0 <= param < len(parameters):
            return None
        read = None
        i += 2
        if code[i][0] in LOADS:
            if parameters[param]['storage'] != 'reference' or code[i][2] < 8:
                return None
            read = code[i]
            i += 1
        if i >= len(code) or code[i][0] not in STORES or code[i][2] < 8:
            return None
        stores.append((param, read, code[i]))
        i += 1
    if i != len(code) or {p for p, _, _ in stores if p is not None} != set(range(len(parameters))):
        return None
    return stores


def match_constructor(rows, fresh, candidates, *, aliases=(), initialized_literals=frozenset()):
    """The original ConstructorInfo and the caller's argument reads must be unambiguous."""
    matches = []
    fresh_reads = {(0x20,n) for n in (fresh,*aliases)}
    for target in candidates:
        arguments = [None] * len(target['parameters'])
        i = 0
        has_literal = False
        for parameter, read, store in target['stores']:
            if parameter is None:
                if rows[i:i+3] != [(0x20,fresh),read,store]:
                    break
                i += 3
                continue
            tail = [read, store] if read else [store]
            if (rows[i:i+1] != [(0x20, fresh)] or i+1 >= len(rows) or
                    rows[i+1][0] not in OPERANDS or tuple(rows[i+1]) in fresh_reads):
                break
            operand = rows[i+1]
            end = i+2
            formal = target['parameters'][parameter]
            if (operand[0] == 0x41 and operand[1] in initialized_literals
                    and formal['identity'] == 'string' and rows[end:end+1] == [(0x28, 2, 0)]):
                # Loading a registered string-literal cell after the guard is
                # pure, even when evaluating the constructor's argument order.
                operand = rows[i+1:end+1]
                end += 1
                has_literal = True
            if rows[end:end+1] == [(0xA7,)] and formal['storage'] in ('int','uint'):
                # i64.store32 and i32.wrap_i64 followed by i32.store have identical low bits.
                operand = rows[i+1:end+1]
                end += 1
            # Two already available operands and a nontrapping floating-point
            # operation can be evaluated in parameter order without moving effects.
            if (rows[end:end+len(tail)] != tail and end+1 < len(rows)
                    and rows[end][0] in OPERANDS and tuple(rows[end]) not in fresh_reads
                    and rows[end+1][0] in (0x92,0x93,0x94,0x95,0xa0,0xa1,0xa2,0xa3)):
                operand = rows[i+1:end+2]
                end += 2
            if rows[end:end+len(tail)] != tail:
                break
            if arguments[parameter] is not None and arguments[parameter] != operand:
                break
            arguments[parameter] = operand
            i = end + len(tail)
        else:
            matches.append((target, arguments, i, has_literal))
    if len(matches) == 1 and (len(matches[0][0]['stores']) > 1 or matches[0][3]):
        return matches[0][:3]


def protected_inlined_stores(code, binding, regions, object_allocator, resolve_usage, constructors, local_webs):
    """Join an allocator with proven private ctor stores followed by a stale exception-flag test."""
    from .wasm_exception_regions import EXCEPTION_REGION, flatten
    from .wasm_finally_regions import _lists
    from .wasm_record_structures import tree

    if not regions or not any(row == (0x41,binding['threw']) for row in code):
        return code
    nodes = tree([tuple(list(row)) for row in code])
    clear = [(0x41,binding['threw']), (0x41,0), (0x36,2,0)]
    uses, definitions, webs = local_webs(nodes)
    changed = False
    for rows in _lists(nodes):
        for i in range(len(rows)-3,-1,-1):
            region, branch = rows[i:i+2]
            if (region[0] != EXCEPTION_REGION or branch[0] != 0x04 or not branch[2]
                    or branch[2][-1][0] != 0x0C or branch[2][-1][1] == 0):
                continue
            a = branch[1]
            if (len(a) not in (4,5) or a[0][0] != 0x41 or a[1] != (0x28,2,0) or a[-1][0] != 0x21
                    or rows[i+2:i+5] != clear):
                continue
            if len(a) == 4 and a[2][0] == 0x10:
                key = ('direct',a[2][1],0)
            elif len(a) == 5 and a[2][0] == 0x41 and a[3][0] == 0x11 and a[3][2] == 0:
                key = ('indirect',a[2][1],a[3][1])
            else:
                continue
            if not object_allocator(key):
                continue
            try:
                usage = resolve_usage(a[0][1])
            except (ValueError,IndexError,KeyError):
                continue
            owner = usage.get('type',{}).get('typeDefinitionIndex')
            if usage.get('kind') != 'type-info' or owner is None:
                continue

            fresh = a[-1][1]
            at = i+5
            stores = []
            fresh_web = definitions.get(id(a[-1]))
            if fresh_web is None:
                continue
            while at+2 < len(rows):
                receiver, operand, store = rows[at:at+3]
                if (receiver != (0x20,fresh) or uses.get(id(receiver)) != fresh_web
                        or operand[0] not in OPERANDS or operand == receiver or store[0] not in STORES|{0x3E}):
                    break
                if store[0] == 0x3E and store[1] == 2:
                    stores.extend([receiver,operand,(0xA7,),(0x36,2,store[2])])
                else:
                    stores.extend((receiver,operand,store))
                at += 3
            tail = rows[at:at+10]
            if (len(tail) != 10 or tail[:2] != [clear[0],(0x28,2,0)] or tail[2][0] != 0x21
                    or tail[3:6] != clear or tail[6:9] != [(0x20,tail[2][1]),(0x41,1),(0x46,)]
                    or tail[9][0] != 0x0D):
                continue
            web = webs.get(definitions.get(id(tail[2])))
            if not web or set(web['writes']) != {id(tail[2])} or set(web['reads']) != {id(tail[6])}:
                continue
            hit = match_constructor(stores,fresh,constructors(owner))
            if not hit or hit[2] != len(stores):
                continue
            # The success arm reaches these stores without another call, and the
            # failure arm jumps away first. Only private fresh storage is written.
            a.extend(stores)
            del rows[i+2:at+10]
            regions[region[1]]['privateConstructorStores'] = dict(
                metadataMethodIndex=hit[0]['metadataMethodIndex'], stores=len(hit[0]['stores']))
            changed = True
    return flatten(nodes)+[(0x0B,)] if changed else code
