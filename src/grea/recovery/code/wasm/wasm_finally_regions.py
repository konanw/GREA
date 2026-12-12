"""Recover `try { ... } finally { ... }` from IL2CPP's Finally object under Emscripten JS exceptions.

IL2CPP compiles a C# finally block as a C++ scope object: a `Finally` holding a lambda that captures
the method's locals by address and a slot for a pending managed exception. Every call in the try
body is an `invoke_*` import that records a C++ exception in a global flag instead of unwinding:

    F = { exception: 0, captures... }                       construction, in the method's frame
    THREW = 0; invoke(slot, args); t = THREW; THREW = 0     each protected call
    if (t == 1)  F.exception = begin_catch(e)->ex; end_catch();  then continue at the destructor
    D(&F)                                                   destructor: the finally body, then rethrow

Nothing is assumed about how the compiler laid these out in blocks. Two things are computed:

  the normal path   every flag test is folded to "not thrown" and what becomes unreachable is dropped;
  each thrown path  from every protected call, all paths taken when its flag is 1 are followed with a
                    small symbolic machine. Each must do exactly what the scheme above says and nothing
                    else: store the wrapped exception in F and arrive at the one destructor call, or run
                    the destructor through its table slot and resume (a foreign exception, or a throw
                    from end_catch), or terminate when that throws too.

Then the rows from the first statement that holds a protected call up to the destructor call are the
try body, and the destructor's own body, with its accesses through F's captures rewritten to the
method's frame slots, is the finally block. The rethrow at the end of the destructor is what `finally`
does in C#. Straight-line statements between F's construction and that first statement stay in front
of the try: a call there has no landing pad, so an exception from it does not run the finally block.

An invoke names its callee by table slot. When the slot holds a bound runtime helper (the allocator,
the class initializer) or a forwarder to one, the normal path calls the helper directly.

A method may hold several regions, told apart by their destructor calls on the normal path. Regions
that follow one another usually reuse the same frame slots, so F's construction is the last write of
each slot before its destructor call. Regions nest: the inner destructor call is then a protected call
of the outer region, and an exception that passes through must run the destructors inside out. The
destructor is called directly, through its table slot, or as such a protected call; a body that lives
in the other module is used only when it calls nothing.

Where a protected call was replaced by code that cannot throw, the flag is still cleared before and
read after it. Such a read can only see zero when no path from a clear to it holds a call that could
throw, and the test on it is folded like the others. A call cannot throw when neither its function nor
anything that function calls reaches an import or an unknown table slot.

A call with a 64-bit argument or result goes through a small function around its import, which splits
the value for JavaScript; that function is the invoke. An argument passed by value is copied into the
frame between the clear and the call; those statements stay in front of the call.

A try block may be left early. A `return` inside it runs the destructor at that point and then
transfers control: one more destructor call inside the body, followed by rows that only move locals,
restore the stack pointer and jump. Without that call the rows are a jump out of the try block, which
runs the finally block on its way. The same holds from the other side: where F is built deeper than
its destructor call, inside the block that ends right in front of the call, the try block is the rest
of those rows and every jump out of it lands at that block's end.

Anything else is left untouched for the caller to refuse: rows after an early destructor call that
read or write memory or call, a pad that runs its own copy of the destructor call, loops on a thrown
path, a destructor with its own frame, captures that are not plain frame addresses, a protected call
that returns a 64-bit value through the import's wrapper.
"""

from .wasm_exception_regions import CAUGHT_EXCEPTION, _prune, flatten
from .wasm_record_structures import tree

FINALLY_REGION = 0x107
_CONTROL = (0x02, 0x03, 0x04)


class _Unsupported(Exception):
    pass


class _MissingNormalCleanup(_Unsupported):
    pass


def _refuse(condition=True):
    if condition:
        raise _Unsupported()


# ---------------------------------------------------------------------------------------------------------
# A symbolic machine for straight rows: frame addresses, constants and call results; everything else opaque.

class _Machine:
    def __init__(self, binding, frame_local):
        self.binding, self.frame_local = binding, frame_local
        self.stack, self.env, self.effects, self.loads = [], {frame_local: ('fp', 0)}, [], 0
        self.frame_reads = set()

    def clone(self):
        other = _Machine(self.binding, self.frame_local)
        other.stack, other.env, other.effects, other.loads = list(self.stack), dict(self.env), list(self.effects), self.loads
        return other

    def pop(self, count=1):
        _refuse(len(self.stack) < count)
        values = self.stack[len(self.stack) - count:]
        del self.stack[len(self.stack) - count:]
        return values

    @staticmethod
    def at(address, offset):
        if address[0] in ('fp', 'c'):
            return (address[0], address[1] + offset)
        return ('at', address, offset) if offset else address

    def step(self, row):
        op, threw = row[0], self.binding['threw']
        if op == 0x20:
            self.stack.append(self.env.get(row[1], ('local', row[1])))
        elif op in (0x21, 0x22):
            # A path that ends in resume or terminate may reuse the frame pointer's local; it is then just a local.
            value = self.pop()[0]
            if row[1] == self.frame_local and value[0] == 'op' and value[1] in (0x6A, 0x6B) and value[2][0] == 'opaque' and value[2][2] == 0x23:
                value = ('fp', 0)                           # the prologue itself: fp = sp - N
            self.env[row[1]] = value
            if op == 0x22:
                self.stack.append(value)
        elif op == 0x41:
            self.stack.append(('c', row[1]))
        elif op == CAUGHT_EXCEPTION:
            self.stack.append(('caught', row[1]))
        elif op in (0x42, 0x43, 0x44):
            self.stack.append(('k', op, row[1]))
        elif op in (0x23, 0x3F):
            self.stack.append(('opaque', len(self.effects), op))
        elif op == 0x24:
            self.effects.append(('global', row[1], self.pop()[0]))
        elif op == 0x1A:
            self.pop()
        elif op == 0x1B:
            self.stack.append(('op', op) + tuple(self.pop(3)))
        elif 0x28 <= op <= 0x35:
            address = self.at(self.pop()[0], row[2])
            if address == ('c', threw) and op == 0x28:
                self.loads += 1
                self.stack.append(('threw', self.loads))
            else:
                if address[0] == 'fp':
                    self.frame_reads.add(address[1])
                self.stack.append(('ld', op, address))
        elif 0x36 <= op <= 0x3E:
            address, value = self.pop(2)
            address = self.at(address, row[2])
            self.effects.append(('clear',) if (address, value, op) == (('c', threw), ('c', 0), 0x36) else ('store', op, address, value))
        elif op == 0x10:
            signature = self.binding['signature'](row[1])
            _refuse(signature is None)
            arguments = tuple(self.pop(len(signature['params'])))
            fixed = self.binding.get('fixedInvokes', {}).get(row[1])
            if fixed:
                arguments = tuple(('c', value) for value in fixed['fixedArguments']) + arguments
            role = self.binding['roles'].get(row[1]) or ('invoke' if row[1] in self.binding['invokes'] else row[1])
            self.effects.append(('call', role, arguments, row))
            self.stack.extend(('res', len(self.effects) - 1) for _ in signature['results'])
        elif op == 0x11:
            signature = self.binding['type'](row[1])
            _refuse(signature is None)
            index = self.pop()[0]
            arguments = tuple(self.pop(len(signature['params'])))
            self.effects.append(('indirect', index, arguments, row))
            self.stack.extend(('res', len(self.effects) - 1) for _ in signature['results'])
        elif op in (0x45, 0x50) or 0x67 <= op <= 0x69 or 0x79 <= op <= 0x7B or 0x8B <= op <= 0x91 or 0x99 <= op <= 0x9F or 0xA7 <= op <= 0xC4:
            value = self.pop()[0]
            if op == 0xAD:                                  # i64.extend_i32_u
                self.stack.append(('zx', value))
            elif op == 0xA7 and value[0] == 'pack':         # i32.wrap_i64
                self.stack.append(value[1])
            elif op == 0xA7 and value[0] == 'zx':
                self.stack.append(value[1])
            else:
                self.stack.append(('op', op, value))
        elif 0x46 <= op <= 0x4F or 0x51 <= op <= 0x66 or 0x6A <= op <= 0x78 or 0x7C <= op <= 0x8A or 0x92 <= op <= 0x98 or 0xA0 <= op <= 0xA6:
            left, right = self.pop(2)
            constants = left[0] == 'c' and right[0] == 'c'
            if op == 0x6A and {left[0], right[0]} == {'fp', 'c'}:
                self.stack.append(('fp', left[1] + right[1]))
            elif op == 0x6B and (left[0], right[0]) == ('fp', 'c'):
                self.stack.append(('fp', left[1] - right[1]))
            elif op == 0x6A and constants:
                self.stack.append(('c', left[1] + right[1]))
            elif op in (0x46, 0x47) and constants:
                self.stack.append(('c', int((left[1] == right[1]) == (op == 0x46))))
            elif op in (0x46, 0x47):
                self.stack.append(('cmp', op == 0x46, left, right))
            elif op == 0x86 and left[0] == 'zx' and right == ('k', 0x42, 32):     # i64.shl 32
                self.stack.append(('hi', left[1]))
            elif op == 0x84 and {left[0], right[0]} == {'zx', 'hi'}:              # i64.or
                low, high = (left, right) if left[0] == 'zx' else (right, left)
                self.stack.append(('pack', low[1], high[1]))
            elif op == 0x88 and left[0] == 'pack' and right == ('k', 0x42, 32):   # i64.shr_u 32
                self.stack.append(('zx', left[2]))
            else:
                self.stack.append(('op', op, left, right))
        elif op == 0x01:
            pass
        else:
            raise _Unsupported()


# ---------------------------------------------------------------------------------------------------------
# Protected calls.

