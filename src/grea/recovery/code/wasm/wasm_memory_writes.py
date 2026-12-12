"""Conservative byte footprints for wasm32 stores and bound host copies."""
from collections import Counter, defaultdict
from functools import lru_cache
from typing import NamedTuple

from .wasm_record_structures import instructions

WORD = 1 << 32
SIGNED_LIMIT = WORD // 2
I32 = 0x7f
STORE_WIDTHS = (4, 8, 4, 8, 1, 2, 1, 2, 4)
BOUNDARIES = frozenset((0x00, 0x02, 0x03, 0x04, 0x05, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f))
UNARY = frozenset((0x45, 0x50, *range(0x67,0x6a), *range(0x79,0x7c),
                   *range(0x8b,0x92), *range(0x99,0xa0), *range(0xa7,0xc5)))


class Value(NamedTuple):
    low: int
    high: int
    origin: str


UNKNOWN = Value(0, WORD-1, 'unknown')
CONDITION = Value(0, 1, 'comparison')


@lru_cache(maxsize=8192)
def literal(number):
    return Value(number, number, 'constant')


def wrapped(low, high, origin):
    if low//WORD != high//WORD:
        return Value(0, WORD-1, origin)
    return Value(low % WORD, high % WORD, origin)


def numeric(op, left, right):
    origin = left.origin if right.origin=='constant' else right.origin if left.origin=='constant' else 'arithmetic'
    if left.high >= WORD or right.high >= WORD:
        return UNKNOWN
    if op==0x6a:
        return wrapped(left.low+right.low, left.high+right.high, origin)
    if op==0x6b:
        return wrapped(left.low-right.high, left.high-right.low, origin)
    if op==0x6c:
        return wrapped(left.low*right.low, left.high*right.high, origin)
    if op==0x71:
        if left.low==left.high and right.low==right.high:
            return literal(left.low & right.low)
        return Value(0, min(left.high,right.high), origin)
    if right.low!=right.high:
        return UNKNOWN
    shift=right.low & 31
    if op==0x74:
        return wrapped(left.low<<shift, left.high<<shift, origin)
    if op==0x76:
        return Value(left.low>>shift, left.high>>shift, origin)
    if op==0x70 and right.low:
        if left.low==left.high:
            return literal(left.low % right.low)
        return Value(0, min(left.high,right.low-1), origin)
    if left.low==left.high and op in (0x72,0x73):
        return literal(left.low|right.low if op==0x72 else left.low^right.low)
    return UNKNOWN


class Write(NamedTuple):
    start: Value
    length: Value
    payload: str | None = None
    source: Value | None = None

    @property
    def bounds(self):
        return self.start.low, self.start.high + self.length.high

    def relation(self, first, last):
        low, end = self.bounds
        if not self.length.high:
            return 'empty'
        if end<=first or low>=last:
            return 'disjoint'
        if self.length.low and self.start.high<last and low+self.length.low>first:
            return 'overlap-if-reached'
        return 'unresolved'


def _signed(value):
    if value.high < SIGNED_LIMIT:
        return value.low, value.high
    if value.low >= SIGNED_LIMIT:
        return value.low-WORD, value.high-WORD
    return -SIGNED_LIMIT, SIGNED_LIMIT-1


def _relative(low, high, minimum, maximum, origin):
    if high < 0:
        return Value(max(0, minimum+low), max(0, maximum+high), origin)
    if low >= 0:
        return Value(min(minimum, low), min(maximum, high), origin)
    return Value(0, max(maximum-1, min(maximum, high)), origin)


def _host_copy(arguments, minimum, maximum):
    # The JS import receives signed i32s. Negative copyWithin arguments
    # are relative to the view length, not wasm32 absolute offsets.
    dest, source, size = arguments
    if all(a.high < SIGNED_LIMIT for a in arguments):
        smallest = max(0, min(size.low, minimum-dest.high, minimum-source.high))
        largest = max(0, min(size.high, maximum-dest.low, maximum-source.low))
        start = _relative(dest.low, dest.high, minimum, maximum, dest.origin)
        copied = _relative(source.low, source.high, minimum, maximum, source.origin)
    else:
        s_lo, s_hi = _signed(source)
        n_lo, n_hi = _signed(size)
        start = _relative(*_signed(dest), minimum, maximum, dest.origin)
        copied = _relative(s_lo, s_hi, minimum, maximum, source.origin)
        end = _relative(s_lo+n_lo, s_hi+n_hi, minimum, maximum, 'typed-array-end')
        smallest = max(0, min(end.low-copied.high, minimum-start.high))
        largest = max(0, min(end.high-copied.low, maximum-start.low))
    return Write(start, Value(smallest, largest, 'typed-array-clamp'), source=copied)


class CopyForwarder(NamedTuple):
    host_import: int
    minimum_length: int


def _code(payload, spans=None):
    return instructions(payload, state_constants=True, typed_locals=True, object_abi=True,
                        memory_effects=True, spans=spans)


