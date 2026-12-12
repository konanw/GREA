"""Recover a private IL2CPP boxed enum and its original System.Enum.ToString call."""

from .wasm_exception_regions import EXCEPTION_REGION

ENUM_STRING = 0x112
ENUM_PAYLOAD = 0x11b
_PUSH = (0x20, 0x41, 0x42, 0x43, 0x44)
_WIDTH = {0x28:4, 0x29:8, 0x2a:4, 0x2b:8, 0x2c:1, 0x2d:1, 0x2e:2, 0x2f:2,
          0x36:4, 0x37:8, 0x38:4, 0x39:8, 0x3a:1, 0x3b:2}


def _address(code, at, frame_get, size):
    if code[at:at+1] != [frame_get]:
        return None
    if at+2 < len(code) and code[at+1][0] == 0x41 and code[at+2] == (0x6a,):
        offset = code[at+1][1]
        return (at+3, offset) if 0 <= offset <= size else None
    return at+1, 0


def _call(code, at, calls):
    if at < len(code) and code[at][0] == 0x10:
        key, end = ('direct', code[at][1], 0), at+1
    elif at+1 < len(code) and code[at][0] == 0x41 and code[at+1][0] == 0x11 and code[at+1][2] == 0:
        key, end = ('indirect', code[at][1], code[at+1][1]), at+2
    else:
        return None, at
    try:
        return calls(key), end
    except (ValueError, KeyError):
        return None, at


def _dead_pointer(code, at, frame_get, calls):
    # These call positions correspond to the original hidden MethodInfo and,
    # for a parameterless instance member, its independently proven unused receiver.
    receiver = code[at:at+1] == [frame_get]
    target, _ = _call(code, at+int(receiver), calls)
    if (not target or not target.get('methodInfoUnused') or not target.get('methodInfoParameter', True)
            or any(target.get(k) for k in ('invoker','callAdapter','forwardedCall','genericSpecification'))):
        return False
    return not receiver or (target.get('receiverUnused') and not target['static'] and not target.get('virtual')
                            and not target['parameters'] and not target['result'].get('components')
                            and not target['result'].get('frameValueBytes'))


def _primitive_extent(code, at, calls, descriptor, core_library):
    """Prove the by-address operand of a core integral ToString or TryParse call."""
    if code[at:at+1] != [(0x41,0)]:
        return 0
    target, _ = _call(code,at+1,calls)
    if (not target or not target.get('methodInfoParameter', True)
            or any(target.get(k) for k in ('invoker','callAdapter','forwardedCall','genericSpecification'))):
        return 0
    ti = target.get('receiverTypeIndex')
    if ti is None or not core_library(ti):
        return 0
    desc = descriptor(ti)
    names = {'int':('System.Int32',4),'uint':('System.UInt32',4),
             'long':('System.Int64',8),'ulong':('System.UInt64',8)}
    kind = desc.get('storage') if desc else None
    if kind not in names or target['owner'] != names[kind][0]:
        return 0
    params, result = target['parameters'],target['result']['type']
    if target['name']=='ToString' and not target['static'] and not params and result=='string':
        return names[kind][1]
    if (target['name']=='TryParse' and target['static'] and result=='bool' and len(params)==2
            and params[0]['type']=='string' and not params[0].get('byRef')
            and params[1]['type']==kind and params[1].get('byRef')=='out'):
        return names[kind][1]
    return 0


_UNARY = {0x45, 0x50, 0xa7, 0xac, 0xad}
_BINARY = set(range(0x46, 0x50)) | set(range(0x51, 0x5b)) | set(range(0x6a, 0x79)) | set(range(0x7c, 0x8b))


def _computed_store(code, at, frame_get, signature=None):
    """The store whose address was pushed just before `at` and whose value is computed by the rows from `at`.

    The value may be any expression of locals, constants, loads, integer arithmetic and direct calls that does
    not name the frame again: `frame[k] = array[i]`, `frame[k] = list[i]`. A call that is not given the frame
    address cannot reach the private bytes. Returns the store row, or None when the rows do anything else."""
    depth = 0
    for row in code[at:at+24]:
        op = row[0]
        if op in _PUSH:
            if row == frame_get:
                return None
            depth += 1
        elif op == 0x10:
            shape = signature(row[1]) if signature else None
            if not shape or len(shape['results']) != 1 or depth < len(shape['params']):
                return None
            depth -= len(shape['params']) - 1
        elif 0x28 <= op <= 0x35 or op in _UNARY:
            if depth < 1:
                return None
        elif op in _BINARY:
            if depth < 2:
                return None
            depth -= 1
        elif op in _WIDTH and op >= 0x36:
            return row if depth == 1 else None
        else:
            return None
    return None