def _sites(nodes, binding):
    """Every `THREW = 0; invoke(slot, args); [result]; t = THREW; THREW = 0` in the tree, in order, followed by
    every read `t = THREW` at a point where the flag is known to be zero (`call` is None for those)."""
    threw = binding['threw']
    clear = [(0x41, threw), (0x41, 0), (0x36, 2, 0)]
    found = []

    def walk(rows):
        for index, row in enumerate(rows):
            if row[0] in _CONTROL:
                walk(row[1])
                walk(row[2])
            if [tuple(r) for r in rows[index:index + 3]] != clear or index + 3 >= len(rows):
                continue
            call = next((j for j in range(index + 3, min(len(rows), index + 132))
                         if rows[j][0] in (0x10, 0x11)), None)
            if call is None:
                continue
            instruction = rows[call]
            end_args = call
            wrapper = binding.get('fixedInvokes', {}).get(instruction[1]) if instruction[0] == 0x10 else None
            signature = binding['invokes'].get(instruction[1]) if instruction[0] == 0x10 else None
            if instruction[0] == 0x11 and instruction[2] == 0 and rows[call-1][0] == 0x41 and 'invoke_wrapper' in binding:
                wrapped = binding['invoke_wrapper'](rows[call-1][1], instruction[1])
                if wrapped:
                    signature, wrapper = wrapped
                    end_args -= 1
            if signature is None:
                continue
            fixed = wrapper.get('fixedArguments', ()) if wrapper else ()
            arity = len(signature['params']) + 1 - len(fixed)
            # The slot and the arguments are the last expression before the call. Statements in front of it
            # (an argument passed by value is first copied into the frame) are no part of the call.
            machine = _Machine(binding, -1)
            operands = index + 3
            try:
                for at in range(index + 3, end_args):
                    if not machine.stack:
                        operands = at
                    if rows[at][0] in _CONTROL or rows[at][0] in (0x10, 0x11, 0x24, 0x3F, 0x40):
                        raise _Unsupported()
                    machine.step(tuple(rows[at]))
                _refuse(machine.loads or not fixed and rows[operands][0] not in (0x41, 0x20) or len(machine.stack) != arity)
                if arity == 0:
                    operands = end_args
                _refuse(any(r[0] in (0x21, 0x22) or 0x36 <= r[0] <= 0x3E for r in rows[operands:end_args]))
            except _Unsupported:
                continue
            after = call + 1
            result = 0
            if signature['results']:
                if after >= len(rows) or rows[after][0] not in (0x21, 0x1A):
                    continue
                result, after = 1, after + 1
            capture = [tuple(r) for r in rows[after:after + 6]]
            if len(capture) != 6 or capture[:2] != [(0x41, threw), (0x28, 2, 0)] or capture[2][0] != 0x21 or capture[3:] != clear:
                continue
            found.append(dict(rows=rows, start=index, call=call, result=result, flag=rows[after + 2], end=after + 6,
                              operands=operands, argumentsEnd=end_args, slot=(0x41, fixed[0]) if fixed else rows[operands],
                              signature=signature, wrapper=wrapper, argumentsStart=operands if fixed else operands + 1,
                              argumentPrefix=tuple((0x41, value) for value in fixed[1:])))

    walk(nodes)
    return found + _zero_reads(nodes, binding, {(id(site['rows']), site['start']): site['end'] for site in found})


def literal_invokes(nodes, binding):
    """Protected native calls whose reviewed invoke consumes a literal table slot."""
    return [site for site in _sites(nodes, binding)
            if site['call'] is not None and not site['wrapper'] and site['slot'][0] == 0x41]


def _zero_reads(nodes, binding, sites):
    """Reads `t = THREW` that can only see zero.

    Only an invoke import sets the flag, and the scheme clears it after each one. Where a protected call was
    replaced by code that cannot throw, the clear before it and the read after it remain. That code is the
    callee inlined, with whatever control flow it has, or a plain call of the callee: the optimizer drops the
    invoke when nothing beneath the callee can throw, which `cannot_throw` checks again (no import, no
    unknown table slot and no use of the flag anywhere below). On every path from a clear to such a read
    nothing sets the flag, so the read is zero and the test on it never holds. Any other call makes the
    flag unknown again.
    """
    threw = binding['threw']
    clear = [(0x41, threw), (0x41, 0), (0x36, 2, 0)]
    zero, unknown = 'zero', 'unknown'

    def join(a, b):
        if a is None or b is None:
            return b if a is None else a
        return zero if a == zero and b == zero else unknown

    def arrive(labels, depth, state):
        if depth < len(labels):
            label = labels[len(labels) - 1 - depth]
            label[0] = join(label[0], state)

    def walk(rows, state, labels, found):
        index = 0
        while index < len(rows) and state is not None:
            end = sites.get((id(rows), index))
            if end is not None:
                state, index = zero, end
                continue
            head = [tuple(r) for r in rows[index:index + 3]]
            if head == clear:
                state, index = zero, index + 3
                continue
            if head[:2] == [(0x41, threw), (0x28, 2, 0)]:
                if state == zero and len(head) == 3 and head[2][0] == 0x21:
                    found.append(dict(rows=rows, start=index, call=None, result=0, flag=rows[index + 2], end=index + 3, slot=None, signature=None))
                    index += 3
                else:
                    index += 2                              # stays in the code: a method that still reads the flag is refused
                continue
            row = rows[index]
            op = row[0]
            if op in (0x10, 0x11):
                target = ('fn', row[1]) if op == 0x10 else ('slot', rows[index - 1][1]) if index and rows[index - 1][0] == 0x41 else None
                if target is None or 'cannot_throw' not in binding or not binding['cannot_throw'](target):
                    state = unknown
            elif op == 0x02:
                label = [None]
                state = join(walk(row[1], state, labels + [label], found), label[0])
            elif op == 0x03:
                # The head is reached from above and from every branch back to it.
                label, inner = [None], []
                out = walk(row[1], state, labels + [label], inner)
                if join(state, label[0]) != state:
                    label, inner = [None], []
                    out = walk(row[1], unknown, labels + [label], inner)
                found.extend(inner)
                state = out
            elif op == 0x04:
                label = [None]
                yes = walk(row[1], state, labels + [label], found)
                no = walk(row[2], state, labels + [label], found)
                state = join(join(yes, no), label[0])
            elif op in (0x0C, 0x0D):
                arrive(labels, row[1], state)
                if op == 0x0C:
                    state = None
            elif op == 0x0E:
                for depth in list(row[1]) + [row[2]]:
                    arrive(labels, depth, state)
                state = None
            elif op in (0x0F, 0x00):
                state = None
            index += 1
        return state

    found = []
    walk(nodes, unknown, [], found)
    return found


def _index(nodes):
    """id(row) -> (rows, position) for every row and control node."""
    where = {}

    def walk(rows):
        for position, row in enumerate(rows):
            where[id(row)] = (rows, position)
            if row[0] in _CONTROL:
                walk(row[1])
                walk(row[2])

    walk(nodes)
    return where


def _frames(nodes, rows, position):
    """Continuation frames [rows, next position] from the function body down to `rows` at `position`."""
    def walk(current, path):
        if current is rows:
            return path + [[current, position]]
        for index, row in enumerate(current):
            if row[0] in _CONTROL:
                for arm in (row[1], row[2]):
                    found = walk(arm, path + [[current, index + 1, row[0]]])
                    if found:
                        return found
        return None

    frames = walk(nodes, [])
    _refuse(frames is None)
    # Each frame below the first belongs to the control node that opened it.
    kinds = ['top'] + [frames[i][2] for i in range(len(frames) - 1)]
    return [[frame[0], frame[1], kind] for frame, kind in zip(frames, kinds)]


def _truth(machine, value):
    """True/False when decided; otherwise (key, sense): the branch is taken when `key` equals `sense`."""
    if value[0] == 'c':
        return value[1] != 0
    if value[0] == 'op' and value[1] == 0x45:
        inner = _truth(machine, value[2])
        return (not inner) if isinstance(inner, bool) else (inner[0], not inner[1])
    _refuse(value[0] != 'cmp')
    _, equal, left, right = value
    for a, b in ((left, right), (right, left)):
        if a[0] == 'threw' and b == ('c', 1):
            return (a, equal)
    results = {}
    for side in (left, right):
        _refuse(side[0] != 'res')
        effect = machine.effects[side[1]]
        _refuse(effect[0] != 'call')
        results[effect[1]] = (side[1], effect[2])
    _refuse(results.keys() != {'temp-ret', 'type-id'})
    selector, arguments = results['temp-ret']
    wrapper = machine.binding['wrapper']
    _refuse(arguments or results['type-id'][1] != (('c', wrapper),))
    return (('typeid', selector, wrapper), equal)


def _paths(nodes, site, binding, frame_local):
    """All paths taken when this call's flag is 1, each as (effects, terminal).

    A path ends at `unreachable` (after resume or terminate) or, once end_catch has returned without
    throwing, at the next call: the catch is over and control is on its way to the destructor.
    """
    frames = _frames(nodes, site['rows'], site['end'])
    start = _Machine(binding, frame_local)
    start.env[site['flag'][1]] = ('c', 1)
    start.sources, start.settled = {}, False
    work, done = [(frames, start)], []
    while work:
        _refuse(len(done) + len(work) > 24)
        frames, machine = work.pop()
        frames = [list(f) for f in frames]
        for _ in range(600):
            if not frames:
                done.append((machine.effects, 'end'))
                break
            rows, position, _kind = frames[-1]
            if position >= len(rows):
                frames.pop()
                continue
            row = rows[position]
            frames[-1][1] = position + 1
            op = row[0]
            if op == 0x02:
                _refuse(machine.stack)
                frames.append([row[1], 0, 0x02])
            elif op == 0x03:
                _refuse(machine.stack)
                frames.append([row[1], 0, 0x03])
            elif op in (0x04, 0x0D):
                taken = _truth(machine, machine.pop()[0])
                _refuse(machine.stack)
                if not isinstance(taken, bool) and taken[0][0] == 'typeid':
                    key, sense = taken
                    # The retained selector is an SSA result. A second query for the same
                    # wrapper has the same answer even after a successful nested cleanup.
                    previous = next((event[2] for event in reversed(machine.effects)
                                     if event[:2] == ('assume', key)), None)
                    if previous is not None:
                        machine.effects.append(('assume', key, previous))
                        taken = previous == sense
                if not isinstance(taken, bool):
                    key, sense = taken
                    other = machine.clone()
                    other.sources, other.settled = dict(machine.sources), machine.settled
                    other.effects.append(('assume', key, not sense))
                    other_frames = [list(f) for f in frames]
                    if op == 0x04:
                        other_frames.append([row[2], 0, 0x04])
                    work.append((other_frames, other))
                    machine.effects.append(('assume', key, sense))
                    if key[0] == 'threw':
                        # Which invoke did not throw? After end_catch the handler is complete.
                        source = machine.sources.get(key[1])
                        ended = (source is not None and len(source[2]) == 1 and source[2][0][0] == 'c'
                                 and binding['slot_role'](source[2][0][1]) == 'end-catch')
                        (other if sense else machine).settled = ended
                    taken = True
                if op == 0x04:
                    frames.append([row[1] if taken else row[2], 0, 0x04])
                elif taken:
                    # Leaving loops is fine; jumping back to a loop head would repeat user code.
                    _refuse(row[1] + 1 >= len(frames) or frames[len(frames) - 1 - row[1]][2] == 0x03)
                    del frames[len(frames) - 1 - row[1]:]
            elif op == 0x0C:
                _refuse(machine.stack or row[1] + 1 >= len(frames) or frames[len(frames) - 1 - row[1]][2] == 0x03)
                del frames[len(frames) - 1 - row[1]:]
            elif op in (0x0E, 0x0F):
                raise _Unsupported()
            elif op == 0x00:
                done.append((machine.effects, 'unreachable'))
                break
            else:
                before, loads = len(machine.effects), machine.loads
                machine.step(tuple(row))
                if machine.loads != loads:
                    machine.sources[machine.loads] = next((e for e in reversed(machine.effects) if e[:2] == ('call', 'invoke')), None)
                if machine.settled and op in (0x10, 0x11) and len(machine.effects) > before:
                    done.append((machine.effects, 'destructor'))
                    break
        else:
            raise _Unsupported()
    return done


