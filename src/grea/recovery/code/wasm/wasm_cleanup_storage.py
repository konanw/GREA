"""Check the bytes whose native cleanup-object writes are replaced by managed locals."""

from .wasm_exception_regions import CAUGHT_EXCEPTION
from .wasm_finally_regions import _CONTROL, _Machine, _refuse
from .wasm_record_structures import tree


def _address(value):
    """A loaded managed value is separate from the address it was loaded from."""
    return isinstance(value, tuple) and bool(value) and (
        value[0] == 'fp' or value[0] != 'ld' and any(_address(part) for part in value))


def _memory(machine, row):
    from .wasm_enumerator_loops import _READS, _STORES

    op = row[0]
    width = _READS.get(op) or _STORES.get(op)
    if not width:
        return (), ()
    need = 1 if op in _READS else 2
    _refuse(len(machine.stack) < need)
    at = machine.at(machine.stack[-need], row[2])
    _refuse(at[0] != 'fp' and _address(at))
    if at[0] == 'fp':
        cells = range(at[1], at[1] + width)
        return (cells, ()) if need == 1 else ((), cells)
    return (), ()


def _callee(effect, binding, root):
    role, arguments, row = effect[1:]
    indirect = effect[0] == 'indirect' or role == 'invoke'
    if indirect:
        _refuse(row[0] == 0x11 and row[2] != 0)
        if role == 'invoke':
            target, *arguments = arguments
        else:
            target = role
        _refuse(target[0] != 'c')
        proof = (binding.get('unused_slot_parameter') if row[0] == 0x11 else None)
        signature = binding['type'](row[1]) if row[0] == 0x11 else binding['invokes'].get(row[1])
        body = binding['slot_body'](target[1])
        unused = lambda i: proof and proof(target[1], row[1], i)
        key = ('slot', target[1])
    else:
        _refuse(not isinstance(role, int))
        proof = binding.get('unused_frame_parameter')
        signature = binding['signature'](role)
        body = binding['function'](role)
        unused = lambda i: proof and proof(role, i)
        key = ('function', role)
    _refuse(not signature or len(signature['params']) != len(arguments))
    # Only proven incoming aliases are carried into the reached method.
    pointers = {i: value for i, value in enumerate(arguments) if _address(value) and not unused(i)}
    if not pointers:
        return None
    _refuse(not body or body['typeSignature'] != signature)
    target_binding = root.get('segment_binding', lambda _: None)(body['foreign']) if body.get('foreign') else binding
    _refuse(not target_binding or any(value[0] != 'fp' for value in pointers.values()))
    return key, target_binding, body, pointers


def _call_storage(effect, binding, root, budget, chain=()):
    """Bound reads, possible writes and definite writes of a nonescaping frame argument.

    Interpret both sides of conditionals and visit loop entries by pointer and byte
    state. Unknown destinations and returned addresses are refused. Bytes written
    when an internal call fails cannot establish initialization on its exceptional exit.
    """
    role, arguments, _ = effect[1:]
    clear = binding.get('frame_zero')
    if (effect[0] == 'call' and isinstance(role, int) and clear and len(arguments) == 2
            and arguments[0][0] == 'fp' and arguments[1][0] == 'c'):
        start, size = arguments[0][1], arguments[1][1]
        if 0 <= start and 0 < size <= 256 and clear(role, start, size):
            written = set(range(start, start + size))
            return set(), written, written
    found = _callee(effect, binding, root)
    if found is None:
        return set(), set(), set()
    key, owner, body, pointers = found
    uid = (id(owner), key)
    _refuse(uid in chain or len(chain) >= 10)
    code = body['code']
    _refuse(not code or code[-1] != (0x0B,))
    nodes = tree(code)
    machine = _Machine(owner, -1)
    machine.env.update(pointers)
    work = [([(nodes, 0, None, 0)], machine, set())]
    reads, writes, returns = set(), set(), []
    loop_states = set()

    def loop_entry(rows, machine, certain):
        _refuse(machine.stack)
        # A loop may change integer values every iteration. Their values are
        # unknown at this boundary, while exact frame addresses stay identifiable.
        machine.env = {i: value for i, value in machine.env.items() if _address(value)}
        _refuse(any(value[0] != 'fp' for value in machine.env.values()))
        state = id(rows), tuple(sorted(machine.env.items())), frozenset(certain)
        fresh = state not in loop_states
        loop_states.add(state)
        return fresh

    while work:
        frames, machine, certain = work.pop()
        while frames:
            budget[0] -= 1
            _refuse(budget[0] < 0 or len(work) > 40)
            rows, at, kind, height = frames[-1]
            if at >= len(rows):
                frames.pop()
                continue
            row = rows[at]
            op = row[0]
            frames[-1] = rows, at + 1, kind, height
            if op in (0x02, 0x03):
                if op == 0x03 and not loop_entry(row[1], machine, certain):
                    break
                frames.append((row[1], 0, op, len(machine.stack)))
            elif op == 0x04:
                value, = machine.pop()
                if value[0] != 'c':
                    work.append((frames + [(row[2], 0, op, len(machine.stack))], machine.clone(), set(certain)))
                branch = row[2] if value == ('c', 0) else row[1]
                frames.append((branch, 0, op, len(machine.stack)))
            elif op in (0x0C, 0x0D):
                if op == 0x0D:
                    value, = machine.pop()
                    if value == ('c', 0):
                        continue
                    if value[0] != 'c':
                        work.append((list(frames), machine.clone(), set(certain)))
                depth = len(frames) - 1 - row[1]
                _refuse(depth <= 0 or len(machine.stack) != frames[depth][3])
                if frames[depth][2] == 0x03:
                    body_rows = frames[depth][0]
                    if not loop_entry(body_rows, machine, certain):
                        break
                    frames[depth:] = [(body_rows, 0, 0x03, 0)]
                else:
                    del frames[depth:]
            elif op == 0x00:
                break
            elif op == 0x0F:
                frames.clear()
            else:
                read, write = _memory(machine, row)
                reads.update(set(read) - certain)
                writes.update(write)
                certain.update(write)
                machine.step(row)
                for event in machine.effects:
                    if event[0] == 'store':
                        _refuse(_address(event[3]))
                    elif event[0] == 'global':
                        _refuse(_address(event[2]))
                    if event[0] in ('call', 'indirect') and any(_address(value) for value in event[2]):
                        required, changed, defined = _call_storage(event, owner, root, budget, (*chain, uid))
                        reads.update(required - certain)
                        writes.update(changed)
                        if event[1] != 'invoke':
                            certain.update(defined)
                machine.effects.clear()
        else:
            _refuse(len(machine.stack) != len(body['typeSignature']['results']) or any(map(_address, machine.stack)))
            returns.append(certain)
    return reads, writes, set.intersection(*returns) if returns else set()