def _private_header(code, frame_get, base, frame_size, calls, descriptor, core_library, local_webs=None, signature=None):
    """Every other use of the frame must be disjoint or dead at the native callee's entry."""
    flow = None

    def disjoint(offset,width):
        return 0 <= offset and offset+width <= frame_size and (offset+width <= base or offset >= base+12)

    def read_aliases(definition,start):
        nonlocal flow
        if flow is None:
            from .wasm_record_structures import tree
            _,definitions,webs=local_webs(tree(code))
            flow=definitions,webs,{id(row):i for i,row in enumerate(code)}
        definitions,webs,positions=flow
        web=webs.get(definitions.get(id(definition)))
        if web is None:
            return False
        origin=web['writes'][id(definition)]
        for read,origins in web['reads'].items():
            if origin not in origins:
                continue
            at=positions.get(read)
            if at is None or at+1>=len(code):
                return False
            row=code[at+1]
            if row[0] not in _WIDTH or row[0]>=0x36 or not disjoint(start+row[2],_WIDTH[row[0]]):
                return False
        return True

    if local_webs:
        code=[tuple(list(row)) for row in code]
    for i, row in enumerate(code):
        if row != frame_get:
            continue
        address = _address(code, i, frame_get, frame_size)
        if address is None:
            return False
        j, start = address
        tail = code[j:j+2]
        if tail and tail[0][0] in _WIDTH and tail[0][0] < 0x36:
            access = tail[0]
        elif (len(tail)==2 and tail[0][0] in _PUSH and tail[0]!=frame_get
              and tail[1][0] in _WIDTH and tail[1][0]>=0x36):
            access = tail[1]
        elif j == i+1 and _dead_pointer(code, j, frame_get, calls):
            continue
        elif local_webs and tail and tail[0][0]==0x21 and read_aliases(tail[0],start):
            # Other paths may store different addresses in this local. This
            # particular definition reaches only bounded, disjoint loads.
            continue
        elif _computed_store(code, j, frame_get, signature):
            access = _computed_store(code, j, frame_get, signature)
        else:
            width = _primitive_extent(code,j,calls,descriptor,core_library)
            if not width:
                return False
            if start+width > frame_size or start < base+12 and base < start+width:
                return False
            continue
        offset, width = start+access[2], _WIDTH[access[0]]
        if not disjoint(offset,width):
            return False
    return True


def _store(code, at, frame_get, size, value):
    address = _address(code, at, frame_get, size)
    if address:
        j, start = address
        if j+1 < len(code) and code[j] == value and code[j+1][:2] == (0x36,2):
            return j+2, start + code[j+1][2]
    return None, None


def _box(code, at, get, size, calls, private):
    """Read the three word writes and the one use of the boxed receiver."""
    first, root, alias = at, 0, None
    address = _address(code, at, get, size)
    if address and address[0] == at+3 < len(code) and code[address[0]][0] == 0x21:
        alias, root = address
        store = code[alias]
        if store[1] in (get[1],code[at-1][1]):
            return None
        get = (0x20,store[1])
        at = alias+1
    next_store, monitor = _store(code, at, get, size-root, (0x41,-1))
    if next_store is None:
        return None
    copy, base = _store(code, next_store, get, size-root, (0x20,code[first-1][1]))
    if copy is None or not 0 <= root+base <= size-12 or (root+base)%4 or monitor != base+4:
        return None
    destination = _address(code, copy, get, size-root)
    if destination is None:
        return None
    payload, start = destination
    if (payload+2 >= len(code) or code[payload][0]!=0x20 or code[payload+1][:2]!=(0x28,2)
            or code[payload+2][:2]!=(0x36,2) or start+code[payload+2][2]!=base+8):
        return None
    if alias is not None and code[payload] == get:
        return None
    # Pure pushes for an enclosing call stay beneath the enum receiver.
    pushes = cursor = payload+3
    while cursor < len(code) and code[cursor] != get and code[cursor][0] in _PUSH:
        cursor += 1
    marker = code[cursor:cursor+2]
    protected = (len(marker)==2 and marker[0][0]==EXCEPTION_REGION and marker[1]==(0x04,) and cursor==pushes)
    receiver = _address(code, cursor+2*protected, get, size-root)
    if receiver is None or receiver[1]!=base or code[receiver[0]:receiver[0]+1]!=[(0x41,0)]:
        return None
    target, end = _call(code, receiver[0]+1, calls)
    if (not target or target.get('owner')!='System.Enum' or target.get('name')!='ToString'
            or target['static'] or target['parameters'] or target['result']['type']!='string'
            or target.get('genericSpecification')):
        return None
    if alias is not None and not private(code[alias], [r for r in code[alias+1:end] if r==get]):
        return None
    return dict(first=first,end=end,base=root+base,load=code[payload:payload+2],pushes=code[pushes:cursor],
                marker=marker if protected else [],target=target,alias=get[1] if alias is not None else None)