def _check_path(effects, terminal, binding, outer_handler=None):
    """Match one thrown path against the scheme; return what it identifies.

        path     :=  find(wrapper) temp-ret level
        level    :=  cleanup*  ( typeid == wrapper ?  catch  :  cleanup* resume )
        cleanup  :=  clear  invoke(slot, &F)  clear   -- then, if that threw:  find(0) temp-ret terminate
        catch    :=  begin_catch  F.exception = wrapper->ex  clear  invoke(end_catch)  clear
                     -- then the destructor call D(&F);  or, if end_catch threw:  (find-cleanup | find(wrapper)) temp-ret level

    A cleanup runs a finally block for an exception that passes through; a catch stores the exception
    for the destructor to rethrow. Regions nest, so a path may run several: `chains` lists the frame
    objects in the order visited, one chain for the exception thrown by the call and one more for each
    exception thrown by end_catch.
    """
    wrapper = binding['wrapper']
    stream = list(effects)
    position = 0
    chains = [[]]
    found = dict(kind='cleanup', chains=chains, endCatchSlots=[])

    def take(kind, role=None):
        nonlocal position
        _refuse(position >= len(stream) or stream[position][0] != kind or (role is not None and stream[position][1] != role))
        position += 1
        return stream[position - 1], position - 1

    def ahead(offset, kind, role=None):
        at = position + offset
        return at < len(stream) and stream[at][0] == kind and (role is None or stream[at][1] == role)

    def finished(end):
        _refuse(position != len(stream) or terminal != end)

    def terminated():
        last, _ = take('call', 'find-matching-catch')
        _refuse(last[2] != (('c', 0),))
        take('call', 'temp-ret')
        # std::terminate, called directly or through its table slot; `unreachable` follows either way.
        _refuse(position >= len(stream))
        terminate = stream[position]
        advance()
        _refuse(not (terminate[0] == 'call' and not isinstance(terminate[1], str) and terminate[2] == ()
                     or terminate[0] == 'indirect' and terminate[1][0] == 'c' and terminate[2] == ()))
        found['outcome'] = 'terminate'
        finished('unreachable')

    def advance():
        nonlocal position
        position += 1

    def cleanups():
        """Returns True when one of them threw and the path ended in terminate."""
        while ahead(0, 'clear') and ahead(1, 'call', 'invoke'):
            take('clear')
            invoke, _ = take('call', 'invoke')
            _refuse(len(invoke[2]) != 2 or invoke[2][0][0] != 'c' or invoke[2][1][0] != 'fp')
            take('clear')
            rethrown, _ = take('assume')
            _refuse(rethrown[1][0] != 'threw')
            chains[-1].append(('cleanup', invoke[2][1][1], invoke[2][0][1]))
            if rethrown[2]:
                terminated()
                return True
        return False

    def level(exception, selector):
        rejected = False
        while True:
            if cleanups():
                return
            if outer_handler and chains[-1] and ahead(0, 'call', 'type-id'):
                # When end_catch fails during cleanup the compiler can dispatch
                # the replacement exception through a surrounding typed catch.
                outer = outer_handler(stream, exception, selector, position, terminal)
                if outer is not None:
                    found.update(outcome='outer-catch', outerHandler=outer)
                    return
            if not ahead(0, 'call', 'type-id'):
                resumed, _ = take('call', 'resume')
                _refuse(resumed[2] != (exception,) or not chains[-1])
                found['outcome'] = 'resume'
                return finished('unreachable')
            type_id, _ = take('call', 'type-id')
            _refuse(selector is None or type_id[2] != (('c', wrapper),))
            matched, _ = take('assume', ('typeid', selector, wrapper))
            if matched[2]:
                _refuse(rejected)
                break
            rejected = True
        begin, at = take('call', 'begin-catch')
        _refuse(begin[2] != (exception,))
        stored, _ = take('store')
        _refuse(stored[1] != 0x36 or stored[2][0] != 'fp' or stored[3] != ('ld', 0x28, ('res', at)))
        frame_object = stored[2][1]
        chains[-1].append(('store', frame_object, None))
        take('clear')
        ended, _ = take('call', 'invoke')
        _refuse(len(ended[2]) != 1 or ended[2][0][0] != 'c')
        found['endCatchSlots'].append(ended[2][0][1])
        take('clear')
        threw_again, _ = take('assume')
        _refuse(threw_again[1][0] != 'threw')
        if threw_again[2]:
            chains.append([])
            if ahead(0, 'call', 'find-cleanup'):
                _, at = take('call', 'find-cleanup')
                take('call', 'temp-ret')
                return level(('res', at), None)
            again, at = take('call', 'find-matching-catch')
            _refuse(again[2] != (('c', wrapper),))
            _, selector = take('call', 'temp-ret')
            return level(('res', at), selector)
        # D(&F): called directly, through its table slot (the slot first written to a global for the other
        # module's trampoline), or as a protected call of an enclosing region.
        slot_global = None
        if ahead(0, 'global'):
            written, _ = take('global')
            _refuse(written[1] == 0 or written[2][0] != 'c')
            if binding.get('normalCleanupCopy'):
                _refuse(written[1] != binding.get('cleanupDispatchGlobal'))
            slot_global = written[2][1]
        if ahead(0, 'clear'):
            take('clear')
        _refuse(position >= len(stream))
        call = stream[position]
        advance()
        if call[0] == 'call' and call[1] == 'invoke':
            _refuse(len(call[2]) != 2 or call[2][0][0] != 'c' or call[2][1] != ('fp', frame_object) or slot_global is not None)
            destructor = ('slot', call[2][0][1])
        elif call[0] == 'call':
            _refuse(isinstance(call[1], str) or call[2] != (('fp', frame_object),) or slot_global is not None)
            destructor = ('fn', call[1])
        else:
            _refuse(call[0] != 'indirect' or call[1][0] != 'c' or call[2] != (('fp', frame_object),) or slot_global not in (None, call[1][1]))
            destructor = ('slot', call[1][1])
        found.update(outcome='destructor', terminalObject=frame_object, terminalDestructor=destructor, terminalRow=call[3])
        if len(chains) == 1 and chains[0] == [('store', frame_object, None)]:
            found.update(kind='pad', frameObject=frame_object, destructor=destructor, destructorRow=call[3])
        finished('destructor')

    first, at = take('call', 'find-matching-catch')
    _refuse(first[2] != (('c', wrapper),))
    _, selector = take('call', 'temp-ret')
    level(('res', at), selector)
    return found


# ---------------------------------------------------------------------------------------------------------
# The normal path.

def _trim_tail_branches(rows, tails, *, tail_loops=False):
    """Remove a branch that only jumps to where control arrives anyway."""
    while rows and rows[-1][0] == 0x0C and rows[-1][1] in tails:
        rows.pop()
    for index, row in enumerate(rows):
        if row[0] not in _CONTROL:
            continue
        last = index == len(rows) - 1
        if last and row[0] == 0x03 and not tail_loops:
            continue
        # A loop can finish through its last instruction, but a branch to the
        # loop label is a back edge. Blocks inside it still have ordinary exits.
        inner = set() if row[0] == 0x03 else {0}
        if inner and last:
            inner.update(t + 1 for t in tails)
        _trim_tail_branches(row[1], inner, tail_loops=tail_loops)
        _trim_tail_branches(row[2], inner, tail_loops=tail_loops)


def _drop_clears(rows, clear):
    """Remove every `THREW = 0`: on the normal path nothing reads the flag any more."""
    index = 0
    while index < len(rows):
        if rows[index][0] in _CONTROL:
            _drop_clears(rows[index][1], clear)
            _drop_clears(rows[index][2], clear)
        if [tuple(r) for r in rows[index:index + 3]] == clear:
            del rows[index:index + 3]
        else:
            index += 1


class _UnprovedFlagRead(_Unsupported):
    pass


def _fold_normal_flag_captures(nodes, captures, local_webs, binding):
    """Replace normal-path flag reads using the reaching definitions of each individual read."""
    while True:
        _, _, webs = local_webs(nodes)
        locations = _index(nodes)
        changes = {}
        live_flag_read = False
        for web in webs.values():
            zero = {definition for write, definition in web['writes'].items() if write in captures}
            if not zero:
                continue
            for read, definitions in web['reads'].items():
                if not definitions & zero:
                    continue
                live_flag_read = True
                if not definitions <= zero:
                    continue
                rows, at = locations[read]
                tail = rows[at + 1:at + 4]
                length, taken = 1, False
                if tail and tail[0][0] in (0x04, 0x0D):
                    length, taken = 2, False
                elif len(tail) >= 2 and tuple(tail[0]) == (0x45,) and tail[1][0] in (0x04, 0x0D):
                    length, taken = 3, True
                elif (len(tail) == 3 and tuple(tail[0]) == (0x41, 1)
                      and tail[1][0] in (0x46, 0x47) and tail[2][0] in (0x04, 0x0D)):
                    length, taken = 4, tail[1][0] == 0x47
                consumer = rows[at + length - 1]
                if consumer[0] == 0x04:
                    replacement = [(0x02, consumer[1] if taken else consumer[2], [])]
                elif consumer[0] == 0x0D:
                    replacement = [(0x0C, consumer[1])] if taken else []
                else:
                    from .wasm_catch_regions import _unused_call_operand

                    if not _unused_call_operand(rows, at, binding):
                        continue
                    replacement = [(0x41, 0)]
                changes.setdefault(id(rows), (rows, []))[1].append((at, length, replacement))
        if not changes:
            _refuse(live_flag_read)
            break
        for rows, edits in changes.values():
            for at, length, replacement in sorted(edits, reverse=True):
                rows[at:at + length] = replacement
        nodes, _, _ = _prune(nodes)

    for rows in _lists(nodes):
        definitions = [index for index, row in enumerate(rows) if id(row) in captures]
        for index in reversed(definitions):
            _refuse(index == 0 or tuple(rows[index - 1]) != (0x41, 0))
            del rows[index - 1:index + 1]
    return nodes


