"""Recover frame addresses from the reaching definitions of reused WASM locals."""

from .wasm_record_structures import tree


def rematerialize(code, frame, local_webs, *, allocation=None, private_local=None, copy_result=None):
    """Replace only reads whose reaching definitions all denote the same frame address.

    With an explicit allocation, keep its pointer in a fresh local and leave
    all unrelated definitions of the original local intact. Native calls stay
    in place. Only a bound result identity can replace the result's uses.
    """
    if any(row[0] >= 0x100 for row in code):
        return code, []
    rows = [tuple(list(row)) for row in code]
    use_web, def_web, webs = local_webs(tree(rows, wide_switch=True))
    reads = {i: webs[use_web[id(row)]]['reads'][id(row)] for i, row in enumerate(rows) if id(row) in use_web}
    writes = {i: webs[def_web[id(row)]]['writes'][id(row)] for i, row in enumerate(rows) if id(row) in def_web}
    origin = writes[allocation] if allocation is not None else 'entry'
    base = frame['local'] if private_local is None else private_local
    get = (0x20, base)
    aliases = {(frame['local'], origin): 0}
    definitions = {}

    def address(at):
        if at not in reads:
            return None
        offsets = {aliases.get((rows[at][1], definition)) for definition in reads[at]}
        if len(offsets) == 1:
            return offsets.pop()

    def expression(offset):
        return [get, (0x41, offset), (0x6a,)] if offset else [get]

    def record(at, offset, first, helper=None):
        if offset is None or not 0 <= offset < frame['size']:
            return
        aliases[rows[at][1], writes[at]] = offset
        definitions[at] = (first, offset, helper)

    def operand(end, *, constant=False):
        if end >= 3 and rows[end-3][0] == 0x20 and rows[end-2][0] == 0x41 and rows[end-1][0] in (0x6a,0x6b):
            displacement = rows[end-2][1] * (1 if rows[end-1][0] == 0x6a else -1)
            return end-3, displacement
        if end and (rows[end-1][0] == 0x20 or constant and rows[end-1][0] == 0x41):
            return end-1, 0
        return None

    def returned_address(site):
        end = site
        row = rows[end]
        if row[0] == 0x10:
            key = ('direct', row[1], 0)
        elif row[0] == 0x11 and row[2] == 0 and end and rows[end-1][0] == 0x41 and rows[end-1][1] >= 0:
            end -= 1
            key = ('indirect', rows[end][1], row[1])
        else:
            return
        if not end or rows[end-1][0] != 0x41:
            return
        source = operand(end-1, constant=True)
        dest = operand(source[0]) if source else None
        if dest is None:
            return
        first, displacement = dest
        offset = address(first)
        proof = copy_result(key) if offset is not None else None
        if proof:
            return offset+displacement, proof

    for _ in range(16):
        before = len(definitions)
        for at in writes:
            if at == allocation or at in definitions or at == 0:
                continue
            first = at-1
            offset = address(first)
            if offset is None and at >= 3 and rows[at-2][0] == 0x41 and rows[at-1][0] in (0x6a, 0x6b):
                first = at-3
                offset = address(first)
                if offset is not None:
                    offset += rows[at-2][1] * (1 if rows[at-1][0] == 0x6a else -1)
            record(at, offset, first)
            if at not in definitions and copy_result:
                captured = returned_address(at-1)
                if captured:
                    offset, proof = captured
                    record(at, offset, at, proof)
        if before == len(definitions):
            break
    for at, origins in reads.items():
        if address(at) is None and any((rows[at][1], definition) in aliases for definition in origins):
            return code, []

    removed, replacements, evidence = set(), {}, []
    for at, (first, offset, helper) in definitions.items():
        removed.update(range(first, at+1))
        tail = expression(offset) if rows[at][0] == 0x22 else []
        replacements[first] = [(0x1a,), *tail] if helper else tail
        proof = dict(kind='frame-address-definition', instruction=at, local=rows[at][1], offset=offset)
        if helper:
            proof['source'] = helper
        evidence.append(proof)
    if private_local is not None:
        replacements[allocation] = [(rows[allocation][0], private_local)]
    returned = {}
    if copy_result:
        for i, row in enumerate(rows[:-1]):
            if row[0] not in (0x10,0x11) or rows[i+1] == (0x1a,) or i+1 in definitions:
                continue
            captured = returned_address(i)
            if captured and 0 <= captured[0] < frame['size']:
                offset, proof = captured
                returned[i] = [(0x1a,), *expression(offset)]
                evidence.append(dict(kind='native-frame-destination-result', instruction=i, offset=offset, source=proof))
    if not evidence and private_local is None:
        return code, []
    output = []
    for i, row in enumerate(rows):
        if i in replacements:
            output.extend(replacements[i])
        elif i not in removed:
            offset = address(i)
            output.extend(expression(offset) if offset is not None else [row])
            output.extend(returned.get(i, ()))
    return output, evidence


def split_word_snapshots(code, frame, first_fresh, local_webs):
    """Separate a private i64 snapshot used only to extract its two i32 lanes."""
    if any(row[0] >= 0x100 for row in code):
        return code, []
    code = [tuple(list(row)) for row in code]
    frame_get = (0x20, frame['local'])
    candidates = [i for i in range(len(code)-2)
                  if code[i] == frame_get and code[i+1][:2] in ((0x29,2),(0x29,3))
                  and code[i+2][0] == 0x21 and code[i+2][1] != frame['local']
                  and 0 <= code[i+1][2] <= frame['size']-8 and code[i+1][2] % 4 == 0]
    if not candidates:
        return code, []

    _, definitions, webs = local_webs(tree(code, wide_switch=True))
    positions = {id(row): i for i, row in enumerate(code)}
    edits, evidence = {}, []
    for i in candidates:
        spill = id(code[i+2])
        web = webs[definitions[spill]]
        origin = web['writes'][spill]
        uses = {}
        for read, reaching in web['reads'].items():
            if origin not in reaching:
                continue
            at = positions[read]
            if reaching == {origin} and code[at+1:at+2] == [(0xa7,)]:
                uses[at] = (2, 0)
            elif reaching == {origin} and code[at+1:at+4] == [(0x42,32), (0x88,), (0xa7,)]:
                uses[at] = (4, 1)
            else:
                break
        else:
            if not uses:
                continue
            local = first_fresh + 2*len(evidence)
            offset = code[i+1][2]
            edits[i] = (3, [frame_get,(0x28,2,offset),(0x21,local),
                            frame_get,(0x28,2,offset+4),(0x21,local+1)])
            edits.update((at,(length,[(0x20,local+lane)])) for at,(length,lane) in uses.items())
            evidence.append(dict(kind='private-frame-word-snapshot', instruction=i+1, offset=offset, uses=sorted(uses)))

    output, i = [], 0
    while i < len(code):
        length, rows = edits.get(i,(1, [code[i]]))
        output.extend(rows)
        i += length
    return output, evidence
