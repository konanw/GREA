"""Fold a registered instance method whose inlined generic call consumes receiver fields.

The wrapper's own WASM supplies the fields, constants, parameter order and RGCTX slot.
The caller must use those same operands, with private spills that do not escape.
"""

from collections import defaultdict

CHECK_PROJECTED_RECEIVER = 0x119
PROJECTED_CALL = 0x11A
LOADS = frozenset(range(0x28, 0x36))


def context_tail(local, offset):
    entry = [(0x20, local), (0x28, 2, 16), (0x28, 2, 96), (0x28, 2, offset)]
    return entry + entry + [(0x28, 2, 4)]


def projected_parameters(code, method_info, offset, indirect_type):
    """Return the complete argument recipe for a single tail call, or refuse it."""
    if code[-1:] != [(0x0b,)]:
        return None
    body = code[:-1]
    if body[-1:] == [(0x0f,)]:
        body = body[:-1]
    tail = context_tail(method_info, offset) + [(0x11, indirect_type, 0)]
    if body[-len(tail):] != tail:
        return None
    pushes = body[:-len(tail)]
    result = []
    i = 0
    while i < len(pushes):
        row = pushes[i]
        if row == (0x20, 0) and i + 1 < len(pushes) and pushes[i + 1][0] in LOADS:
            result.append(('field', pushes[i + 1]))
            i += 2
        elif row[0] == 0x20 and 0 < row[1] < method_info:
            result.append(('parameter', row[1]))
            i += 1
        elif row[0] == 0x41:
            result.append(('constant', row[1]))
            i += 1
        else:
            return None
    parameters = [v for kind, v in result if kind == 'parameter']
    if parameters != list(range(1, method_info)) or not any(kind == 'field' for kind, _ in result):
        return None
    return result


def _site(rows, start, initialized, bind):
    # Locals may be reused after the last read of the receiver, including for MethodInfo.
    receiver = rows[start]
    if receiver[0] != 0x20:
        return None
    i = start
    fields = {}
    writes = []
    while (i + 2 < len(rows) and rows[i] == receiver and rows[i + 1][0] in LOADS
           and rows[i + 2][0] == 0x21):
        load, store = rows[i + 1:i + 3]
        if load in fields or store[1] == receiver[1] or store[1] in fields.values():
            return None
        fields[load] = store[1]
        writes.append(store)
        i += 3
    if not fields or i + 2 >= len(rows):
        return None
    address, load, store = rows[i:i + 3]
    if (address[0] != 0x41 or address[1] not in initialized or load != (0x28, 2, 0)
            or store[0] != 0x21 or store[1] in fields.values()):
        return None
    info = store[1]
    writes.append(store)
    arg_pos = i + 3
    # No effects or branches may occur between the original snapshots and dispatch.
    for dispatch in range(arg_pos, min(arg_pos + 64, len(rows) - 8)):
        head = rows[dispatch:dispatch + 4]
        if head[:3] != [(0x20, info), (0x28, 2, 16), (0x28, 2, 96)] or head[3][:2] != (0x28, 2):
            continue
        offset = head[3][2]
        tail = context_tail(info, offset)
        if rows[dispatch:dispatch + len(tail)] != tail:
            continue
        call = dispatch + len(tail)
        if call >= len(rows) or rows[call][0] != 0x11 or rows[call][2] != 0:
            continue
        proof = bind(address[1], offset, rows[call][1])
        if not proof:
            continue
        args = rows[arg_pos:dispatch]
        pos = 0
        retained = []
        consumed = set()
        for kind, value in proof['pushes']:
            if pos >= len(args):
                return None
            row = args[pos]
            pos += 1
            if kind == 'field':
                if value not in fields or row != (0x20, fields[value]):
                    return None
                consumed.add(value)
            elif kind == 'constant':
                if row != (0x41, value):
                    return None
            else:
                if row[0] not in (0x20, 0x41) or row[0] == 0x20 and row[1] in {info, *fields.values()}:
                    return None
                retained.append(row)
                while pos < len(args) and args[pos][0] in LOADS:
                    retained.append(args[pos])
                    pos += 1
        if pos == len(args) and consumed == set(fields):
            return call + 1, writes, retained, (address, load), proof
    return None


def fold_projected_calls(nodes, initialized, bind, local_webs):
    calls = []
    reaching = None

    def private_spills(writes, removed):
        nonlocal reaching
        if reaching is None:
            uses, definitions, _ = local_webs(nodes)
            by_web = defaultdict(set)
            for site, web in uses.items():
                by_web[web].add(site)
            reaching = definitions, by_web
        definitions, uses = reaching
        return all(id(row) in definitions and uses[definitions[id(row)]] <= removed for row in writes)

    # Analyze against one unmodified control-flow graph, then replace disjoint regions.
    replacements = []
    def visit(rows):
        i = 0
        while i < len(rows):
            row = rows[i]
            if row[0] in (0x02, 0x03, 0x04):
                visit(row[1])
                visit(row[2])
            elif row[0] == 0x20 and i + 2 < len(rows) and rows[i + 1][0] in LOADS and rows[i + 2][0] == 0x21:
                match = _site(rows, i, initialized, bind)
                if match:
                    end, writes, arguments, metadata, proof = match
                    removed = {id(r) for r in rows[i:end]} - {id(r) for r in (row, *arguments, *metadata)}
                    if private_spills(writes, removed):
                        slot = len(calls)
                        calls.append(proof)
                        replacements.append((rows, i, end, [row, (CHECK_PROJECTED_RECEIVER, slot), *arguments,
                                                           *metadata, (PROJECTED_CALL, slot)]))
                        i = end
                        continue
            i += 1
    visit(nodes)
    for rows, start, end, updated in reversed(replacements):
        rows[start:end] = updated
    return calls