def _normal_path(nodes, sites, binding, local_webs, wrap=None, frame_local=None, *, flow_flags=False):
    """Fold every flag test to "not thrown"; returns the pruned tree and the call row that replaced each site.

    `wrap(number, site, rows)` may put the rows of one call (arguments, call, result) into a region of its own.
    """
    use_web, def_web, webs = local_webs(nodes)
    where = _index(nodes)
    edits = {}

    # The compiler can pass an earlier invoke's flag as scratch in the final
    # argument of the next invoke. Prove that the uniquely bound callee never
    # observes the incoming value, even when it reuses that local later.
    unused_reads = set()
    prove = binding.get('unused_slot_parameter')
    if prove:
        flag_defs = {id(site['flag']) for site in sites}
        for site in sites:
            if site['call'] is None or site['slot'][0] != 0x41 or site['signature']['params'][-1:] != [0x7f]:
                continue
            read = site['rows'][site['argumentsEnd'] - 1]
            web = webs.get(use_web.get(id(read)))
            # The frame pointer is passed as the same kind of scratch: the callee's own frame is not this one.
            frame = frame_local is not None and tuple(read) == (0x20, frame_local)
            if not frame and (read[0] != 0x20 or not web or len(web['writes']) != 1
                              or not flag_defs.issuperset(web['writes']) or web['reads'][id(read)] != set(web['writes'].values())):
                continue
            type_index = binding['type_index'](site['signature'])
            if type_index is not None:
                proof = prove(site['slot'][1], type_index, len(site['signature']['params']) - 1)
                if proof:
                    unused_reads.add(id(read))
                    site['unusedFrameArgument' if frame else 'unusedFlagArgument'] = proof

    def edit(rows, start, end, replacement):
        edits.setdefault(id(rows), (rows, []))[1].append((start, end, replacement))

    calls, captures = [], set()
    for number, site in enumerate(sites):
        rows = site['rows']
        capture = []
        if flow_flags:
            # Keep definitions until every remaining consumer is proved zero in the
            # pruned normal-path tree. Ordinary local writes stay intact.
            capture = [(0x41, 0), site['flag']]
            captures.add(id(site['flag']))
        if site['call'] is None:
            calls.append(None)
            edit(rows, site['start'], site['end'], capture)
        else:
            type_index = binding['type_index'](site['signature'])
            _refuse(type_index is None)
            # A slot that holds a bound runtime helper (or a forwarder to one) is that helper called directly.
            helper = binding['runtime_helper'](site['slot'][1], type_index) if site['slot'][0] == 0x41 and 'runtime_helper' in binding else None
            call = (0x11, type_index, 0) if helper is None else (0x10, helper)
            calls.append(call)
            arguments = [*site['argumentPrefix'], *rows[site['argumentsStart']:site['argumentsEnd']]]
            if 'unusedFlagArgument' in site or 'unusedFrameArgument' in site:
                arguments[-1] = (0x41, 0)
            called = (arguments + ([tuple(site['slot'])] if helper is None else []) + [call]
                      + list(rows[site['call'] + 1:site['call'] + 1 + site['result']]))
            wrapped = wrap(number, site, called) if wrap is not None else None
            edit(rows, site['start'], site['end'], list(rows[site['start'] + 3:site['operands']]) +
                 (called if wrapped is None else wrapped) + capture)
        if flow_flags:
            continue
        web = def_web.get(id(site['flag']))
        if web is None or set(webs[web]['writes']) != {id(site['flag'])}:
            raise _UnprovedFlagRead()
        for read in webs[web]['reads']:
            if read in unused_reads:
                continue
            use_rows, at = where[read]
            test = [tuple(r) for r in use_rows[at + 1:at + 3]]
            if len(test) != 2 or test[0] != (0x41, 1) or test[1] not in ((0x46,), (0x47,)) or at + 3 >= len(use_rows):
                raise _UnprovedFlagRead()
            consumer = use_rows[at + 3]
            taken = test[1] == (0x47,)                      # flag is 0: `flag != 1` holds, `flag == 1` does not
            if consumer[0] == 0x04:
                edit(use_rows, at, at + 4, [(0x02, consumer[1] if taken else consumer[2], [])])
            elif consumer[0] == 0x0D:
                edit(use_rows, at, at + 4, [(0x0C, consumer[1])] if taken else [])
            else:
                raise _UnprovedFlagRead()
    for rows, changes in edits.values():
        changes.sort(reverse=True)
        for (start, end, _), (later, _, _) in zip(changes[1:], changes):
            _refuse(end > later)
        for start, end, replacement in changes:
            rows[start:end] = replacement
    _drop_clears(nodes, [(0x41, binding['threw']), (0x41, 0), (0x36, 2, 0)])
    if flow_flags:
        nodes = _fold_normal_flag_captures(nodes, captures, local_webs, binding)
    for _ in range(4):
        nodes, _, _ = _prune(nodes)
        before = len(flatten(nodes))
        _trim_tail_branches(nodes, set(), tail_loops=binding.get('trimTailLoops', False))
        if len(flatten(nodes)) == before:
            break
    return nodes, calls


# ---------------------------------------------------------------------------------------------------------
# The Finally object and its destructor.

def _statements(rows, binding, frame_local):
    """Split rows into statements (operand stack empty in between).

    Returns (statements, memory, source). Each statement has its row range and, unless it is a control
    node, the frame offsets it writes, reads and passes as addresses, and whether it is free of calls.
    `memory` maps a frame offset to the last 32-bit value stored there when that is a constant or a frame
    address; `source` maps it to the frame offset that value was copied from.
    """
    machine = _Machine(binding, frame_local)
    memory, source = {}, {}
    out = []
    start = 0
    for index, row in enumerate(rows):
        if row[0] in _CONTROL or row[0] in (0x0C, 0x0D, 0x0E, 0x0F, 0x00) or row[0] >= 0x100 and row[0] != CAUGHT_EXCEPTION:
            if machine.stack and row[0] in (0x04, 0x0D, 0x0E):
                machine.stack.clear()                   # the tested value
            _refuse(machine.stack)
            out.append(dict(start=start, end=index + 1, writes=None))
            # Knowledge about locals does not survive a join; frame slots written so far stay as recorded.
            machine = _Machine(binding, frame_local)
            start = index + 1
            continue
        machine.step(tuple(row))
        if machine.stack:
            continue
        writes, uses, plain = set(), set(), True
        for effect in machine.effects:
            if effect[0] == 'store':
                if effect[2][0] != 'fp':
                    plain = False
                    continue
                at = effect[2][1]
                writes.add(at)
                memory.pop(at, None)
                source.pop(at, None)
                value = effect[3]
                if effect[1] == 0x36:
                    if value[0] == 'ld' and value[1] == 0x28 and value[2][0] == 'fp':
                        source[at] = source.get(value[2][1], value[2][1])
                        value = memory.get(value[2][1], value)
                    if value[0] in ('fp', 'c'):
                        memory[at] = value
            elif effect[0] in ('call', 'indirect'):
                plain = False
                uses |= {a[1] for a in effect[2] if a[0] == 'fp'}
            elif effect[0] != 'clear':
                plain = False
        out.append(dict(start=start, end=index + 1, writes=writes, reads=set(machine.frame_reads), uses=uses, plain=plain))
        machine.effects.clear()
        machine.frame_reads.clear()
        start = index + 1
    _refuse(machine.stack)
    return out, memory, source


def _touches(rows, offsets, binding, frame_local):
    """Does any statement in these rows, at any depth, write, read or pass the address of one of the offsets?"""
    statements, _, _ = _statements(rows, binding, frame_local)
    for statement in statements:
        if statement['writes'] is None:
            node = rows[statement['end'] - 1]
            if node[0] in _CONTROL and (_touches(node[1], offsets, binding, frame_local) or _touches(node[2], offsets, binding, frame_local)):
                return True
        elif (statement['writes'] | statement['reads'] | statement['uses']) & offsets:
            return True
    return False


def _fault_body(function, code, capture_address, frame_local, resolve):
    """F.exception guards both cleanup(*capture, &capture) and a rethrow of that same exception."""
    get = (0x20, 0)
    load = (0x28, 2, 0)
    _refuse(not resolve or len(code) < 20 or code[:4] != [get, load, (0x04,), get]
            or code[4][0] != 0x41 or code[4][1] < 4 or code[4][1] % 4
            or code[5] != (0x6a,) or code[6][0] != 0x21 or code[-5:] != [(0x00,), (0x0b,), get, (0x0f,), (0x0b,)])
    temp = code[6][1]
    read = (0x20, temp)
    _refuse(not 1 <= temp <= len(function['locals']) or function['locals'][temp - 1] != 0x7f
            or code[7:11] != [read, load, load, read])
    cut = next((n for n in range(12, len(code) - 6) if code[n:n + 2] == [get, load]), None)
    _refuse(cut is None)
    module = function.get('foreign')
    cleanup = resolve(module, code[11:cut])
    rethrow = resolve(module, code[cut + 2:-5], rethrow=True)
    _refuse(not cleanup or not rethrow)
    capture = code[4][1] // 4 - 1
    # The callee ignores the address of the closure. Only the captured managed reference reaches it.
    body = [(0x20, frame_local), (0x41, capture_address(capture)), (0x6a,), load, (0x41, 0), *cleanup[0]]
    return body, rethrow[1], [capture], dict(handler='fault', cleanupCall=cleanup[1])


