"""Recover typed `catch` clauses by following what each protected call does when it throws.

IL2CPP compiles `try { ... } catch (T) { H }` to a C++ handler that only decides and leaves; the C# handler
body H is ordinary code after it. Under Emscripten JS exceptions every call of the try block is an
`invoke_*` import followed by a test of the thrown flag, and the C++ handler is a landing pad:

    THREW = 0; invoke(slot, args); t = THREW; THREW = 0;  if (t == 1) -> pad
    pad:   exc = find_matching_catch(WRAPPER); if (getTempRet0() != typeid(WRAPPER)) resume(exc)
           w = begin_catch(exc)
           k = invoke(catch-class, usage)                    threw -> leave
           a = invoke(class-assignable, k, w->ex->klass)     threw -> leave
           if (a) { push w->ex on the method's active exceptions; end_catch(); -> H }
           throw w again:  e = allocate_exception; *e = w->ex; invoke(throw, e, WRAPPER, 0)     -> leave
    leave: find_matching_catch(); invoke(end_catch); resume          (terminate when end_catch throws too)
    H:     the handler, which pops the active exception where it ends

How the compiler lays this out in blocks is not assumed. From every protected call all paths taken when
its flag is 1 are followed with the symbolic machine of the finally recovery, and each must be one of the
paths above and nothing else. A call whose paths are explained becomes one `try` of its own: everything
that can throw in the original try block is such a call, so this is the same protection, and a handler
then starts from exactly the state before the call that threw. The catch clause goes where the test of
the flag went when the flag was 1:

    if (t == 1) br L                   try { call } catch (T) { goto L; }
    if (t != 1) br L                   try { call; goto L; } catch (T) { }
    if (t == 1) { A } else { B }       { { try { call } catch (T) { goto A; }  B; goto end; }  A: ... }  end:

Behind the test, on the one path that reaches the handler, every decision of the pad is folded the way
that path takes it and the pad's own rows are removed; what the other paths ran is then unreachable and
goes with them. So the code's own blocks still lead from the test to H, whatever their shape. The pops of
the active exception are removed.

A handler that uses the caught exception reads the top of the method's active exceptions; the catch clause
then also assigns the caught object to a local of its own, and those reads become reads of that local.

Left untouched for the caller to refuse: a handler that reads anything the pad wrote, a pad that runs
destructors of enclosing regions, several clauses on one try, an active-exception stack used in any other
way.
"""

from .wasm_exception_regions import CAUGHT_EXCEPTION, EXCEPTION_REGION, _prune, flatten
from .wasm_finally_regions import _CONTROL, _Machine, _Unsupported, _frame_addresses, _frames, _normal_path, _refuse, _sites, frame_pointer
from .wasm_record_structures import tree

def _decide(machine, value, binding):
    """True/False when decided; otherwise (key, sense): the branch is taken when `key` holds as `sense`."""
    if value[0] == 'c':
        return value[1] != 0
    if value[0] == 'op' and value[1] == 0x45:
        inner = _decide(machine, value[2], binding)
        return (not inner) if isinstance(inner, bool) else (inner[0], not inner[1])
    if value[0] == 'res':
        # The result of the class-assignable helper: does this clause take the exception?
        effect = machine.effects[value[1]]
        _refuse(effect[:2] != ('call', 'invoke') or not effect[2] or effect[2][0][0] != 'c'
                or binding['helper'](effect[2][0][1]) != 'class-assignable')
        return (('assignable', value[1]), True)
    _refuse(value[0] != 'cmp')
    _, equal, left, right = value
    for a, b in ((left, right), (right, left)):
        if a[0] == 'threw' and b == ('c', 1):
            return (a, equal)
        if a[0] == 'res' and b == ('c', 0):
            inner = _decide(machine, a, binding)
            return (inner[0], not equal)
    roles = set()
    for side in (left, right):
        _refuse(side[0] != 'res')
        roles.add(machine.effects[side[1]][1])
    _refuse(roles != {'temp-ret', 'type-id'})
    return ('typeid', equal)