def _copy_forwarder(code, signature, copies):
    if signature['params'] != [I32]*3:
        return None
    # A common copy helper selects the host's large-copy path at entry and
    # passes all three parameters through unchanged. The fallback stays in WASM.
    start, threshold = 0, 0
    if len(code) >= 8 and code[0] == (0x20, 2) and code[1][0] == 0x41 and code[2:4] == [(0x4f,), (0x04,)]:
        start, threshold = 4, code[1][1] & (WORD-1)
    if (len(code) > start+3 and code[start:start+3] == [(0x20, 0), (0x20, 1), (0x20, 2)]
            and code[start+3][0] == 0x10 and code[start+3][1] in copies):
        return CopyForwarder(code[start+3][1], threshold)


def body_writes(payload, signature, functions, types, *, copies=(), forwarders=None, memory=(0,WORD)):
    """Yield (byte offset, operation, footprint). Unknown operands widen, never freeze memory."""
    spans = []
    code, locals_ = _code(payload, spans)
    yield from walk_effects(code, locals_, spans, signature, functions, types, copies=copies,
                            forwarders=forwarders, memory=memory)


def walk_effects(code, locals_, spans, signature, functions, types, *, copies=(), forwarders=None,
                 memory=(0, WORD), indirect_ordinals=None):
    """Scan a decoded body and optionally record the value at each indirect dispatch."""
    stack = []
    parameters = len(signature['params'])
    assignments = Counter(row[1] for row in code if row[0] in (0x21, 0x22))
    stable = {i: literal(0) for i in range(parameters, parameters+len(locals_)) if i not in assignments}
    reached = {i: literal(0) for i in range(parameters, parameters+len(locals_))}
    before_branch = True
    global_write = None

    def pop():
        return stack.pop() if stack else UNKNOWN

    for instruction, ((at, _), (op, *args)) in enumerate(zip(spans, code, strict=True)):
        if op in BOUNDARIES:
            # All syntactic arms are scanned. Do not assume loop iterations
            # or block exits have any particular reaching assignments.
            stack.clear()
            reached = stable.copy()
            before_branch = False
            global_write = None
        elif op in (0x41,0x42,0x43,0x44):
            stack.append(literal(args[0] & (WORD-1 if op in (0x41,0x43) else (1<<64)-1)))
        elif op==0x20:
            local=args[0]
            stack.append(reached.get(local) or Value(0,WORD-1,('parameter:' if local<parameters else 'local:')+str(local)))
        elif op in (0x21,0x22):
            reached[args[0]]=value=pop()
            # A unique assignment in the straight-line entry dominates
            # every later arm and cannot be overwritten along a back edge.
            if before_branch and assignments[args[0]] == 1:
                stable[args[0]] = value
            if op==0x22:stack.append(value)
        elif op==0x23:
            index = args[0]
            value = global_write[1] if global_write and global_write[0] == index else Value(0,WORD-1,'global:'+str(index))
            stack.append(value)
        elif op==0x24:
            # Different imported names can alias the same global. Keep only
            # the latest write, and expire it at a call or control transfer.
            global_write = args[0], pop()
        elif op==0x1a:
            pop()
        elif op==0x1b:
            condition, no, yes = pop(),pop(),pop()
            if condition.low==condition.high:
                stack.append(yes if condition.low else no)
            else:
                stack.append(Value(min(yes.low,no.low),max(yes.high,no.high),'select'))
        elif 0x28<=op<=0x35:
            pop()
            # Unsigned narrow loads retain a useful upper bound; the loaded
            # bytes and source address can still change independently.
            bound = {0x2d:255,0x2f:65535,0x31:255,0x33:65535}.get(op,WORD-1)
            stack.append(Value(0,bound,'memory-load'))
        elif 0x36<=op<=0x3e:
            value,dest=pop(),pop()
            width=STORE_WIDTHS[op-0x36]
            if args[0]>3:
                raise ValueError('Unproved WASM memory index or memarg')
            offset=args[1]
            bits=(value.low & ((1<<(width*8))-1)).to_bytes(width,'little').hex() if value.low==value.high else None
            yield at,f'store{width*8}',Write(Value(dest.low+offset,dest.high+offset,dest.origin),literal(width),bits)
        elif op in (0x10,0x11):
            global_write = None
            callee=args[0]
            if op==0x11:
                ordinal = pop()
                if indirect_ordinals is not None:
                    indirect_ordinals[instruction] = ordinal
                contract=types.get(callee)
            else:
                contract=functions.get(callee)
            if not contract:
                stack.clear()
                if op==0x10 and callee in copies:
                    yield at,'host-copy',Write(UNKNOWN,UNKNOWN)
                continue
            arguments=[pop() for _ in contract['params']][::-1]
            if op==0x10 and callee in copies:
                yield at,'host-copy',_host_copy(arguments,*memory)
            if op == 0x10 and forwarders and callee in forwarders:
                dest, source, length = arguments
                threshold = forwarders[callee].minimum_length
                if length.high < threshold:
                    yield at, 'host-copy-via-forwarder', Write(dest, literal(0))
                else:
                    length = Value(max(threshold,length.low), length.high, length.origin)
                    yield at, 'host-copy-via-forwarder', _host_copy((dest, source, length), *memory)
            stack.extend([Value(0,WORD-1,'call-result')]*len(contract['results']))
        elif op==0xfc:
            sub=args[0]
            if sub in (8,10,11):
                size,source,dest=pop(),pop(),pop()
                if any(args[2:] if sub==8 else args[1:]):
                    raise ValueError('Bulk write does not bind memory zero')
                bits=f'{source.low & 255:02x}' if sub==11 and source.low==source.high else None
                operation={8:'memory.init',10:'memory.copy',11:'memory.fill'}[sub]
                yield at,operation,Write(dest,size,bits,None if sub==11 else source)
            elif sub in (9,13):
                continue  # Drop a data or element segment.
            elif 0<=sub<=7:
                pop()
                stack.append(UNKNOWN)
            else:
                stack.clear()  # Table operations introduce no writes to linear memory here.
        elif op in (0x3f,0x40):
            if args[0]:
                raise ValueError('Unproved WASM memory index')
            if op==0x40:
                pop()
                stack.append(UNKNOWN)
            else:
                stack.append(Value(memory[0]//65536,memory[1]//65536,'memory-pages'))
        elif op in UNARY:
            value=pop()
            if op in (0x45,0x50):
                stack.append(CONDITION)
            elif op==0xa7:
                stack.append(wrapped(value.low,value.high,value.origin))
            elif op==0xbc:
                stack.append(value)
            else:
                stack.append(UNKNOWN)
        elif 0x45<=op<=0xa6:
            right,left=pop(),pop()
            stack.append(CONDITION if op<=0x66 else numeric(op,left,right) if 0x6a<=op<=0x78 else UNKNOWN)


def trace(modules, binaries, imports, types, address, size, *, host_copies=(), memory=(0,WORD), limit=8):
    """Scan source shards already bound to one memory. Sites are conditional on reachability."""
    if (type(address) is not int or type(size) is not int or not 0<=address<address+size<=WORD
            or set(modules)!=set(binaries) or not 0<=memory[0]<=memory[1]<=WORD or not 1<=limit<=64):
        raise ValueError('Expected a bounded wasm32 region and its source shards')
    result={}
    for segment, bodies in modules.items():
        counts, examples = defaultdict(Counter),defaultdict(list)
        origins=Counter()
        unresolved=0
        raw=binaries[segment]
        functions={i:b['typeSignature'] for i,b in bodies.items()}
        functions.update((i,b['signature']) for i,b in imports.get(segment,{}).items())
        copies={i for i,b in imports.get(segment,{}).items()
                if (b['module'],b['name']) in host_copies and b['signature']['params']==[I32]*3}
        forwarders = _find_forwarders(bodies, raw, copies)
        for i,b in bodies.items():
            start=b['offset']
            try:
                for at,operation,write in body_writes(raw[start:start+b['bytes']],b['typeSignature'],functions,
                                                      types.get(segment,{}),copies=copies,
                                                      forwarders=forwarders,memory=memory):
                    outcome=write.relation(address,address+size)
                    counts[operation][outcome]+=1
                    if outcome=='unresolved':
                        origins[write.start.origin.split(':',1)[0]]+=1
                    if outcome!='disjoint' or operation.startswith('host-copy'):
                        key=operation+'/'+outcome
                        if len(examples[key])<limit:
                            examples[key].append(dict(functionIndex=i,bodySha256=b['sha256'],sourceOffset=start+at,
                                destination=list(write.start[:2]),startOrigin=write.start.origin,
                                length=list(write.length[:2]),payload=write.payload,
                                copySource=list(write.source[:2]) if write.source is not None else None))
            except (ValueError,IndexError) as error:
                unresolved+=1
                if len(examples['unparsed'])<limit:
                    examples['unparsed'].append(dict(functionIndex=i,bodySha256=b['sha256'],reason=str(error)))
        wrappers=[dict(functionIndex=i,bodySha256=bodies[i]['sha256'],hostImport=f.host_import,
                       minimumLength=f.minimum_length) for i,f in forwarders.items()]
        result[segment]=dict(functions=len(bodies),unparsedFunctions=unresolved,counts=dict(counts),
                             hostCopyForwarders=wrappers,
                             unknownAddressOrigins=dict(origins),examples=dict(examples))
    return dict(address=address,length=size,sourceExecuted=False,shards=result)



def _find_forwarders(bodies, raw, copies):
    if not copies:
        return {}
    found = {}
    prefix = b'\x20\x00\x20\x01\x20\x02\x10'
    for index, row in bodies.items():
        if row['typeSignature']['params'] != [I32]*3:
            continue
        start, size = row['offset'], row['bytes']
        # The bytes are only a cheap prefilter; decode the complete body before
        # trusting an instruction boundary or accepting a candidate.
        if raw.find(prefix, start, start+size) < 0:
            continue
        try:
            code, _ = _code(raw[start:start+size])
        except (ValueError, IndexError):
            continue
        if copy := _copy_forwarder(code, row['typeSignature'], copies):
            found[index] = copy
    return found