def _destructor_body(function, capture_address, frame_local, first_new_local, binding):
    """The finally body: the destructor's rows before its rethrow, on the caller's frame and fresh locals."""
    code = [tuple(r) for r in function['code']]
    _refuse(function['typeSignature'] != dict(params=[0x7F], results=[0x7F]) or len(code) < 12 or code[-1] != (0x0B,))
    if code[:3] == [(0x20, 0), (0x28, 2, 0), (0x04,)]:
        return _fault_body(function, code, capture_address, frame_local, binding.get('fault_call'))
    # e = F.exception; if (e) { rethrow(e); unreachable }  return F     (rethrow called directly or through its slot)
    direct, indirect = code[-12:-1], code[-13:-1]
    if (direct[2][0] == 0x21 and direct[2][1] != 0 and direct[6][0] == 0x10 and direct == [
            (0x20, 0), (0x28, 2, 0), (0x21, direct[2][1]), (0x20, direct[2][1]), (0x04,), (0x20, direct[2][1]), direct[6],
            (0x00,), (0x0B,), (0x20, 0), (0x0F,)]):
        length, rethrow = 12, dict(functionIndex=direct[6][1])
        rethrow_rows = direct[6:7]
    elif (len(code) >= 13 and indirect[2][0] == 0x21 and indirect[2][1] != 0 and indirect[6][0] == 0x41 and indirect[7][0] == 0x11 and indirect == [
            (0x20, 0), (0x28, 2, 0), (0x21, indirect[2][1]), (0x20, indirect[2][1]), (0x04,), (0x20, indirect[2][1]), indirect[6], indirect[7],
            (0x00,), (0x0B,), (0x20, 0), (0x0F,)]):
        length, rethrow = 13, dict(tableSlot=indirect[6][1])
        rethrow_rows = indirect[6:8]
    else:
        raise _Unsupported()
    verified_rethrow = None
    if binding.get('verifyCleanupCopyRethrow'):
        resolve = binding.get('fault_call')
        proved = resolve(function.get('foreign'), rethrow_rows, rethrow=True) if resolve else None
        _refuse(not proved)
        verified_rethrow = proved[1]
    body = code[:-length]
    out = []
    used = set()
    index = 0
    while index < len(body):
        row = body[index]
        op = row[0]
        _refuse(op in (0x0F, 0x0E) or op in (0x23, 0x24) and row[1] == 0 or op >= 0x100)
        if op in (0x21, 0x22) and row[1] == 0:
            raise _Unsupported()
        if row == (0x20, 0):
            following = body[index + 1] if index + 1 < len(body) else ()
            _refuse(following[:2] != (0x28, 2) or following[2] < 4 or following[2] % 4)
            capture = following[2] // 4 - 1
            used.add(capture)
            out.extend([(0x20, frame_local), (0x41, capture_address(capture)), (0x6A,)])
            index += 2
            continue
        if op in (0x20, 0x21, 0x22):
            row = (op, first_new_local + row[1] - 1)
        out.append(row)
        index += 1
    details = dict(cleanupCopyRethrow=verified_rethrow) if verified_rethrow else {}
    foreign = function.get('foreign')
    needs_relocation = foreign and any(row[0] in (0x10, 0x11, 0x23, 0x24) for row in out)
    relocated = None
    if needs_relocation:
        relocate = binding.get('relocate_finally')
        relocated = relocate(out, foreign) if relocate else None
    if not relocated and binding.get('monitor_finally'):
        relocated = binding['monitor_finally'](out, foreign)
    _refuse(needs_relocation and not relocated)
    if relocated:
        out, calls = relocated
        details['relocatedCalls'] = calls
    nodes = tree(out + [(0x0B,)])
    # No branch may leave the body: its only exit is its end.
    def depth_ok(rows, depth):
        for row in rows:
            if row[0] in _CONTROL:
                _refuse(not depth_ok(row[1], depth + 1) or not depth_ok(row[2], depth + 1))
            elif row[0] in (0x0C, 0x0D):
                _refuse(row[1] >= depth)
        return True
    depth_ok(nodes, 0)
    return nodes, rethrow, sorted(used), details


def _closed(rows, depth=0):
    """No return and no branch out of these rows."""
    for row in rows:
        if row[0] in _CONTROL:
            if not _closed(row[1], depth + 1) or not _closed(row[2], depth + 1):
                return False
        elif row[0] in (0x0C, 0x0D) and row[1] >= depth or row[0] == 0x0F:
            return False
        elif row[0] == 0x0E and any(target >= depth for target in (*row[1], row[2])):
            return False
    return True


def rewrite(code, local_types, first_local, binding, regions, local_webs, *, extend=True, elisions=None):
    """Return (code, local_types) with one try/finally region recovered, or the inputs unchanged."""
    used = {r[1] for r in code if r[0] == 0x10} & (set(binding['roles']) | set(binding['invokes']))
    if not used or 'signature' not in binding:
        return code, local_types
    binding = dict(binding, normalFlagDataflow=True) if extend else binding
    strategies = (binding, dict(binding, trimTailLoops=True)) if (0x03,) in code else (binding,)
    strategies += (dict(strategies[-1], transparentChildren=True),)
    # Last: a protected call may also receive the frame pointer as its ignored final argument.
    strategies += (dict(strategies[-1], frameScratchArguments=True),)
    # Then, without the two widenings above: an early exit whose cleanup copy stands behind the region's block.
    strategies += (dict(strategies[-3], sinkTailExits=True),)
    copy_strategies = []
    for strategy in strategies:
        try:
            # Rows are told apart by identity below: give every instruction its own object.
            return _rewrite([tuple(list(r)) for r in code], tuple(local_types), first_local, strategy, regions, local_webs)
        except _MissingNormalCleanup:
            copy_strategies.append(strategy)
        except (_Unsupported, ValueError, IndexError, KeyError):
            continue
    exit_copy_strategies = []
    for strategy in copy_strategies:
        try:
            return _rewrite([tuple(list(r)) for r in code], tuple(local_types), first_local,
                            dict(strategy, normalCleanupCopy=True), regions, local_webs)
        except _MultipleNormalCleanups:
            exit_copy_strategies.append(strategy)
        except (_Unsupported, ValueError, IndexError, KeyError):
            continue
    for strategy in exit_copy_strategies if extend else ():
        try:
            return _rewrite([tuple(list(r)) for r in code], tuple(local_types), first_local,
                            dict(strategy, normalCleanupCopy=True, cleanupExitCopies=True,
                                 sinkTailExits=True), regions, local_webs)
        except (_Unsupported, ValueError, IndexError, KeyError):
            continue
    if extend and elisions is not None and binding.get('fault_call'):
        for strategy in (strategies[-3], strategies[-2]):
            try:
                return _rewrite([tuple(list(r)) for r in code], tuple(local_types), first_local,
                                dict(strategy, inertCleanup=True), regions, local_webs, elisions=elisions)
            except (_Unsupported, ValueError, IndexError, KeyError):
                continue
    return code, local_types


def frame_pointer(code):
    """The local that holds the frame pointer, from the prologue `fp = sp - N; sp = fp`."""
    head = [tuple(r) for r in code[:6]]
    # fp = sp - N, written as a subtraction or as the addition of -N
    _refuse(len(head) < 6 or head[0] != (0x23, 0) or head[1][0] != 0x41
            or not (head[2] == (0x6B,) and head[1][1] > 0 or head[2] == (0x6A,) and head[1][1] < 0))
    if head[3][0] == 0x21 and head[4] == (0x20, head[3][1]) and head[5] == (0x24, 0):
        return head[3][1]
    if head[3][0] == 0x22 and head[4] == (0x24, 0):
        return head[3][1]
    raise _Unsupported()


def _lists(nodes):
    """Every row list of the tree."""
    yield nodes
    for row in nodes:
        if row[0] in _CONTROL:
            yield from _lists(row[1])
            yield from _lists(row[2])


def _same_destructor(binding, destructor, slot):
    """Does this table slot hold the destructor a region calls on its normal path?"""
    if destructor[0] == 'fn':
        return binding['slot_function'](slot) == destructor[1]
    if slot == destructor[1]:
        return True
    identity = binding.get('slot_identity')
    return identity is not None and identity(slot) is not None and identity(slot) == identity(destructor[1])


def _destructor_call(rows, index, frame_local):
    """The rows of `D(fp + F)` ending at the call rows[index]: returns (first row, frame object, row after)."""
    call = tuple(rows[index])
    start = index
    if call[0] == 0x11:
        _refuse(index < 1 or rows[index - 1][0] != 0x41)
        start -= 1
        if index >= 3 and rows[index - 2][0] == 0x24 and rows[index - 2][1] != 0 and tuple(rows[index - 3]) == tuple(rows[index - 1]):
            start -= 2                                      # `slot; global.set; slot`: the other module's trampoline reads it
    else:
        _refuse(call[0] != 0x10)
    after = index + 1
    _refuse(after >= len(rows) or tuple(rows[after]) != (0x1A,))
    if start and tuple(rows[start-1]) == (0x20,frame_local):
        return start-1, 0, after+1
    _refuse(start < 3 or tuple(rows[start - 3]) != (0x20, frame_local) or rows[start - 2][0] != 0x41 or tuple(rows[start - 1]) != (0x6A,))
    return start - 3, rows[start - 2][1], after + 1


class _MultipleNormalCleanups(_Unsupported):
    pass


def _normal_cleanup_copy(normal, terminal, frame_local, frame_object, destructor, binding, *, exit_copies=None):
    """Bind a pad-only destructor to a normal copy and identify the other exit copies."""
    matches = []
    for rows in _lists(normal):
        for index, row in enumerate(rows):
            if row[0] == 0x10:
                same = destructor == ('fn', row[1])
            elif row[0] == 0x11 and row[2] == 0 and index and rows[index-1][0] == 0x41:
                slot = rows[index-1][1]
                if destructor[0] == 'slot':
                    same = _same_destructor(binding, destructor, slot)
                else:
                    identity = binding.get('slot_identity')
                    same = identity is not None and identity(slot) == destructor
                same = (same and binding['type'](row[1]) == dict(params=[0x7f], results=[0x7f])
                        and (terminal[0] != 0x11 or row[1:] == terminal[1:]))
            else:
                continue
            if not same:
                continue
            try:
                start, address, _ = _destructor_call(rows, index, frame_local)
            except _Unsupported:
                continue
            if address == frame_object:
                _refuse(any(r[0] == 0x24 and r[1] != binding.get('cleanupDispatchGlobal') for r in rows[start:index]))
                matches.append(row)
    _refuse(not matches)
    if len(matches) > 1:
        if exit_copies is None:
            raise _MultipleNormalCleanups()
        # Earlier copies have to be discharged by the same region's exit proof.
        order = {id(row): index for index, row in enumerate(flatten(normal))}
        matches.sort(key=lambda row: order[id(row)])
        exit_copies.update(id(row) for row in matches[:-1])
    return matches[-1]