def _paths(nodes, site, binding, frame_local):
    """All paths taken when this call's flag is 1, each as (effects, terminal, rows, decisions, entry).

    A path ends at `unreachable`, or as 'handler' when end_catch has been called outside any pad of its
    own: the C++ handler is over and the C# handler starts behind that row. The flag is tested once, right
    behind the call: `entry` is that test (its row, the three rows of its condition, and the way it goes).
    `rows` are the plain rows the path ran after it, `decisions` the tests it took after it, each with the
    way it went.
    """
    frames = _frames(nodes, site['rows'], site['end'])
    start = _Machine(binding, frame_local)
    start.env[site['flag'][1]] = ('c', 1)
    start.rows, start.decisions, start.entry = [], [], None
    nested = binding.get('enclosingCleanup', False)
    start.selectors, start.flag_sources, start.settled = {}, {}, False
    work, done = [(frames, start)], []
    while work:
        _refuse(len(done) + len(work) > (96 if nested else 48))
        frames, machine = work.pop()
        frames = [list(f) for f in frames]
        for _ in range(900):
            _refuse(not frames)
            rows, position, _kind = frames[-1]
            if position >= len(rows):
                frames.pop()
                continue
            row = rows[position]
            frames[-1][1] = position + 1
            op = row[0]
            if op in (0x02, 0x03):
                _refuse(machine.stack)
                frames.append([row[1], 0, op])
            elif op in (0x04, 0x0D):
                condition_value = machine.pop()[0]
                taken = _decide(machine, condition_value, binding)
                _refuse(machine.stack)
                if isinstance(taken, bool):
                    condition = [tuple(r) for r in machine.rows]
                    flag = site['flag'][1]
                    _refuse(machine.entry is not None or machine.decisions or condition[-3:-1] != [(0x20, flag), (0x41, 1)]
                            or condition[-1] not in ((0x46,), (0x47,)))
                    defaults = machine.rows[:-3]
                    _refuse(len(defaults) % 2 or any(value[0] != 0x41 or write[0] != 0x21 or write[1] in (flag,frame_local)
                                                      for value,write in zip(defaults[::2],defaults[1::2])))
                    machine.entry, machine.rows = (row, machine.rows[-3:], taken, defaults), []
                else:
                    key, sense = taken
                    if nested and key == 'typeid':
                        from .wasm_finally_regions import _truth
                        key, sense = _truth(machine, condition_value)
                        if key in machine.selectors:
                            holds = machine.selectors[key]
                            machine.effects.append(('assume', key, holds))
                            taken = holds == sense
                            machine.decisions.append((row, taken))
                            if op == 0x04:
                                frames.append([row[1] if taken else row[2], 0, 0x04])
                            elif taken:
                                _refuse(row[1]+1 >= len(frames) or frames[-1-row[1]][2] == 0x03)
                                del frames[-1-row[1]:]
                            continue
                    other = machine.clone()
                    other.rows, other.decisions, other.entry = list(machine.rows), machine.decisions + [(row, False)], machine.entry
                    other.selectors, other.flag_sources, other.settled = dict(machine.selectors), dict(machine.flag_sources), machine.settled
                    if nested and key[0] == 'typeid':
                        machine.selectors[key], other.selectors[key] = sense, not sense
                    other.effects.append(('assume', key, not sense))
                    other_frames = [list(f) for f in frames]
                    if op == 0x04:
                        other_frames.append([row[2], 0, 0x04])
                    machine.effects.append(('assume', key, sense))
                    machine.decisions = machine.decisions + [(row, True)]
                    if nested and key[0] == 'threw':
                        from .wasm_enclosing_cleanup import ended_catch
                        kind = ended_catch(machine.effects, machine.flag_sources.get(key[1]), binding)
                        success = other if sense else machine
                        if kind == 'handler':
                            done.append((success.effects, 'handler', success.rows, success.decisions, success.entry))
                            if success is machine:
                                work.append((other_frames, other))
                                break
                        elif kind == 'destructor':
                            success.settled = True
                        if kind != 'handler' or success is machine:
                            work.append((other_frames, other))
                    else:
                        work.append((other_frames, other))
                    taken = True
                if op == 0x04:
                    frames.append([row[1] if taken else row[2], 0, 0x04])
                elif taken:
                    _refuse(row[1] + 1 >= len(frames) or frames[len(frames) - 1 - row[1]][2] == 0x03)
                    del frames[len(frames) - 1 - row[1]:]
            elif op == 0x0C:
                _refuse(machine.stack or row[1] + 1 >= len(frames) or frames[len(frames) - 1 - row[1]][2] == 0x03)
                del frames[len(frames) - 1 - row[1]:]
            elif op in (0x0E, 0x0F):
                raise _Unsupported()
            elif op == 0x00:
                done.append((machine.effects, 'unreachable', machine.rows, machine.decisions, machine.entry))
                break
            else:
                loads = machine.loads
                machine.step(tuple(row))
                if nested and machine.loads != loads and machine.effects and machine.effects[-1][:2] == ('call', 'invoke'):
                    machine.flag_sources[machine.loads] = len(machine.effects) - 1
                machine.rows.append(row)
                if nested and machine.settled and op in (0x10, 0x11):
                    done.append((machine.effects, 'destructor', machine.rows, machine.decisions, machine.entry))
                    break
                if op == 0x10 and binding['roles'].get(row[1]) == 'end-catch':
                    _refuse(machine.stack)
                    _refuse(machine.entry is None)
                    done.append((machine.effects, 'handler', machine.rows, machine.decisions, machine.entry))
                    break
        else:
            raise _Unsupported()
    return done


def _check_path(effects, terminal, binding):
    """Match one thrown path against the scheme in the module text; return what it identifies."""
    wrapper = binding['wrapper']
    stream = list(effects)
    position = 0
    found = dict(clauses=[])
    nested = binding.get('enclosingCleanup', False)

    def take(kind, role=None):
        nonlocal position
        _refuse(position >= len(stream) or stream[position][0] != kind or (role is not None and stream[position][1] != role))
        position += 1
        return stream[position - 1], position - 1

    def ahead(offset, kind, role=None):
        at = position + offset
        return at < len(stream) and stream[at][0] == kind and (role is None or stream[at][1] == role)

    def finished(end, outcome):
        _refuse(position != len(stream) or terminal != end)
        found['outcome'] = outcome
        return found

    def enclosing(exception, selector):
        from .wasm_enclosing_cleanup import outer_path
        _refuse(not nested)
        found['outerCleanup'] = outer_path(stream, exception, selector, position, terminal, binding)
        found['outcome'] = 'enclosing-cleanup'
        return found

    def threw():
        """The flag test after an invoke of the pad: did it throw?"""
        take('clear')
        tested, _ = take('assume')
        _refuse(tested[1][0] != 'threw')
        return tested[2]

    def leave():
        # The exception leaves the C++ handler: end_catch as a cleanup, then on to the caller.
        if nested and ahead(0, 'call', 'find-matching-catch'):
            first, at = take('call', 'find-matching-catch')
            _refuse(first[2] != (('c', wrapper),))
        else:
            _, at = take('call', 'find-cleanup')
        _, selector = take('call', 'temp-ret')
        take('clear')
        ended, _ = take('call', 'invoke')
        _refuse(len(ended[2]) != 1 or ended[2][0][0] != 'c' or binding['slot_role'](ended[2][0][1]) != 'end-catch')
        if threw():
            last, _ = take('call', 'find-matching-catch')
            _refuse(last[2] != (('c', 0),))
            take('call', 'temp-ret')
            _refuse(position >= len(stream))
            terminate = stream[position]
            nonlocal_advance()
            _refuse(not (terminate[0] == 'call' and not isinstance(terminate[1], str) and terminate[2] == ()
                         or terminate[0] == 'indirect' and terminate[1][0] == 'c' and terminate[2] == ()))
            return finished('unreachable', 'terminate')
        if nested and not ahead(0, 'call', 'resume'):
            return enclosing(at, selector)
        resumed, _ = take('call', 'resume')
        _refuse(resumed[2] != (('res', at),))
        return finished('unreachable', 'leave')

    def nonlocal_advance():
        nonlocal position
        position += 1

    first, exception = take('call', 'find-matching-catch')
    _refuse(first[2] != (('c', wrapper),))
    _, selector = take('call', 'temp-ret')
    type_id, _ = take('call', 'type-id')
    _refuse(type_id[2] != (('c', wrapper),))
    matched, _ = take('assume', ('typeid', selector, wrapper) if nested else 'typeid')
    if not matched[2]:
        if nested and not ahead(0, 'call', 'resume'):
            return enclosing(exception, selector)
        resumed, _ = take('call', 'resume')
        _refuse(resumed[2] != (('res', exception),))
        return finished('unreachable', 'foreign')
    begin, caught = take('call', 'begin-catch')
    _refuse(begin[2] != (('res', exception),))
    thrown = ('ld', 0x28, ('res', caught))
    found['wrapped'] = thrown
    while True:
        take('clear')
        looked, klass = take('call', 'invoke')
        _refuse(len(looked[2]) != 2 or looked[2][0][0] != 'c' or looked[2][1][0] != 'c' or binding['helper'](looked[2][0][1]) != 'catch-class')
        if threw():
            return leave()
        take('clear')
        asked, answer = take('call', 'invoke')
        _refuse(len(asked[2]) != 3 or asked[2][0][0] != 'c' or binding['helper'](asked[2][0][1]) != 'class-assignable'
                or asked[2][1:] != (('res', klass), ('ld', 0x28, thrown)))
        if threw():
            return leave()
        taken, _ = take('assume')
        _refuse(taken[1] != ('assignable', answer))
        found['clauses'].append(looked[2][1][1])
        if taken[2]:
            break
        if not (ahead(0, 'clear') and ahead(1, 'call', 'invoke')):
            # No clause takes it: the wrapper is thrown again.
            _, copy = take('call', 'allocate-exception')
            stored, _ = take('store')
            _refuse(stored[1:] != (0x36, ('res', copy), thrown))
            take('clear')
            again, _ = take('call', 'invoke')
            _refuse(len(again[2]) != 4 or again[2][0][0] != 'c' or again[2][1:] != (('res', copy), ('c', wrapper), ('c', 0)))
            found['throwSlot'] = again[2][0][1]
            if threw():
                return leave()
            return finished('unreachable', 'rethrown')
    # Push on the active exceptions: stack[count] = w->ex; count = count + 1.
    pushed, _ = take('store')
    counted, _ = take('store')
    _refuse(pushed[1] != 0x36 or pushed[3] != thrown or counted[1] != 0x36)
    address = pushed[2]
    if address[0] == 'fp':
        base, count = address, None                         # the stack is known to be empty: stack[0]
        _refuse(counted[2] != ('fp', base[1] + 4) or counted[3] != ('c', 1))
    else:
        _refuse(address[0] != 'op' or address[1] != 0x6A or address[2][0] != 'fp')
        base = address[2]
        count = ('ld', 0x28, ('fp', base[1] + 4))
        _refuse(address[3] != ('op', 0x74, count, ('c', 2)) or counted[2] != ('fp', base[1] + 4)
                or counted[3] not in (('op', 0x6A, count, ('c', 1)), ('op', 0x6A, ('c', 1), count)))
    found['stack'] = base[1]
    if nested and ahead(0, 'clear'):
        take('clear')
        ended, _ = take('call', 'invoke')
        _refuse(len(ended[2]) != 1 or ended[2][0][0] != 'c' or binding['slot_role'](ended[2][0][1]) != 'end-catch')
        if not threw():
            return finished('handler', 'handler')
        first, exception = take('call', 'find-matching-catch')
        _refuse(first[2] != (('c', wrapper),))
        _, selector = take('call', 'temp-ret')
        return enclosing(exception, selector)
    ended, _ = take('call', 'end-catch')
    _refuse(ended[2] != ())
    return finished('handler', 'handler')