def enum_strings(code, frame, initialized, usage, descriptor, calls, core_enum_parent, *, local_webs=None, metadata_value=None, signature=None):
    """Replace private boxes together, checking every remaining use of their frame bytes."""
    get, size = (0x20,frame['local']), frame['size']
    webs = None

    def private(write, reads):
        nonlocal webs
        if not local_webs:
            return False
        if webs is None:
            from .wasm_record_structures import tree
            _, definitions, plans = local_webs(tree(code))
            webs = definitions, plans
        definitions, plans = webs
        web = plans.get(definitions.get(id(write)))
        return bool(web and set(web['writes'])=={id(write)} and set(web['reads'])=={id(r) for r in reads})

    sites, end = [], 0
    for i in range(len(code)-15):
        if (i < end or code[i][0]!=0x41 or code[i+2][0]!=0x21 or code[i+2][1]==get[1]):
            continue
        address, load = code[i][1], code[i+1]
        if load!=(0x28,2,0) and not (metadata_value and load[0]==0x10):
            continue
        box = _box(code,i+3,get,size,calls,private)
        if not box:
            continue
        helper = metadata_value(load[1]) if load[0]==0x10 else None
        if not (address in initialized and load==(0x28,2,0) or helper):
            continue
        try:
            token = usage(address)
        except (ValueError, KeyError):
            continue
        if not token or token.get('kind')!='type-info':
            continue
        ti = token['type'].get('typeDefinitionIndex')
        enum = descriptor(ti) if ti is not None else None
        if not enum or enum.get('enumUnderlying') not in ('int','uint'):
            continue
        layout, target = enum['enumLayout'], box['target']
        if (not core_enum_parent(layout['parentDefinitionIndex']) or target['receiverTypeIndex']!=layout['parentDefinitionIndex']
                or enum['type']!=token['type']['name'] or layout['typeDefinitionIndex']!=ti):
            continue
        base, end = box['base'], box['end']
        proof = dict(type=enum['type'],underlying=enum['enumUnderlying'],layout=layout,usageAddress=address,
                     frameOffset=base,payloadOffset=base+8,sourceOffset=box['load'][1][2],
                     metadataMethodIndex=target['metadataMethodIndex'],source=target['evidence'])
        if box['alias'] is not None:
            proof['addressLocal'] = box['alias']
        if box['load'][0]!=get:
            proof['payloadLocal'] = box['load'][0][1]
        if helper:
            proof['metadataHelper'] = helper
        index = len(sites)
        replacement = box['pushes'] + box['load']
        if box['marker']:
            replacement += [(ENUM_PAYLOAD,index), *box['marker']]
            proof['protectedRegion'] = box['marker'][0][1]
        replacement.append((ENUM_STRING,index))
        sites.append((box['first'],end,replacement,proof))

    rewritten = []
    position = 0
    for start,end,replacement,_ in sites:
        rewritten.extend(code[position:start])
        rewritten.extend(replacement)
        position = end
    rewritten.extend(code[position:])
    if not sites:
        return code, []
    bases = {proof['frameOffset'] for _,_,_,proof in sites}
    if not all(_private_header(rewritten,get,base,size,calls,descriptor,core_enum_parent,signature=signature) for base in bases):
        if not local_webs:
            return code, []
        try:
            if not all(_private_header(rewritten,get,base,size,calls,descriptor,core_enum_parent,local_webs,signature)
                       for base in bases):
                return code, []
        except (ValueError, IndexError, KeyError):
            return code, []
    return rewritten, [proof for _,_,_,proof in sites]