def _frame_addresses(code, frame_local):
    """`fp - (-k)` is how the compiler writes `fp + k` when the negative constant encodes shorter. Give it the
    usual spelling: `fp + k`, or the offset carried by the load or zero store that uses the address at once."""
    out = list(code[:6])                                    # the prologue
    at = 6
    while at < len(code):
        if code[at] == (0x20, frame_local) and at + 2 < len(code) and code[at + 1][0] == 0x41 and code[at + 1][1] < 0 and code[at + 2] == (0x6B,):
            offset = -code[at + 1][1]
            following = code[at + 3:at + 5]
            if following and 0x28 <= following[0][0] <= 0x35:
                out.extend([(0x20, frame_local), (following[0][0], following[0][1], following[0][2] + offset)])
                at += 4
            elif len(following) == 2 and following[0] in ((0x41, 0), (0x42, 0)) and 0x36 <= following[1][0] <= 0x3E:
                out.extend([(0x20, frame_local), (following[0][0], 0), (following[1][0], following[1][1], following[1][2] + offset)])
                at += 5
            else:
                out.extend([(0x20, frame_local), (0x41, offset), (0x6A,)])
                at += 3
            continue
        out.append(code[at])
        at += 1
    return out


def _exits(body, frame_local, frame_object, destructor, binding):
    """Destructor calls of this region inside its try body: (rows, first row, row after, nesting depth) each."""
    found = []

    def walk(rows, depth):
        for index, row in enumerate(rows):
            if row[0] in _CONTROL:
                walk(row[1], depth + 1)
                walk(row[2], depth + 1)
                continue
            if row[0] not in (0x10, 0x11):
                continue
            try:
                start, addressed, behind = _destructor_call(rows, index, frame_local)
            except _Unsupported:
                continue
            if addressed != frame_object:
                continue
            if row[0] == 0x10:
                same = destructor == ('fn', row[1])
            else:
                same = _same_destructor(binding, destructor, rows[index - 1][1])
            _refuse(not same)                               # another function run on this object is not the scheme
            found.append((rows, start, behind, depth))

    walk(body, 0)
    return found


def _chain(block, target):
    """The nodes from `block` down to the one whose rows are `target`."""
    def walk(node):
        for arm in (node[1], node[2]):
            if arm is target:
                return [node]
            for row in arm:
                if row[0] in _CONTROL:
                    found = walk(row)
                    if found:
                        return [node] + found
        return None

    found = walk(block)
    _refuse(found is None)
    return found


def _reach(rows, distance, level=0):
    """In place: every branch out of these rows crosses exactly `distance` nodes above them, and now one more."""
    for index, row in enumerate(rows):
        op = row[0]
        if op in _CONTROL:
            _reach(row[1], distance, level + 1)
            _reach(row[2], distance, level + 1)
        elif op in (0x0C, 0x0D) and row[1] >= level:
            _refuse(row[1] - level != distance)
            rows[index] = (op, row[1] + 1)
        elif op == 0x0E:
            targets = list(row[1]) + [row[2]]
            _refuse(any(target >= level and target - level != distance for target in targets))
            targets = [target + 1 if target >= level else target for target in targets]
            rows[index] = (op, tuple(targets[:-1]), targets[-1])
        else:
            _refuse(op == 0x0F)


def _without(rows, target, begin):
    """A copy of the tree in which the rows of `target` from `begin` on are replaced by `unreachable`."""
    source = target[:begin] + [(0x00,)] if rows is target else rows
    return [(row[0], _without(row[1], target, begin), _without(row[2], target, begin)) if row[0] in _CONTROL else row for row in source]


def _enclose_exits(chain, deep, body, preparation):
    """Retain every branch label between a protected loop and its common destructor.

    A chain of unconditional first-child blocks has one entry. Preparation can stay
    outside the try, and the different normal exits retain their original local
    assignments inside it. Those assignments cannot throw or bypass the destructor.
    """
    _refuse(any(row[0] in _CONTROL or row[0] in (0x00, 0x0c, 0x0d, 0x0e, 0x0f)
                or row[0] >= 0x100 for row in preparation))
    _refuse(deep is not chain[-1][1] or any(node[0] != 0x02 or node[2] for node in chain))
    nested = (0x02, body, [])
    for parent, child in reversed(list(zip(chain, chain[1:]))):
        _refuse(parent[1][0] is not child)
        suffix = parent[1][1:]
        _refuse(len(suffix) % 2 or any(value[0] not in (0x20, 0x41, 0x42, 0x43, 0x44)
                                      or store[0] != 0x21 for value, store in zip(suffix[::2], suffix[1::2])))
        nested = (0x02, [nested, *suffix], [])
    _refuse(not _closed([nested]))
    return [nested]


_TRANSFER = {0x20, 0x21, 0x22, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x6A, 0x6B, 0x1A, 0x0F, 0x00}


def _leave(rows, depth, frame_local, level=0):
    """The rows that follow an early destructor call, as they stand inside the try block.

    They may only transfer control: locals, constants, the stack pointer's restore, and branches that all
    cross the `depth` nodes between them and the region. Nothing in them can observe whether the finally
    block has run yet, so running it when they leave instead of before them changes nothing. The try block
    is one more node around them: a branch out of it counts one label more.
    """
    out = []
    for index, row in enumerate(rows):
        op = row[0]
        if op in _CONTROL:
            out.append((op, _leave(row[1], depth, frame_local, level + 1), _leave(row[2], depth, frame_local, level + 1)))
        elif op in (0x0C, 0x0D):
            _refuse(row[1] >= level and row[1] - level < depth)
            out.append((op, row[1] + 1) if row[1] >= level else row)
        elif op == 0x0E:
            targets = list(row[1]) + [row[2]]
            _refuse(any(level <= target < level + depth for target in targets))
            targets = [target + 1 if target >= level else target for target in targets]
            out.append((op, tuple(targets[:-1]), targets[-1]))
        elif op == 0x24:
            # sp = fp + N
            _refuse(row[1] != 0 or index < 3 or tuple(rows[index - 3]) != (0x20, frame_local) or rows[index - 2][0] != 0x41 or tuple(rows[index - 1]) != (0x6A,))
            out.append(row)
        else:
            _refuse(op not in _TRANSFER)
            out.append(row)
    if level == 0:
        _refuse(not out or out[-1][0] not in (0x0C, 0x0E, 0x0F, 0x00))
    return out


def _sink_tail_exits(nodes, rows, body, frame_local, frame_object, destructor, binding):
    """An early exit whose copy of the cleanup stands behind the block that holds the region.

    `rows` belong to a block that control leaves only through branches from the try body, and that block is
    followed by a second `D(&F)` and rows that only transfer control. Moving that tail to each of those
    branches changes no path, and puts the cleanup where the other early exits have theirs. Returns the
    number of branches; zero leaves the tree as it was."""
    owner = next(((current, position) for current in _lists(nodes) for position, node in enumerate(current)
                  if node[0] == 0x02 and node[1] is rows), None)
    if owner is None:
        return 0
    parent, position = owner
    tail = parent[position + 1:]
    calls = [index for index, row in enumerate(tail) if row[0] in (0x10, 0x11)]
    if len(calls) != 1:
        return 0
    try:
        start, addressed, behind = _destructor_call(tail, calls[0], frame_local)
    except _Unsupported:
        return 0
    call = tail[calls[0]]
    same = destructor == ('fn', call[1]) if call[0] == 0x10 else _same_destructor(binding, destructor, tail[calls[0] - 1][1])
    transfer = tail[behind:]
    if (start != 0 or addressed != frame_object or not same or not transfer or transfer[-1][0] not in (0x0C, 0x0F, 0x00)
            or any(row[0] not in _TRANSFER and row[0] != 0x0C for row in transfer)):
        return 0
    # The end of the block is not reached by falling through, nor by a branch from outside the try body.
    if _prune(rows)[1]:
        return 0

    def arrivals(current, level):
        for index, row in enumerate(current):
            if row[0] in _CONTROL:
                yield from arrivals(row[1], level + 1)
                yield from arrivals(row[2], level + 1)
            elif row[0] in (0x0C, 0x0D) and row[1] == level:
                yield current, index, level
            elif row[0] == 0x0E and level in (*row[1], row[2]):
                yield None, index, level

    inside = {id(row) for row in body}
    if any(True for _ in arrivals([row for row in rows if id(row) not in inside], 0)):
        return 0
    sites = list(arrivals(body, 0))
    if not sites or any(current is None for current, _, _ in sites):
        return 0

    def moved(distance):
        # The tail stood one node above `rows`; a branch in it now crosses the nodes it was moved into as well.
        return [(0x0C, row[1] + distance) if row[0] == 0x0C else row for row in tail]

    # Later rows of a list first, so that an unconditional branch replaced by several rows shifts nothing.
    for current, index, level in sorted(sites, key=lambda site: -site[1]):
        if current[index][0] == 0x0D:
            current[index] = (0x04, moved(level + 2), [])
        else:
            current[index:index + 1] = moved(level + 1)
    del parent[position + 1:]
    return len(sites)