def _frame_aliases(code, frame_local, local_webs):
    """Write `fp + N` wherever a local is read that can only hold it.

    The active exceptions are addressed through a local that was set to their frame address once. The same
    local is used for other things later, so what a read sees is decided by its reaching definitions; and
    the frame pointer's own local may be reused on paths that leave the method, so the same is checked for
    every `fp` written here.
    """
    use_web, def_web, webs = local_webs(tree(code))
    prologue = next(row for row in code[:6] if row[0] in (0x21, 0x22) and row[1] == frame_local)
    pointer = webs[def_web[id(prologue)]]['writes'][id(prologue)]
    address, spans, copies = {}, {}, {}
    for index, row in enumerate(code):
        if row[0] != 0x21 or row[1] == frame_local or not index:
            continue
        key = def_web[id(row)]
        if len(webs[key]['writes']) != 1 or 'entry' in webs[key]['defs']:
            continue
        if index >= 3 and code[index-3] == (0x20,frame_local) and code[index-2][0] == 0x41 and code[index-1] == (0x6A,):
            read = code[index-3]
            if webs[use_web[id(read)]]['reads'][id(read)] == {pointer}:
                address[key] = code[index-2][1]
                spans[key] = range(index-3,index+1)
        elif code[index-1][0] == 0x20:
            # A copied address inherits the unique value reaching this particular read.
            read = code[index-1]
            copies.setdefault(use_web[id(read)], []).append(key)
            spans[key] = range(index-1,index+1)
    if not address:
        return code
    pending = list(address)
    while pending:
        source = pending.pop()
        for dest in copies.get(source, ()):
            if dest not in address:
                address[dest] = address[source]
                pending.append(dest)
    dropped = {i for key in address for i in spans[key]}
    out, written = [], []
    for index, row in enumerate(code):
        if index in dropped:
            continue
        if row[0] == 0x20 and use_web.get(id(row)) in address:
            written.append((0x20, frame_local))
            out.extend([written[-1], (0x41, address[use_web[id(row)]]), (0x6A,)])
        else:
            out.append(row)
    written_ids = {id(row) for row in written}
    out = [row if id(row) in written_ids else tuple(list(row)) for row in out]
    prologue = next(row for row in out[:6] if row[0] in (0x21, 0x22) and row[1] == frame_local)
    use_web, def_web, webs = local_webs(tree(out))
    pointer = webs[def_web[id(prologue)]]['writes'][id(prologue)]
    for read in written:
        _refuse(webs[use_web[id(read)]]['reads'][id(read)] != {pointer})
    return out


def _read_top(rows, stack, local, binding, frame_local):
    """Replace every read of the top of the active exceptions by a read of `local`; returns how many."""
    count = ('ld', 0x28, ('fp', stack + 4))
    index_ = ('op', 0x74, count, ('c', 2))
    base = ('fp', stack)
    below = ('op', 0x74, ('op', 0x6B, count, ('c', 1)), ('c', 2))
    tops = {('ld', 0x28, base), ('ld', 0x28, ('at', base, 0)),
            ('ld', 0x28, ('op', 0x6B, ('op', 0x6A, index_, base), ('c', 4))), ('ld', 0x28, ('op', 0x6B, ('op', 0x6A, base, index_), ('c', 4))),
            ('ld', 0x28, ('op', 0x6A, base, below)), ('ld', 0x28, ('op', 0x6A, below, base))}
    replaced = 0
    for row in rows:
        if row[0] in _CONTROL:
            replaced += _read_top(row[1], stack, local, binding, frame_local)
            replaced += _read_top(row[2], stack, local, binding, frame_local)
    again = True
    while again:
        again = False
        machine, begins = None, []
        for index, row in enumerate(rows):
            if row[0] in _CONTROL or row[0] in (0x0C, 0x0D, 0x0E, 0x0F, 0x00) or row[0] >= 0x100:
                machine = None
                continue
            if machine is None:
                machine, begins = _Machine(binding, frame_local), []
            try:
                machine.step(tuple(row))
            except _Unsupported:
                machine = None
                continue
            depth = len(machine.stack)
            begins = begins[:depth] + [index] * (depth - len(begins[:depth]))
            if machine.stack and machine.stack[-1] in tops and 0x28 <= row[0] <= 0x35:
                rows[begins[-1]:index + 1] = [(0x20, local)]
                replaced += 1
                again = True
                break
            machine.effects.clear()
    return replaced