def prove_lifetimes(nodes, markers, resets, binding, frame, local_webs, first_tag):
    """Use the structured CFG to check real reads and the removed constructors' live ranges."""
    watched = {byte for offsets in resets.values() for byte in offsets}
    tags = {byte: first_tag + i for i, byte in enumerate(sorted(watched))}
    erased, observations = {}, []
    budget = [24000]

    def definitions(cells, output, constructor=None):
        for byte in sorted(watched.intersection(cells)):
            row = tuple([0x21, tags[byte]])
            output.append(row)
            if constructor is not None:
                erased[constructor, byte] = row

    def observe(cells, output, constructor=None):
        for byte in sorted(watched.intersection(cells)):
            row = tuple([0x20, tags[byte]])
            output.append(row)
            observations.append((row, constructor, byte))

    def annotate(rows):
        machine = _Machine(binding, frame)
        output = []
        for row in rows:
            op = row[0]
            for constructor, cells in markers.get(id(row), ()):
                observe(cells, output, constructor)
            if id(row) in resets:
                definitions(resets[id(row)], output, constructor=id(row))
            if op in _CONTROL or op in (0x00, 0x0C, 0x0D, 0x0E, 0x0F) or op >= 0x100:
                _refuse(any(_address(value) for index, value in machine.env.items() if index != frame)
                        or any(_address(value) for value in machine.stack))
                if op == CAUGHT_EXCEPTION:
                    machine.step(row)
                    output.append(row)
                    continue
                machine = _Machine(binding, frame)
                output.append((op, annotate(row[1]), annotate(row[2])) if op in _CONTROL else row)
                continue
            read, write = _memory(machine, row)
            observe(read, output)
            machine.step(row)
            for effect in machine.effects:
                if effect[0] == 'store':
                    _refuse(_address(effect[3]))
                elif effect[0] == 'global':
                    _refuse(_address(effect[2]) and effect[1] != 0)
                elif effect[0] in ('call', 'indirect') and any(_address(value) for value in effect[2]):
                    read, may, definite = _call_storage(effect, binding, binding, budget)
                    observe(read, output)
                    if effect[1] == 'invoke':
                        definite = set()
                    changed = []
                    definitions(may - definite, changed)
                    if changed:
                        output.append((0x04, changed, []))
                    definitions(definite, output)
            machine.effects.clear()
            output.append(row)
            definitions(write, output)
        return output

    # Ordinary reads cannot see a deleted definition. A cleanup call requires
    # each object byte to come from one of its verified constructors.
    annotated = annotate(nodes)
    uses, writes, webs = local_webs(annotated)
    removed = {key: webs[writes[id(row)]]['writes'][id(row)] for key, row in erased.items()}
    written = set(removed.values())
    for read, constructor, byte in observations:
        site = id(read)
        if site not in uses:
            _refuse(constructor is not None)
            continue
        reaching = webs[uses[site]]['reads'][site]
        if constructor is None:
            _refuse(bool(reaching & written))
        else:
            constructors = constructor if isinstance(constructor, frozenset) else (constructor,)
            _refuse(not reaching or not reaching <= {removed[c, byte] for c in constructors})
    return True