def _erase_split_cleanup(rows, after, holder, parents, frame_local, frame_object,
                         destructor, object_slots, cleanup, function, rethrow, binding, frame_size):
    """An early branch reaches a second copy of a cleanup with no managed effects."""
    _refuse(holder is rows or id(rows) not in parents or 'functionIndex' not in rethrow
            or not binding.get('fault_call'))
    parent, child = parents[id(rows)]
    _refuse(child != 0 or parent[child][1] is not rows)
    # The other exit goes straight to D(&F) after leaving the block.
    alternate = parent[1:]
    _refuse(len(alternate) < 3)
    call = alternate[-2]
    if call[0] == 0x10:
        same = destructor == ('fn', call[1])
    else:
        same = (call[0] == 0x11 and alternate[-3][0] == 0x41
                and call[2] == 0 and binding['type'](call[1]) == function['typeSignature']
                and _same_destructor(binding, destructor, alternate[-3][1]))
    _refuse(not same or any(row[0] == 0x24 for row in alternate))
    start, addressed, end = _destructor_call(alternate, len(alternate) - 2, frame_local)
    _refuse(start != 0 or end != len(alternate) or addressed != frame_object
            or _touches(rows[after:], object_slots, binding, frame_local))

    # D's ordinary execution may compute and discard a capture address or load
    # an in-bounds initialized word and discard it. Its only exceptional effect
    # must be rethrowing the original exception.
    verified = binding['fault_call'](function.get('foreign'), [(0x10, rethrow['functionIndex'])], rethrow=True)
    _refuse(not verified)
    discarded_reads = []
    position = 0
    while position < len(cleanup):
        row = cleanup[position]
        tail = cleanup[position + 1:position + 4]
        if row == (0x20, frame_local):
            _refuse(len(tail) != 3 or tail[0][0] != 0x41 or not 0 <= tail[0][1] < frame_size
                    or tail[1:] != [(0x6a,), (0x1a,)])
            position += 4
        else:
            _refuse(row[0] != 0x41 or tail[:2] != [(0x28, 2, 0), (0x1a,)]
                    or not binding.get('readable_word') or not binding['readable_word'](row[1]))
            discarded_reads.append(row[1])
            position += 3
    del parent[1:]
    return dict(rethrow=verified[1], discardedReads=discarded_reads)


def finally_object(holder, upto, binding, frame_local, frame_object, function, new_base):
    """F built by the statements of holder[:upto]: its exception slot zero, its captures frame addresses."""
    statements, memory, source = _statements(holder[:upto], binding, frame_local)
    _refuse(memory.get(frame_object) != ('c', 0))

    def capture_address(index):
        value = memory.get(frame_object + 4 + 4 * index)
        _refuse(value is None or value[0] != 'fp')
        return value[1]

    finally_nodes, rethrow, captures, handler = _destructor_body(function, capture_address, frame_local, new_base, binding)
    object_slots = {frame_object} | {frame_object + 4 + 4 * k for k in captures}
    # The lambda object the captures were copied from. Frame offsets are reused over a method's lifetime,
    # so construction is the last write of each slot, not every write.
    lambda_slots = {source[o] for o in object_slots if o in source}
    built = object_slots | lambda_slots
    last = {}
    for position, statement in enumerate(statements):
        for offset in (statement['writes'] or ()):
            if offset in built:
                last[offset] = position
    _refuse(not object_slots <= set(last))
    construction = set(last.values())
    for position in range(min(construction), max(construction)):
        statement = statements[position]
        if position in construction:
            continue
        _refuse(statement['writes'] is None)
        if not statement['writes'] and statement['plain'] and statement['reads'] and statement['reads'] <= lambda_slots:
            construction.add(position)              # the two captures packed into one 64-bit temporary
        else:
            _refuse((statement['writes'] | statement['reads'] | statement['uses']) & built)
    _refuse(any(not statements[n]['plain'] or not statements[n]['writes'] <= built for n in construction))
    begin = statements[max(construction)]['end']
    kept = []
    position = 0
    for statement in sorted(construction):
        kept.extend(holder[position:statements[statement]['start']])
        position = statements[statement]['end']
    kept.extend(holder[position:begin])
    return finally_nodes, rethrow, object_slots, begin, kept, [capture_address(k) for k in captures], handler, lambda_slots