def _lists(nodes):
    yield nodes
    for row in nodes:
        if row[0] in _CONTROL:
            yield from _lists(row[1])
            yield from _lists(row[2])


def _drop_pops(rows, stack, binding, frame_local, aliases):
    """Remove every `count = count - 1` of the active exceptions (and their `count = 0`); returns how many pops."""
    removed = 0
    index = start = 0
    machine = _Machine(binding, frame_local)
    machine.env.update(aliases)
    while index < len(rows):
        row = rows[index]
        if row[0] in _CONTROL or row[0] in (0x0C, 0x0D, 0x0E, 0x0F, 0x00) or row[0] >= 0x100:
            if row[0] in _CONTROL:
                removed += _drop_pops(row[1], stack, binding, frame_local, aliases)
                removed += _drop_pops(row[2], stack, binding, frame_local, aliases)
            machine = _Machine(binding, frame_local)
            machine.env.update(aliases)
            index += 1
            start = index
            continue
        try:
            machine.step(tuple(row))
        except _Unsupported:
            machine = _Machine(binding, frame_local)
            machine.env.update(aliases)
            index += 1
            start = index
            continue
        index += 1
        if machine.stack:
            continue
        count = ('ld', 0x28, ('fp', stack + 4))
        if machine.effects in ([('store', 0x36, ('fp', stack + 4), ('op', 0x6B, count, ('c', 1)))],
                               [('store', 0x36, ('fp', stack + 4), ('c', 0))]):
            removed += machine.effects[0][3] != ('c', 0)
            del rows[start:index]
            index = start
        machine.effects.clear()
        start = index
    return removed


def _uses(rows, offsets, binding, frame_local, aliases, *, check_overlaps=False):
    """Does any row left read one of these frame words, store to it, or take its address as a value?"""
    memory_widths = (4, 8, 4, 8, 1, 1, 2, 2, 1, 1, 2, 2, 4, 4, 4, 8, 4, 8, 1, 2, 1, 2, 4)

    def holds(value):
        return isinstance(value, tuple) and (value[:1] == ('fp',) and value[1] in offsets or any(holds(part) for part in value[1:]))

    machine = None
    for row in rows:
        if row[0] in _CONTROL or row[0] in (0x0C, 0x0D, 0x0E, 0x0F, 0x00) or row[0] >= 0x100:
            if row[0] in _CONTROL and any(
                    _uses(arm, offsets, binding, frame_local, aliases, check_overlaps=check_overlaps) for arm in row[1:]):
                return True
            machine = None
            continue
        if machine is None:
            machine = _Machine(binding, frame_local)
            machine.env.update(aliases)
        if check_overlaps and 0x28 <= row[0] <= 0x3E:
            operands = 1 if row[0] < 0x36 else 2
            if len(machine.stack) >= operands:
                address = machine.at(machine.stack[-operands], row[2])
                width = memory_widths[row[0] - 0x28]
                if address[0] == 'fp' and any(address[1] < at + 4 and at < address[1] + width for at in offsets):
                    return True
        try:
            machine.step(tuple(row))
        except _Unsupported:
            machine = None
            continue
        if machine.frame_reads & offsets or any(holds(effect) for effect in machine.effects) or any(holds(value) for value in machine.stack):
            return True
        machine.effects.clear()
        machine.frame_reads.clear()
    return False


def _frame_operand_read_windows(code, at, binding, local_webs, widths):
    """Prove where a call can dereference one frame pointer operand."""
    # Count the completed arguments, not the instructions that produce them.
    # Only expressions above our pointer may be evaluated here.
    operands = _Machine(dict(threw=binding.get('threw')), -1)
    for index in range(at, min(at + 16, len(code))):
        row = code[index]
        if row[0] == 0x10:
            read_signature = binding.get('signature')
            signature = read_signature(row[1]) if read_signature else None
            describe = binding.get('function')
            target = describe(row[1]) if describe else None
            later = len(operands.stack)
        elif row[0] == 0x11 and row[2] == 0 and index > at and code[index - 1][0] == 0x41:
            read_signature = binding.get('type')
            signature = read_signature(row[1]) if read_signature else None
            describe = binding.get('unique_slot_body')
            target = describe(code[index - 1][1], row[1]) if describe else None
            later = len(operands.stack) - 1
        elif row[0] in (0x20, 0x41, 0x42, 0x43, 0x44, 0x28, 0x29, 0x2A, 0x2B):
            try:
                operands.step(row)
            except _Unsupported:
                return None
            continue
        else:
            return None
        if not signature:
            return None
        params = signature['params']
        argument = len(params) - later - 1
        if argument < 0 or params[argument] != 0x7f:
            return None
        if row[0] == 0x10:
            unused = binding.get('unused_frame_parameter')
            if unused and unused(row[1], argument):
                return ()
        if not target or target['typeSignature'] != signature:
            return None
        body = [tuple(list(row)) for row in target['code']]
        # Every live read of the incoming address must immediately consume it
        # as the base of a scalar load. Other uses of the register after a
        # local.set are independent of this argument.
        nodes = tree(body)
        if flatten(nodes) + [(0x0b,)] != body:
            return None
        uses, _, webs = local_webs(nodes)
        reads = []
        for pos, instruction in enumerate(body[:-1]):
            if instruction != (0x20, argument) or id(instruction) not in uses:
                continue
            if 'entry' not in webs[uses[id(instruction)]]['reads'][id(instruction)]:
                continue
            load = body[pos+1]
            if load[0] not in widths or not 0x28 <= load[0] <= 0x35:
                return None
            reads.append((load[2], widths[load[0]]))
        return reads
    return None


def _disjoint_frame(code, pointer, protected, binding, local_webs):
    """The catch stack may start at fp itself. Prove the full extent of every other use."""
    if frame_pointer(code) != pointer or code[3] != (0x21, pointer):
        return False
    size = abs(code[1][1])
    if any(not 0 <= word <= size - 4 for word in protected):
        return False
    widths = {0x28:4, 0x29:8, 0x2A:4, 0x2B:8, 0x2C:1, 0x2D:1, 0x2E:2, 0x2F:2,
              0x36:4, 0x37:8, 0x38:4, 0x39:8, 0x3A:1, 0x3B:2}
    def separate(offset, count):
        return (0 < count <= size and 0 <= offset <= size-count and
                all(offset+count <= p or offset >= p+4 for p in protected))

    _, definitions, webs = local_webs(tree(code))
    positions = {id(row):i for i,row in enumerate(code)}
    for i, row in enumerate(code):
        if row[0] in (0x21, 0x22) and row[1] == pointer and i != 3:
            return False
        if row != (0x20, pointer) or i == 4:
            continue
        tail = code[i+1:i+5]
        if tail[:3] == [(0x41, size), (0x6A,), (0x24, 0)]:
            continue
        if tail and tail[0][0] in widths and tail[0][0] < 0x36 and separate(tail[0][2], widths[tail[0][0]]):
            continue
        if (len(tail) >= 2 and (tail[0][0] in (0x41, 0x42, 0x43, 0x44)
                               or tail[0][0] == 0x20 and tail[0][1] != pointer)
                and tail[1][0] in widths and tail[1][0] >= 0x36 and separate(tail[1][2], widths[tail[1][0]])):
            continue
        # A frame word can be updated in place without observing the active
        # exception stack. Both the read and the write must be disjoint.
        if (tail and tail[0] == row and len(code) > i+5 and tail[1][0] == 0x28
                and tail[2][0] == 0x41 and tail[3] in ((0x6A,), (0x6B,))
                and code[i+5][0] == 0x36 and separate(tail[1][2], 4)
                and separate(code[i+5][2], 4)):
            continue
        at = i + 1
        offset = 0
        if len(tail) >= 2 and tail[0][0] == 0x41 and tail[1] == (0x6A,):
            at += 2
            offset = tail[0][1]
        if 0 <= offset < size:
            reads = _frame_operand_read_windows(code, at, binding, local_webs, widths)
            if reads is not None and all(separate(offset+displacement, width) for displacement, width in reads):
                continue
        if len(tail) < 3 or tail[0][0] != 0x41 or tail[1] != (0x6A,):
            return False
        if len(tail) == 4 and tail[2][0] == 0x41 and tail[3][0] == 0x10:
            count = tail[2][1]
            if separate(offset, count) and binding.get('frame_zero') and binding['frame_zero'](tail[3][1], offset, count):
                continue
        if tail[2][0] != 0x21:
            return False
        # An unbox pointer and the address of a zero-initialized value can join at
        # the return. Every use reached by our address must be a bounded typed load.
        web = webs[definitions[id(tail[2])]]
        reached = [positions[site]+1 for site, defs in web['reads'].items() if web['writes'][id(tail[2])] in defs]
        if not reached or any(j >= len(code) or code[j][0] not in (0x28, 0x29, 0x2A, 0x2B)
                              or not separate(offset+code[j][2], widths[code[j][0]]) for j in reached):
            return False
    return True


def _split_reused_frame(code, local_types, first_local, local_webs):
    """Keep a frame address live independently of a register later used by the landing pad."""
    pointer = frame_pointer(code)
    _refuse(not any(row[0] in (0x21,0x22) and row[1] == pointer for row in code[4:]))
    uses, definitions, webs = local_webs(tree(code))
    prologue = code[3]
    initial = webs[definitions[id(prologue)]]['writes'][id(prologue)]
    fresh = first_local + len(local_types)
    out = list(code)
    out[3] = (prologue[0],fresh)
    for i,row in enumerate(code):
        if row != (0x20,pointer) or id(row) not in uses:
            continue
        sources = webs[uses[id(row)]]['reads'][id(row)]
        if initial in sources:
            _refuse(sources != {initial})
            out[i] = (0x20,fresh)
    return out, tuple(local_types)+(0x7f,)


def _fold_rethrows(code, binding, regions):
    """A handler whose only continuation rethrows its caught object can rethrow at the catch site."""
    from .wasm_open_context import _definitions, _exit_paths
    verify = binding.get('rethrow')
    if not verify or not any(row[0]==CAUGHT_EXCEPTION for row in code):
        return code
    jumps = _exit_paths(code)
    reaching = _definitions(code)
    replacements = {}
    for i,row in enumerate(code):
        if row[0]!=CAUGHT_EXCEPTION or i+2>=len(code) or code[i+1][0]!=0x21:
            continue
        at=i+2
        while at<len(code):
            if code[at]==(0x0b,):
                at+=1
            elif at in jumps and jumps[at]>at:
                at=jumps[at]
            else:
                break
        if (at+2>=len(code) or code[at]!=(0x20,code[i+1][1]) or code[at+1][0]!=0x10
                or code[at+2]!=(0x00,) or i+1 not in reaching(code[at])):
            continue
        proof=verify(code[at+1][1])
        if proof:
            replacements[i]=(0x00,'managed-rethrow',row[1])
            regions[row[1]]['rethrow']=proof
    if not replacements:
        return code
    out=[replacements.get(i,row) for i,row in enumerate(code) if i-1 not in replacements]
    return flatten(_prune(tree(out))[0])+[(0x0b,)]