def _rewrite(code, local_types, first_local, binding, regions, local_webs, *, elisions=None):
    frame_local = frame_pointer(code)
    code = _frame_addresses(code, frame_local)
    nodes = tree(code)
    _refuse(flatten(nodes) + [(0x0B,)] != list(code))
    sites = _sites(nodes, binding)
    _refuse(not sites)

    # Thrown paths, on the original tree.
    facts = []
    path_binding = dict(binding, normalCleanupCopy=True) if binding.get('inertCleanup') else binding
    for site in sites:
        if site['call'] is None:
            facts.append(None)
            continue
        try:
            checked = [_check_path(effects, terminal, path_binding) for effects, terminal in _paths(nodes, site, binding, frame_local)]
        except _Unsupported:
            checked = None
        facts.append(checked)

    # The normal path is built on a second tree; plain rows are the same objects in both.
    second = tree(code)
    normal_sites = _sites(second, binding)
    scratch_frame = frame_local if binding.get('frameScratchArguments') else None
    flow_flags = False
    try:
        normal, calls = _normal_path(second, normal_sites, binding, local_webs, frame_local=scratch_frame)
    except _UnprovedFlagRead:
        if not binding.get('normalFlagDataflow'):
            raise
        flow_flags = True
        second = tree(code)
        normal_sites = _sites(second, binding)
        normal, calls = _normal_path(second, normal_sites, binding, local_webs, frame_local=scratch_frame, flow_flags=True)
    unused_arguments = {id(call): site['unusedFlagArgument'] for call, site in zip(calls, normal_sites)
                        if 'unusedFlagArgument' in site}
    unused_frames = {id(call): site['unusedFrameArgument'] for call, site in zip(calls, normal_sites)
                     if 'unusedFrameArgument' in site}
    _refuse(len(calls) != len(facts))
    live = {id(r) for r in flatten(normal)}
    # On the normal path the frame pointer keeps its local for the whole method.
    _refuse(sum(r[0] in (0x21, 0x22) and r[1] == frame_local for r in flatten(normal)) != 1)
    # A call that survives on the normal path is user code and must have fully explained thrown paths;
    # the others are the scheme's own calls (end_catch, a destructor through its slot on a cleanup path).
    protected = [(fact, call) for fact, call in zip(facts, calls) if call is not None and id(call) in live]
    _refuse(not protected or any(fact is None for fact, _ in protected))
    if binding.get('inertCleanup'):
        from .wasm_inert_cleanup import erase

        rewritten, proof = erase(normal, protected, frame_local, abs(code[1][1]), binding,
                                 first_local + len(local_types), local_webs)
        for key, arguments in (('unusedFlagArguments', unused_arguments), ('unusedFrameArguments', unused_frames)):
            checked = [arguments[id(call)] for _, call in protected if id(call) in arguments]
            if checked:
                proof[key] = checked
        elisions.append(proof)
        return rewritten + [(0x0B,)], local_types
    # An invoke of the original tree is this call row on the normal path.
    replaced = {id(site['rows'][site['call']]): call for site, call in zip(sites, calls) if call is not None}
    guarded = {id(call) for call in calls if call is not None}

    # One region per destructor call: every protected call has exactly one path that stores its exception
    # and arrives at a destructor call, and that call is the region's.
    found, exit_copies = {}, set()
    for fact, call in protected:
        pads = [p for p in fact if p['kind'] == 'pad']
        _refuse(len(pads) != 1)
        terminal = pads[0]['destructorRow']
        row = replaced.get(id(terminal), terminal)
        pad_only = id(row) not in live
        if pad_only:
            if not binding.get('normalCleanupCopy'):
                raise _MissingNormalCleanup()
            row = _normal_cleanup_copy(normal, row, frame_local, pads[0]['frameObject'], pads[0]['destructor'], binding,
                                       exit_copies=exit_copies if binding.get('cleanupExitCopies') else None)
            replaced[id(terminal)] = row
        region = found.setdefault(id(row), dict(row=row, frameObject=pads[0]['frameObject'], destructor=pads[0]['destructor'], calls=[]))
        if pad_only:
            region['normalCleanupCopy'] = True
        _refuse(region['frameObject'] != pads[0]['frameObject'] or region['destructor'] != pads[0]['destructor'])
        region['calls'].append((fact, call))
        for path in fact:
            _refuse(any(binding['slot_role'](slot) != 'end-catch' for slot in path['endCatchSlots']))
    order = {id(r): n for n, r in enumerate(flatten(normal))}
    _refuse(any(id(region['row']) not in order for region in found.values()))
    built_regions = sorted(found.values(), key=lambda region: order[id(region['row'])])

    elided, releases = {}, {}
    if binding.get('transparentChildren') and len(built_regions) > 1:
        from .wasm_transparent_cleanup import transparent_children

        elided, resets, checked, fences, releases = transparent_children(
            normal, built_regions, frame_local, abs(code[1][1]), binding, first_local + len(local_types))
    remaining_regions = [region for region in built_regions if id(region['row']) not in elided]

    def children_of(parent):
        seen = set()
        for child in built_regions:
            receiver = child
            while id(receiver['row']) in elided:
                owner = elided[id(receiver['row'])]
                if owner is parent:
                    yield child
                    break
                link = id(receiver['row'])
                _refuse(link in seen)
                seen.add(link)
                receiver = owner
            seen.clear()

    new_locals = tuple(local_types)
    for number, region in enumerate(remaining_regions):
        frame_object, destructor = region['frameObject'], region['destructor']
        rows, index = _index(normal)[id(region['row'])]
        at, addressed, after = _destructor_call(rows, index, frame_local)
        _refuse(addressed != frame_object)
        if destructor[0] == 'fn':
            function = binding['function'](destructor[1])
            evidence = dict(functionIndex=destructor[1])
        else:
            function = binding['slot_body'](destructor[1]) if 'slot_body' in binding else binding['function'](binding['slot_function'](destructor[1]))
            evidence = dict(tableSlot=destructor[1])
        _refuse(function is None or function['locals'] is None)
        new_base = first_local + len(new_locals)
        construct_binding = dict(binding, verifyCleanupCopyRethrow=True) if region.get('normalCleanupCopy') else binding
        if binding.get('monitor_acquire') and binding.get('monitor_release'):
            from .wasm_monitor_cleanup import monitor_acquisition, relocate_monitor_release

            positions = _index(normal)
            acquisitions = [(call, acquired) for _, call in region['calls'] if id(call) in positions and
                            (acquired := monitor_acquisition(*positions[id(call)], frame_local, binding['monitor_acquire']))]
            if len(acquisitions) == 1:
                acquire_call, acquired = acquisitions[0]
                construct_binding = dict(construct_binding, monitor_finally=lambda body, owner:
                                         relocate_monitor_release(body, owner, frame_local, acquired, binding))

        # F is built in the same rows as its destructor call, or in front of the blocks that lead to them:
        # entering a block is not a statement, so the rows on the way down are executed in order.
        holder, upto, between, deep, parents = rows, at, [], None, {}
        for _ in range(8):
            try:
                finally_nodes, rethrow, object_slots, begin, kept, captured, handler, _ = finally_object(holder, upto, construct_binding, frame_local, frame_object, function, new_base)
                break
            except _Unsupported:
                parents = {id(node[1]): (current, position) for current in _lists(normal) for position, node in enumerate(current) if node[0] == 0x02}
                if id(holder) not in parents:
                    holder = None
                    break
                if holder is not rows:
                    between.append(holder[:upto])
                holder, upto = parents[id(holder)]
        else:
            raise _Unsupported()
        if holder is None:
            # Or F is built deeper, inside the block that ends right in front of the destructor call: the try
            # block is then the rest of those rows, and it is left by jumps to that block's end.
            _refuse(at == 0 or rows[at - 1][0] != 0x02)
            block, between, built_in = rows[at - 1], [], []
            for current in _lists(block[1]):
                try:
                    built_in.append((current, finally_object(current, len(current), construct_binding, frame_local, frame_object, function, new_base)))
                except _Unsupported:
                    pass
            _refuse(len(built_in) != 1)
            deep, (finally_nodes, rethrow, object_slots, begin, kept, captured, handler, _) = built_in[0]
        elif holder is not rows:
            between.append(holder[begin:upto])
        # The try block starts at the first statement that holds a protected call. A call between the construction
        # of F and that statement has no landing pad: an exception from it does not run the finally block.
        for passed in between:
            for statement in _statements(passed, binding, frame_local)[0]:
                _refuse(statement['writes'] is None or any(id(r) in guarded for r in passed[statement['start']:statement['end']]))
            _refuse(_touches(passed, object_slots, binding, frame_local))
        body = deep[begin:] if deep is not None else rows[begin:at] if holder is rows else rows[:at]
        lead = 0
        for statement in _statements(body, binding, frame_local)[0]:
            if statement['writes'] is None or any(id(r) in guarded for r in body[statement['start']:statement['end']]):
                break
            lead = statement['end']
        prefix, body = body[:lead], body[lead:]
        relocated = handler.get('relocatedCalls', ())
        if relocated and 'monitorAcquire' in relocated[0]:
            from .wasm_monitor_cleanup import paired_lock

            _refuse(not paired_lock(kept + prefix, body, acquire_call, frame_local, abs(code[1][1]),
                                    relocated[0], binding))
        # A `return` (or any jump) out of the try block runs the destructor at that point and then leaves:
        # one more destructor call inside the body, followed by rows that only transfer control. Without the
        # call those rows are a jump out of the try block, which runs the finally block on its way.
        new_locals += tuple(function['locals'])
        sunk = 0
        if binding.get('sinkTailExits') and deep is None and not _closed(body):
            sunk = _sink_tail_exits(normal, rows, body, frame_local, frame_object, destructor, binding)
        leaving = _exits(body, frame_local, frame_object, destructor, binding)
        _refuse(len({id(exit_rows) for exit_rows, _, _, _ in leaving}) != len(leaving))
        transfers = []
        for exit_rows, start, behind, depth in leaving:
            transfers.append((exit_rows, _leave(exit_rows[behind:], depth, frame_local)))
            del exit_rows[start:]
        _refuse(not body or not _closed(finally_nodes))
        exit_blocks = 0
        split_cleanup = None
        if deep is None:
            if not _closed(body):
                _refuse(leaving or len(remaining_regions) != 1)
                split_cleanup = _erase_split_cleanup(rows, after, holder, parents, frame_local, frame_object,
                                                      destructor, object_slots, finally_nodes, function, rethrow,
                                                      binding, abs(code[1][1]))
                _reach(body, 0)
        else:
            chain = _chain(block, deep)
            _, falls_through, targets = _prune(body)
            if any(target < len(chain) - 1 for target in targets):
                _refuse(leaving)
                body = _enclose_exits(chain, deep, body, kept + prefix)
                exit_blocks = len(chain)
            else:
                # The only exit jumps to the destructor. No other path can arrive there.
                _reach(body, len(chain) - 1)
                last = all(below is above[1][-1] or above[2] and below is above[2][-1] for above, below in zip(chain, chain[1:]))
                _refuse(falls_through and not last)
                _, falls, arrivals = _prune(_without(block[1], deep, begin))
                _refuse(falls or 0 in arrivals)
        # Inside the region F belongs to the scheme alone.
        _refuse(_touches(prefix + body, object_slots, binding, frame_local) or _touches(finally_nodes, object_slots, binding, frame_local))
        # Every protected call of the region is inside its try block.
        inside = {id(r) for r in flatten(body)}
        inherited = list(children_of(region))
        _refuse(any(id(releases.get(id(call), call)) not in inside
                    and all(call is not other['row'] for other in remaining_regions)
                    for covered in (region, *inherited) for _, call in covered['calls']))
        for exit_rows, transfer in transfers:
            exit_rows.extend(transfer)
        marker = (FINALLY_REGION, len(regions) + number)
        if handler.get('handler'):
            marker += (handler['handler'],)
        if exit_blocks:
            rows[at-1:after] = kept + prefix + [marker, (0x02, body, []), (0x02, finally_nodes, [])]
        elif deep is not None:
            deep[:] = kept + prefix + [marker, (0x02, body, []), (0x02, finally_nodes, [])]
            del rows[at:after]
        elif holder is rows:
            rows[:after] = kept + prefix + [marker, (0x02, body, []), (0x02, finally_nodes, [])]
        else:
            rows[:after] = prefix + [marker, (0x02, body, []), (0x02, finally_nodes, [])]
            holder[:begin] = kept
        if function.get('foreign'):
            evidence['segmentSha256'] = function['foreign']
        region.update(marker=marker, body=body, record=dict(
            frameObject=frame_object, protectedCalls=len(region['calls']),
            destructor=dict(evidence, sha256=function['sha256']), rethrowFunction=rethrow, captures=captured, **handler,
            **(dict(normalCleanupCopy=True) if region.get('normalCleanupCopy') else {}),
            **(dict(normalFlagDataflow=True) if flow_flags else {}),
            **(dict(earlyExits=len(leaving)) if leaving else {}),
            **(dict(tailExits=sunk) if sunk else {}),
            **(dict(nestedExitBlocks=exit_blocks) if exit_blocks else {})))
        if split_cleanup:
            region['record']['splitCleanup'] = split_cleanup
        if inherited:
            region['record']['transparentChildren'] = [child['transparent'] for child in inherited]
        proofs = [unused_arguments[id(call)] for _, call in region['calls'] if id(call) in unused_arguments]
        if proofs:
            region['record']['unusedFlagArguments'] = proofs
        proofs = [unused_frames[id(call)] for _, call in region['calls'] if id(call) in unused_frames]
        if proofs:
            region['record']['unusedFrameArguments'] = proofs

    # Regions nest. A foreign exception, or one thrown by end_catch, must run the destructor of the call's own
    # region and then of each enclosing region, in that order, before it resumes; one that is stored for a
    # region's destructor must arrive at that region's destructor call.
    parents = {}

    def nest(rows, parent):
        for index, row in enumerate(rows):
            if row[0] == FINALLY_REGION:
                parents[row[1]] = parent
                nest(rows[index + 1][1], row[1])
            elif row[0] in _CONTROL and not (index and rows[index - 1][0] == FINALLY_REGION):
                nest(row[1], parent)
                nest(row[2], parent)

    nest(normal, None)
    by_marker = {region['marker'][1]: region for region in remaining_regions}
    for region in built_regions:
        lineage = [region]
        while id(lineage[-1]['row']) in elided:
            parent = elided[id(lineage[-1]['row'])]
            _refuse(any(parent is item for item in lineage))
            lineage.append(parent)
        while parents[lineage[-1]['marker'][1]] is not None:
            lineage.append(by_marker[parents[lineage[-1]['marker'][1]]])
        for fact, _ in region['calls']:
            for path in fact:
                # A chain starts where the exception was thrown: at the call, then at the region whose
                # end_catch threw, which is the one the previous chain stored its exception in.
                base, reached, complete = 0, None, False
                for chain in path['chains']:
                    owners = lineage[base:]
                    _refuse(len(chain) > len(owners))
                    for stage, owner in zip(chain, owners):
                        _refuse(stage[1] != owner['frameObject'] or stage[0] == 'store' and stage is not chain[-1])
                        _refuse(stage[0] == 'cleanup' and not _same_destructor(binding, owner['destructor'], stage[2]))
                    if chain:
                        reached, complete = owners[len(chain) - 1], base + len(chain) == len(lineage)
                        if chain[-1][0] == 'store':
                            base += len(chain) - 1
                if path['outcome'] == 'resume':
                    _refuse(not complete)
                elif path['outcome'] == 'destructor':
                    row = replaced.get(id(path['terminalRow']), path['terminalRow'])
                    _refuse(reached is None or row is not reached['row'] or path['chains'][-1][-1][0] != 'store')

    if elided:
        from .wasm_cleanup_storage import prove_lifetimes
        from .wasm_transparent_cleanup import remove_fences

        _refuse(not set(checked) <= {id(row) for row in flatten(normal)})
        prove_lifetimes(normal, checked, resets, binding, frame_local, local_webs, first_local + len(new_locals))
        normal = remove_fences(normal, fences)
    flat = flatten(normal)
    remaining = {r[1] for r in flat if r[0] == 0x10} & (set(binding['roles']) | set(binding['invokes']))
    _refuse(remaining or any(tuple(r) == (0x41, binding['threw']) for r in flat))
    _refuse(any(id(row) in exit_copies for row in flat))
    # Each region had one destructor call; another call of a destructor left in the code is not the scheme's.
    for region in built_regions:
        kind, value = region['destructor']
        _refuse(kind == 'fn' and any(tuple(r) == (0x10, value) for r in flat))
        _refuse(kind == 'slot' and any(tuple(r) == (0x41, value) and flat[n + 1][0] == 0x11 for n, r in enumerate(flat[:-1])))
    regions.extend(region['record'] for region in remaining_regions)
    return flat + [(0x0B,)], new_locals