def join_construction_regions(code, regions, local_webs, readable_word=None):
    """Join consecutive allocation and construction sites with the same exceptional exit."""
    from .wasm_enclosing_cleanup import CLEANUP_CAPTURE

    def destination(rows, after, arm):
        frames = _frames(nodes, rows, after) + [(arm, 0, 0x04)]
        for _ in range(32):
            if not frames:
                return ('end',)
            block, pos, _ = frames[-1]
            if pos == len(block):
                frames.pop()
                continue
            row = block[pos]
            if row[0] != 0x0c:
                return (id(block), pos)
            depth = len(frames) - 1 - row[1]
            if depth < 0:
                return None
            if frames[depth][2] == 0x03:
                return ('loop', id(frames[depth][0]))
            del frames[depth:]
        return None

    def same_exit(left, right, left_arm, right_arm, left_index, right_index, rows, after):
        handler = left.get('handler')
        if handler != right.get('handler'):
            return False
        if handler == 'cleanup-jump':
            if (left['pendingCleanup'] != right['pendingCleanup']
                    or left_arm[:1] != [(CLEANUP_CAPTURE, left_index)]
                    or right_arm[:1] != [(CLEANUP_CAPTURE, right_index)]):
                return False
            left_arm, right_arm = left_arm[1:], right_arm[1:]
        elif handler == 'jump' and left['usageAddress'] == right['usageAddress']:
            if (len(left_arm) >= 2 and len(right_arm) >= 2 and left_arm[0] == (CAUGHT_EXCEPTION, left_index)
                    and right_arm[0] == (CAUGHT_EXCEPTION, right_index) and left_arm[1] == right_arm[1]
                    and left_arm[1][0] == 0x21):
                left_arm, right_arm = left_arm[2:], right_arm[2:]
        else:
            return False
        if left_arm == right_arm:
            return len(left_arm) == 1 and left_arm[0][0] == 0x0c and left_arm[0][1] > 0
        if left_arm == [(0x0c, 1)] and not right_arm:
            target = destination(rows, after, left_arm)
            return target is not None and target == destination(rows, after + 2, right_arm)
        return False

    def operands(rows):
        index = 0
        while index < len(rows):
            row = rows[index]
            if row[0] not in (0x20, 0x41):
                return False
            if row[0] == 0x41 and rows[index + 1:index + 2] == [(0x28, 2, 0)]:
                if not readable_word or not readable_word(row[1]):
                    return False
                index += 1
            index += 1
        return True

    nodes = tree(code)
    changed = False
    for rows in _lists(nodes):
        i = 0
        while i+3 < len(rows):
            first, allocation, second, construction = rows[i:i+4]
            i += 1
            if (first[0] != EXCEPTION_REGION or second[0] != EXCEPTION_REGION
                    or allocation[0] != 0x04 or construction[0] != 0x04):
                continue
            left, right = regions[first[1]], regions[second[1]]
            if ('tableSlot' not in left or 'tableSlot' not in right
                    or not same_exit(left, right, allocation[2], construction[2], first[1], second[1], rows, i + 1)):
                continue
            a, b = allocation[1], construction[1]
            call = b[:-1] if b and b[-1][0] == 0x0c else b
            if (len(a) not in (4,5) or a[0][0] != 0x41 or a[1] != (0x28,2,0) or a[-1][0] != 0x21
                    or not (len(a)==4 and a[2][0]==0x10 or len(a)==5 and a[2][0]==0x41 and a[3][0]==0x11)
                    or len(call)<2 or call[0] != (0x20,a[-1][1]) or call[-1][0] not in (0x10,0x11)
                    or not operands(call[1:-1])):
                continue
            # If the constructor throws, WASM has already stored its receiver. C# assigns the
            # result of new only on success. No use on the exceptional path may see that difference.
            marker = (0x21,a[-1][1])
            construction[2].insert(0,marker)
            try:
                _, definitions, webs = local_webs(nodes)
                web = webs[definitions[id(marker)]]
                observed = any(web['writes'][id(marker)] in reaching for reaching in web['reads'].values())
            finally:
                del construction[2][0]
            if observed:
                continue
            allocation[1].extend(b)
            del rows[i+1:i+3]
            left['protectedCallSlots'] = [left['tableSlot'],right['tableSlot']]
            changed = True
    return flatten(nodes)+[(0x0b,)] if changed else code


def rewrite(code, local_types, first_local, binding, regions, local_webs):
    """Return (code, local_types) with every typed catch recovered, or the inputs unchanged."""
    used = {r[1] for r in code if r[0] == 0x10} & (set(binding['roles']) | set(binding['invokes']))
    if not used or 'signature' not in binding or 'slot_role' not in binding:
        return code, local_types
    original = [tuple(list(r)) for r in code]
    try:
        recovered, types = _rewrite(original, tuple(local_types), first_local, binding, regions, local_webs)
    except (_Unsupported, ValueError, IndexError, KeyError, StopIteration):
        try:
            split, types = _split_reused_frame(original, local_types, first_local, local_webs)
            recovered, types = _rewrite(split, types, first_local, binding, regions, local_webs)
        except (_Unsupported, ValueError, IndexError, KeyError, StopIteration):
            return code, local_types
    return _fold_rethrows(_fold_zero_tests(recovered, binding, local_webs), binding, regions), types


def _preserves_threw(row, depth=0):
    """A structured expression can read memory and branch internally without changing the invoke flag."""
    op = row[0]
    if op in (0x02, 0x04):
        return all(_preserves_threw(child, depth+1) for arm in row[1:] for child in arm)
    if op in (0x0c, 0x0d):
        return 0 <= row[1] < depth
    return op in (0x1a, 0x20, 0x21, 0x22) or 0x28 <= op <= 0x35 or 0x41 <= op <= 0x66


def _private_frame_stores(rows, code, binding):
    """Check straight-line expressions whose only writes go inside this invocation's stack allocation."""
    frame = frame_pointer(code)
    if any(row[0] in (0x21, 0x22) and row[1] == frame for row in code[4:]):
        return False
    size = abs(code[1][1])
    widths = (4, 8, 4, 8, 1, 2, 1, 2, 4)
    remaining = 320  # Total instructions inspected in callees, including repeated calls.

    def private_effects(instructions, machine, calls):
        nonlocal remaining
        for row in instructions:
            op = row[0]
            if op == 0x10:
                fn = row[1]
                if fn in calls or fn in binding['roles'] or fn in binding['invokes'] or len(calls) >= 8:
                    return False
                # The original signature determines operand order, including a hidden result address.
                signature = binding['signature'](fn)
                if not signature or signature['results']:
                    return False
                arguments = machine.pop(len(signature['params']))
                if (len(arguments) == 2 and arguments[0][0] == 'fp' and arguments[1][0] == 'c'
                        and 0 < arguments[1][1] <= size and 0 <= arguments[0][1] <= size - arguments[1][1]
                        and binding.get('frame_zero') and binding['frame_zero'](fn, arguments[0][1], arguments[1][1])):
                    continue
                callee = binding['function'](fn) if binding.get('function') else None
                if not callee or callee['typeSignature'] != signature or callee['code'][-1:] != [(0x0b,)]:
                    return False
                body = callee['code'][:-1]
                remaining -= len(body) + 1
                if remaining < 0:
                    return False
                child = _Machine(binding, None)
                child.env = dict(enumerate(arguments))
                if body[-1:] == [(0x0f,)]:
                    body = body[:-1]
                if not private_effects(body, child, calls + (fn,)):
                    return False
                continue
            if not (op in (0x1a, 0x1b, 0x20, 0x21, 0x22) or 0x28 <= op <= 0x3e or 0x41 <= op <= 0xc4):
                return False
            if calls and row == (0x41, binding['threw']):
                return False
            machine.step(row)
            if machine.loads:
                return False
            if 0x36 <= op <= 0x3e:
                store = machine.effects.pop()
                if store[0] != 'store' or store[2][0] != 'fp' or not 0 <= store[2][1] <= size - widths[op-0x36]:
                    return False
        return not machine.stack and not machine.effects

    return private_effects(rows, _Machine(binding, frame), ())


def _fold_zero_tests(code, binding, local_webs):
    """A private result writer can retain an obsolete invoke flag test and landing pad."""
    helpers = set(binding['roles']) | set(binding['invokes'])
    remaining = {row[1] for row in code if row[0] == 0x10 and row[1] in helpers}
    if not remaining or any(binding['roles'].get(fn) != 'find-matching-catch' for fn in remaining):
        return code
    address = (0x41, binding['threw'])
    clear = [address, (0x41, 0), (0x36, 2, 0)]
    nodes = tree(code)
    try:
        sites = _sites(nodes, binding)
        accounted = set()
        for site in sites:
            _refuse(site['call'] is not None)
            rows, start, end = site['rows'], site['start'], site['end']
            _refuse(rows[end:end + 3] != clear)
            # The clear dominates this read across sibling expressions. A branch inside one
            # of them can target only its own labels, and no call or store may alias THREW.
            before = start
            while before and _preserves_threw(rows[before - 1]):
                before -= 1
            if before < 3 or rows[before - 3:before] != clear:
                while before >= 3 and rows[before-3:before] != clear:
                    before -= 1
                _refuse(before < 3 or not _private_frame_stores(rows[before:start], code, binding))
            accounted.update(id(rows[i]) for i in (before - 3, start, end))
        _refuse(not sites or accounted != {id(row) for row in code if row == address})
        normal, _ = _normal_path(nodes, sites, binding, local_webs)
        result = flatten(normal) + [(0x0B,)]
        _refuse(any(row == address or row[0] == 0x10 and row[1] in remaining for row in result))
        _refuse([r for r in code if r[0] == EXCEPTION_REGION] != [r for r in result if r[0] == EXCEPTION_REGION])
        return result
    except (_Unsupported, ValueError, KeyError, IndexError):
        return code


def _deepen(rows, level=0):
    """In place: these rows now sit inside one more block; a branch out of them counts one label more."""
    for index, row in enumerate(rows):
        op = row[0]
        if op in _CONTROL:
            _deepen(row[1], level + 1)
            _deepen(row[2], level + 1)
        elif op in (0x0C, 0x0D) and row[1] >= level:
            rows[index] = (op, row[1] + 1)
        elif op == 0x0E:
            targets = [target + 1 if target >= level else target for target in list(row[1]) + [row[2]]]
            rows[index] = (op, tuple(targets[:-1]), targets[-1])


def _place(nodes, row):
    """The row list that holds this row, and its position."""
    for rows in _lists(nodes):
        for position, current in enumerate(rows):
            if current is row:
                return rows, position
    raise _Unsupported()


def _fold(rows, dead, decisions):
    """The rows without the pad: its own rows removed, its tests replaced by the way the handler path took them."""
    out = []
    for row in rows:
        if id(row) in dead:
            continue
        taken = decisions.get(id(row))
        if row[0] == 0x0D and taken is not None:
            if taken:
                out.append((0x0C, row[1]))
        elif row[0] == 0x04 and taken is not None:
            out.append((0x02, _fold(row[1] if taken else row[2], dead, decisions), []))
        elif row[0] in _CONTROL:
            out.append((row[0], _fold(row[1], dead, decisions), _fold(row[2], dead, decisions)))
        else:
            out.append(row)
    return out


def _strip_caught(rows):
    """Remove the assignment of the caught object from every clause: no handler reads it."""
    for index, row in enumerate(rows):
        if row[0] in _CONTROL:
            _strip_caught(row[1])
            _strip_caught(row[2])
            if index and rows[index - 1][0] == EXCEPTION_REGION and row[2][:1] and row[2][0][0] == CAUGHT_EXCEPTION:
                del row[2][:2]


def _unused_call_operand(code, index, binding):
    """Can this local.get be replaced without the surviving direct call observing its value?"""
    prove = binding.get('unused_frame_parameter')
    if not prove or code[index][0] != 0x20:
        return None
    for at in range(index+1, min(len(code), index+33)):
        row = code[at]
        if row[0] == 0x10:
            signature = binding['signature'](row[1])
            if signature:
                argument = len(signature['params']) - (at-index)
                if 0 <= argument and signature['params'][argument] == 0x7f:
                    return prove(row[1], argument)
            return None
        # Each intervening operand pushes exactly one value and consumes none.
        if row[0] not in (0x20, 0x41, 0x42, 0x43, 0x44):
            break
    return None


def _rewrite(code, local_types, first_local, binding, regions, local_webs):
    frame_local = frame_pointer(code)
    code = [tuple(list(row)) for row in _frame_addresses(code, frame_local)]
    code = _frame_aliases(code, frame_local, local_webs)
    nodes = tree(code)
    _refuse(flatten(nodes) + [(0x0B,)] != list(code))
    sites = _sites(nodes, binding)

    # Thrown paths: which calls have a handler, and what the path to it runs and decides.
    handled, dead, decisions = [], {}, {}
    shared = binding.get('sharedCleanup', False)
    typed, protected, pending = {}, {}, []
    positions_in_source = {id(row): i for i, row in enumerate(code)} if shared else {}
    for site in sites:
        if site['call'] is None:
            continue
        constant_slot = site['slot'][0] == 0x41
        if (not constant_slot and not binding.get('localCallSlots')
                or constant_slot and (binding['helper'](site['slot'][1]) or binding['slot_role'](site['slot'][1]))):
            continue
        try:
            traces = _paths(nodes, site, binding, frame_local)
            if shared:
                pending.append((site, traces))
            paths = [(_check_path(effects, terminal, binding), rows, taken, entry)
                     for effects, terminal, rows, taken, entry in traces]
            outer = None
            if binding.get('enclosingCleanup'):
                from .wasm_enclosing_cleanup import enclosing_destructor
                outer = enclosing_destructor(paths, binding)
        except _Unsupported:
            continue
        entries = [path for path in paths if path[0]['outcome'] == 'handler']
        # One clause and its handler; every other path leaves the method. (Several clauses: not yet.)
        _refuse(len(entries) != 1 or len(entries[0][0]['clauses']) != 1)
        fact, rows, taken, entry = entries[0]
        if shared:
            source_call = id(site['rows'][site['call']])
            handler_effects, = (trace[0] for trace in traces if trace[1] == 'handler')
            dispatch = next(id(effect[3]) for effect in handler_effects if effect[:2] == ('call', 'type-id'))
            typed[dispatch] = fact
            protected[source_call] = (site, fact, dispatch)
        if outer:
            fact['enclosingCleanup'] = outer
        for row in rows:
            dead[id(row)] = row
        for row, way in taken:
            _refuse(decisions.setdefault(id(row), way) != way)
        handled.append((site, fact, entry))
    _refuse(not handled)
    if shared:
        from .wasm_enclosing_cleanup import CLEANUP_CAPTURE, attach_shared_cleanups
        attach_shared_cleanups(pending, typed, protected, handled, dead, decisions, binding, frame_local)
        handled.sort(key=lambda item: positions_in_source[id(item[0]['rows'][item[0]['call']])])
    stack = {fact['stack'] for _, fact, _ in handled if 'stack' in fact}
    _refuse(len(stack) != 1)
    stack = stack.pop()
    caught = first_local + len(local_types)
    calls = []
    # Last call first: what is done to one call moves only rows behind the calls still to do.
    for site, fact, (consumer, condition, thrown, defaults) in reversed(handled):
        holder = site['rows']
        after = site['end'] + len(defaults)
        _refuse(any(id(row) in dead for row in holder[site['start']:after])
                or [id(r) for r in holder[site['end']:after]] != [id(r) for r in defaults])
        # The test stands right behind the call, or as the first rows of blocks opened right behind it.
        target, at = _place(nodes, condition[0])
        _refuse(len(target) < at + 4 or target[at + 1] is not condition[1] or target[at + 2] is not condition[2] or target[at + 3] is not consumer)
        if target is holder:
            _refuse(at != after)
        else:
            first = holder[after:after + 1]
            while first and first[0][0] == 0x02 and first[0][1] is not target:
                first = first[0][1][:1]
            _refuse(not first or first[0][0] != 0x02 or first[0][1] is not target or at != 0)
        type_index = binding['type_index'](site['signature'])
        _refuse(type_index is None)
        # A slot that holds a bound runtime helper (or a forwarder to one) is that helper called directly.
        constant_slot = site['slot'][0] == 0x41
        helper = binding['runtime_helper'](site['slot'][1], type_index) if constant_slot and 'runtime_helper' in binding else None
        call = tuple([0x11, type_index, 0] if helper is None else [0x10, helper])
        called = ([*site['argumentPrefix'], *holder[site['argumentsStart']:site['argumentsEnd']]]
                  + ([tuple(site['slot'])] if helper is None else []) + [call]
                  + list(holder[site['call'] + 1:site['call'] + 1 + site['result']]))
        calls.append(call)
        inner_cleanup = fact.get('pendingCleanup')
        region = (dict(pendingCleanup=inner_cleanup, handler='cleanup-jump') if inner_cleanup is not None
                  else dict(usageAddress=fact['clauses'][-1], handler='jump'))
        if 'cleanupOwner' in fact:
            region['cleanupOwner'] = fact['cleanupOwner']
        region['tableSlot' if constant_slot else 'tableSlotLocal'] = site['slot'][1]
        if site['wrapper']:
            region['invokeWrapper'] = site['wrapper']
        if 'enclosingCleanup' in fact:
            region['enclosingCleanup'] = fact['enclosingCleanup']
        marker = [EXCEPTION_REGION, region]                 # numbered once the order of all regions is known
        clause = ([[CLEANUP_CAPTURE, region]] if inner_cleanup is not None
                  else [[CAUGHT_EXCEPTION, region], tuple([0x21, caught])])
        # The flag was captured after the invoke. Its intervening local stores execute on both outcomes,
        # including when the original call consumed the previous value of one of those locals.
        called.extend(defaults)
        clause.extend(tuple(list(row)) for row in defaults)
        lead = list(holder[site['start'] + 3:site['operands']])
        if consumer[0] == 0x0D and thrown:
            placed = lead + [marker, (0x04, called, clause + [tuple([0x0C, consumer[1] + 1])])]
        elif consumer[0] == 0x0D:
            placed = lead + [marker, (0x04, called + [tuple([0x0C, consumer[1] + 1])], clause)]
        else:
            handler, usual = (consumer[1], list(consumer[2])) if thrown else (consumer[2], list(consumer[1]))
            _deepen(usual)
            inner = (0x02, [marker, (0x04, called, clause + [tuple([0x0C, 1])])] + usual + [tuple([0x0C, 1])], [])
            placed = lead + [(0x02, [inner] + list(handler), [])]
        if target is holder:
            holder[site['start']:at + 4] = placed
        else:
            target[:4] = placed
            del holder[site['start']:after]
    normal = _fold(nodes, dead, decisions)
    for _ in range(4):
        normal, _, _ = _prune(normal)
    # Number the regions in the order of the code.
    numbered = []

    def number(rows):
        for index, row in enumerate(rows):
            if row[0] in _CONTROL:
                number(row[1])
                number(row[2])
            elif isinstance(row, list):
                if row[0] == EXCEPTION_REGION:
                    numbered.append(row[1])
                rows[index] = (row[0], len(regions) + next(n for n, region in enumerate(numbered) if region is row[1]))

    number(normal)
    _refuse(len(numbered) != len(handled))
    _drop_pops(normal, stack, binding, frame_local, {})
    if not _read_top(normal, stack, caught, binding, frame_local):
        _strip_caught(normal)
        caught = None
    _refuse(not {id(call) for call in calls} <= {id(row) for row in flatten(normal)})
    if shared:
        from .wasm_enclosing_cleanup import inline_shared_cleanups
        new_locals = inline_shared_cleanups(normal, numbered, len(regions), frame_local, binding, local_webs,
                                            first_local + len(local_types) + int(caught is not None))
    else:
        new_locals = ()
    flat = flatten(normal)
    live = {id(r) for r in flat}
    # What the pad wrote is gone with it: nothing that is left may read it.
    _use, _def_web, webs = local_webs(tree(code))
    outer = any('enclosingCleanup' in r for r in numbered)
    positions = {id(row): i for i, row in enumerate(code)}
    erased = {}
    for web in webs.values():
        gone = {definition for write, definition in web['writes'].items() if write not in live}
        if gone:
            for read, definitions in web['reads'].items():
                if read in live and definitions & gone:
                    from .wasm_enclosing_cleanup import dispatch_read
                    if outer and dispatch_read(code, positions[read],
                            [positions[w] for w, value in web['writes'].items() if value in definitions & gone], binding):
                        continue
                    proof = _unused_call_operand(code, positions[read], binding)
                    _refuse(not proof)
                    at = positions[read]
                    erased[read] = dict(normalizedInstruction=at, localIndex=code[at][1], **proof)
    if erased:
        # Dead register values need no reaching definition in managed code. Only the reads
        # are replaced; the callee, argument order and every effect of evaluating it remain.
        flat = [(0x41, 0) if id(row) in erased else row for row in flat]
        numbered[0]['unusedCallOperands'] = sorted(erased.values(), key=lambda item: item['normalizedInstruction'])
    # The active exceptions belong to the scheme: nothing that is left reads them or passes their address.
    protected = {stack, stack+4}
    if _uses(normal, protected, binding, frame_local, {}, check_overlaps=True):
        _refuse(not _disjoint_frame(flat + [(0x0B,)], frame_local, protected, binding, local_webs))
    regions.extend(numbered)
    return flat + [(0x0B,)], local_types + ((0x7F,) if caught is not None else ()) + new_locals
