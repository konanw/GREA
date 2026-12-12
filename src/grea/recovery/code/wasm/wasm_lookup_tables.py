"""Recognise a `switch` the compiler turned into a constant table.

LLVM replaces a dense switch whose arms only pick a value by a bounds test and one indexed load:

    if (x <=u K) { v = load32(TABLE + (x << 2)); ... } else { ... }

The load is rewritten to a marked table read that takes the index from the operand stack. The table
has K + 1 words (K for `<u`), all inside the module's initial static data.

A table of pointers that every path dereferences once is the same switch over the pointed-to values
(string literals in practice):

    if (x <=u K) { v = load32(TABLE + (x << 2)); } else { v = D; }      w = load32(v)

Here the dereference moves into both arms, so the marked read yields the pointed-to value and the
other arm is an ordinary load from the constant address D. This is done only when the two
assignments to v reach that one read and nothing else.
"""

LOOKUP_TABLE = 0x106
MAX_ENTRIES = 256


def terminal_reader(body, signature, address, count):
    """Prove a one-argument MethodDef reads this exact table and returns its i32 word."""
    if signature!=dict(params=[0x7f,0x7f],results=[0x7f]) or len(body)>64:
        return None
    from .wasm_record_structures import instructions
    try:
        rows, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError,IndexError):
        return None
    if locals_ or len(rows) not in (14,15):
        return None
    load = [(0x20,0),(0x41,2),(0x74,),(0x41,address),(0x6a,),(0x28,2,0)]
    if (rows[0]!=(0x20,0) or rows[1:3] not in (
            [(0x41,count-1),(0x4d,)],[(0x41,count),(0x49,)])
            or rows[3:12] != [(0x04,)]+load+[(0x0f,),(0x0b,)] or rows[12][0]!=0x41
            or rows[13:] not in ([(0x0b,)],[(0x0f,),(0x0b,)])):
        return None
    return dict(address=address,entries=count,elementBytes=4,default=rows[12][1])


def _indexed_load(rows, local):
    """rows starts with `load32(TABLE + (local << 2))`: return TABLE."""
    head = [tuple(r) for r in rows[:6]]
    if (len(head) == 6 and head[0] == (0x20, local) and head[1] == (0x41, 2) and head[2] == (0x74,)
            and head[3][0] == 0x41 and head[4] == (0x6A,) and head[5] == (0x28, 2, 0)):
        return head[3][1]
    return None


def _exit_bound(block, local):
    """Unsigned exclusive bound on the index at every exit to the next instruction."""
    unknown = MAX_ENTRIES + 1
    exits = [0]  # zero denotes an unreachable label, unknown has no proved upper bound

    def walk(rows, bound):
        for pos, row in enumerate(rows):
            if not bound:
                break
            op = row[0]
            taken = fall = bound
            if (op in (0x04, 0x0d) and pos >= 3 and rows[pos-3] == (0x20, local)
                    and rows[pos-2][0] == 0x41 and 0 <= rows[pos-2][1] <= MAX_ENTRIES):
                n = rows[pos-2][1]
                cmp = rows[pos-1][0]
                if cmp in (0x49, 0x4d):  # lt_u, le_u
                    taken = min(bound, n + (cmp == 0x4d))
                elif cmp in (0x4f, 0x4b):  # ge_u, gt_u
                    fall = min(bound, n + (cmp == 0x4b))
            if op in (0x02, 0x04):
                exits.append(0)
                after = walk(row[1], taken)
                if op == 0x04:
                    after = max(after, walk(row[2], fall))
                bound = max(after, exits.pop())
            elif op in (0x0c, 0x0d, 0x0e):
                depths = (*row[1], row[2]) if op == 0x0e else (row[1],)
                for depth in depths:
                    if depth < len(exits):
                        exits[-1-depth] = max(exits[-1-depth], taken)
                bound = fall if op == 0x0d else 0
            elif op in (0x00, 0x0f):
                bound = 0
            elif op in (0x21, 0x22) and row[1] == local:
                bound = unknown
            elif op == 0x03 or op >= 0x100:
                # A loop backedge or a synthetic exception transfer needs its own CFG.
                raise ValueError
        return bound

    try:
        after = walk(block[1], unknown)
    except ValueError:
        return None
    bound = max(after, exits[0])
    return bound if 0 < bound <= MAX_ENTRIES else None


def _escapes_if_arm(rows):
    """Prove that no path reaches the instruction after the enclosing if."""
    def successors(region):
        targets = set()
        for row in region:
            op = row[0]
            if op in (0x02, 0x04):
                arms = (row[1], row[2]) if op == 0x04 else (row[1],)
                edges = [successors(arm) for arm in arms]
                nested = set().union(*(branches for _, branches in edges))
                targets.update(depth - 1 for depth in nested if depth > 0)
                if 0 not in nested and not any(fallthrough for fallthrough, _ in edges):
                    return False, targets
            elif op in (0x0c, 0x0d):
                targets.add(row[1])
                if op == 0x0c:
                    return False, targets
            elif op == 0x0e:
                targets.update((*row[1], row[2]))
                return False, targets
            elif op in (0x00, 0x0f):
                return False, targets
            elif op == 0x03 or op >= 0x100:
                # Their nonlocal transfers need a separate control-flow proof.
                raise ValueError
        return True, targets

    try:
        fallthrough, targets = successors(rows)
    except ValueError:
        return False
    return not fallthrough and 0 not in targets


def rewrite(nodes, tables, local_webs, literal_slots=frozenset(), *, type_info_slots=frozenset(), call_signature=None):
    """Rewrite every recognised table read in the tree; `tables` receives one record per marker."""

    if literal_slots and type_info_slots:
        _sink_static_default_dereference(nodes, tables, local_webs, literal_slots, type_info_slots)

    def table_read(test, loads, upper_exit):
        if len(test) != 3 or test[0][0] != 0x20 or test[1][0] != 0x41:
            return None
        # Unsigned >= / > on an escaping arm and < / <= on an entering arm.
        strict, inclusive = (0x4F, 0x4B) if upper_exit else (0x49, 0x4D)
        if test[2][0] not in (strict, inclusive):
            return None
        count = test[1][1] + int(test[2][0] == inclusive)
        address = _indexed_load(loads, test[0][1])
        if address is None or address <= 0 or not 0 < count <= MAX_ENTRIES:
            return None
        marker = (LOOKUP_TABLE, len(tables))
        tables.append(dict(address=address, count=count, dereferenced=False))
        return marker

    def walk(rows):
        out = []
        skip_until = 0
        for position, row in enumerate(rows):
            if position < skip_until:
                continue
            if row[0] == 0x20 and position and rows[position-1][0] == 0x02:
                address = _indexed_load(rows[position:position+6], row[1])
                if address is not None and address > 0:
                    count = _exit_bound(rows[position-1], row[1])
                    if count:
                        out.extend((row, (LOOKUP_TABLE, len(tables))))
                        tables.append(dict(address=address, count=count, dereferenced=False, boundSource='block-exits'))
                        skip_until = position + 6
                        continue
            if row[0] == 0x20 and position >= 4:
                guard = rows[position - 1]
                # After a taken br_if or an unconditional return in the true arm,
                # only the in-range index reaches this adjacent indexed load.
                if guard[0] == 0x0D or (guard[0] == 0x04 and not guard[2] and guard[1]
                                        and guard[1][-1][0] == 0x0F
                                        and all(r[0] not in (0x02,0x03,0x04,0x0C,0x0D,0x0E) for r in guard[1])):
                    marker = table_read(rows[position-4:position-1], rows[position:position+6], True)
                    if marker is not None:
                        out.extend((row, marker))
                        skip_until = position + 6
                        continue
            if row[0] in (0x02, 0x03):
                out.append((row[0], walk(row[1]), walk(row[2])))
                continue
            if row[0] != 0x04:
                out.append(row)
                continue
            yes, no = row[1], row[2]
            marker = table_read(rows[max(0, position-3):position], yes, False)
            if marker is None:
                out.append((0x04, walk(yes), walk(no)))
                continue
            out.append((0x04, [yes[0], marker] + walk(yes[6:]), walk(no)))
        return out

    nodes = walk(nodes)
    if tables:
        _sink_dereferences(nodes, tables, local_webs)
    nodes = _rewrite_bounded_loads(nodes, tables)
    if tables and literal_slots:
        nodes = _sink_literal_table_loads(nodes, tables, literal_slots, local_webs, call_signature)
    return nodes


def _rewrite_bounded_loads(nodes, tables):
    """Retain an unsigned index bound past unrelated operands and a local shift."""
    structured = (0x02, 0x03, 0x04)
    word_load = (0x28, 2, 0)
    scale = [(0x41, 2), (0x74,)]

    def bound(test):
        if len(test) != 3 or test[0][0] != 0x20 or test[1][0] != 0x41:
            return None
        cmp = test[2][0]
        if cmp not in (0x49, 0x4d, 0x4f, 0x4b):
            return None
        count = test[1][1] + (cmp in (0x4d, 0x4b))
        if 0 < count <= MAX_ENTRIES:
            return test[0][1], count, cmp in (0x49, 0x4d)

    def refine(facts, proof, arm):
        if proof and arm == proof[2]:
            local, count, _ = proof
            old = facts.get(local, (MAX_ENTRIES, False))
            facts[local] = (min(count, old[0]) if not old[1] else count, False)

    def walk(rows, facts, writes):
        out = []
        skip = 0
        for pos, row in enumerate(rows):
            if pos < skip:
                continue
            op = row[0]
            if op in structured:
                yes, no = row[1:]
                proof = bound(rows[max(0, pos-3):pos]) if op == 0x04 else None
                yes_facts, no_facts = ({} if op == 0x03 else dict(facts)), dict(facts)
                refine(yes_facts, proof, True)
                refine(no_facts, proof, False)
                changed = set()
                out.append((op, walk(yes, yes_facts, changed), walk(no, no_facts, changed)))
                if None in changed:
                    facts.clear()
                for local in changed:
                    facts.pop(local, None)
                writes.update(changed)
                if proof and None not in changed and proof[0] not in changed:
                    if _escapes_if_arm(yes):
                        refine(facts, proof, False)
                    if _escapes_if_arm(no):
                        refine(facts, proof, True)
            elif op == 0x0d:
                refine(facts, bound(rows[max(0, pos-3):pos]), False)
                out.append(row)
            elif op in (0x21, 0x22):
                preceding = rows[max(0, pos-3):pos]
                source = (facts.get(preceding[0][1]) if len(preceding) == 3
                          and preceding[0][0] == 0x20 and preceding[1:] == scale else None)
                facts.pop(row[1], None)
                writes.add(row[1])
                if source and not source[1]:
                    facts[row[1]] = (source[0], True)
                out.append(row)
            elif op == 0x20 and row[1] in facts:
                count, scaled = facts[row[1]]
                start = pos + 1
                if not scaled and rows[start:start+2] != scale:
                    out.append(row)
                    continue
                start += 0 if scaled else 2
                tail = rows[start:start+3]
                if (len(tail) == 3 and tail[0][0] == 0x41 and tail[1] == (0x6a,)
                        and tail[2] in (word_load, (0x2a, 2, 0))):
                    address = tail[0][1]
                    if 0 < address <= 2**32-4*count and address % 4 == 0:
                        skip = start + 3
                        dereferenced = tail[2] == word_load and rows[skip:skip+1] == [word_load]
                        skip += dereferenced
                        tables.append(dict(address=address, count=count, dereferenced=dereferenced,
                                           scaledIndex=scaled, floatElements=tail[2][0] == 0x2a))
                        out.extend((row, (LOOKUP_TABLE, len(tables)-1)))
                        continue
                # A Boolean selects the base before adding the same scaled index.
                tail = rows[start:start+6]
                if (len(tail) == 6 and tail[0][0] == tail[1][0] == 0x41 and tail[2][0] == 0x20
                        and tail[3:] == [(0x1b,), (0x6a,), word_load]):
                    address, alternate = tail[0][1], tail[1][1]
                    if all(0 < at <= 2**32-4*count and at % 4 == 0 for at in (address, alternate)):
                        skip = start+6
                        dereferenced = rows[skip:skip+1] == [word_load]
                        skip += dereferenced
                        tables.append(dict(address=address, alternateAddress=alternate, count=count,
                                           dereferenced=dereferenced, scaledIndex=scaled))
                        out.extend((row, tail[2], (LOOKUP_TABLE, len(tables)-1)))
                        continue
                out.append(row)
            else:
                if op >= 0x100 and op != LOOKUP_TABLE:
                    writes.add(None)
                    facts.clear()
                out.append(row)
        return out

    return walk(nodes, {}, set())


def _sink_literal_table_loads(nodes, tables, slots, local_webs, call_signature):
    """A web of literal-slot addresses has only immutable string dereferences."""
    read = (0x28, 2, 0)
    tables_at, constants, dereferences = {}, {}, {}

    def scan(rows):
        for i, row in enumerate(rows):
            if row[0] in (0x02, 0x03, 0x04):
                scan(row[1])
                scan(row[2])
            elif row[0] == 0x21 and i:
                producer = rows[i-1]
                if producer[0] == LOOKUP_TABLE:
                    table = tables[producer[1]]
                    if not (table['dereferenced'] or table.get('floatElements')):
                        tables_at[id(row)] = table
                elif producer[0] in (0x41, 0x1b):
                    leaves = _literal_leaves(rows, i, slots, call_signature)
                    if leaves:
                        constants[id(row)] = [(id(rows), pos) for pos in leaves]
            elif row[0] == 0x20 and rows[i+1:i+2] == [read]:
                dereferences[id(row)] = id(rows), i+1

    scan(nodes)
    if not tables_at or not dereferences:
        return nodes
    try:
        _, _, webs = local_webs(nodes)
    except ValueError:
        return nodes

    insert, remove = set(), set()
    for web in webs.values():
        defs, uses = web['writes'].keys(), web['reads'].keys()
        if (not defs & tables_at.keys() or not uses or 'entry' in web['defs']
                or not defs <= (tables_at.keys() | constants.keys()) or not uses <= dereferences.keys()):
            continue
        for definition in defs:
            if definition in tables_at:
                tables_at[definition]['dereferenced'] = True
            else:
                insert.update(constants[definition])
        remove.update(dereferences[use] for use in uses)

    def apply(rows):
        out = []
        for i, row in enumerate(rows):
            site = id(rows), i
            if row[0] in (0x02, 0x03, 0x04):
                out.append((row[0], apply(row[1]), apply(row[2])))
            elif site not in remove:
                out.append(row)
                if site in insert:
                    out.append(read)
        return out

    return apply(nodes) if remove else nodes


def _sink_static_default_dereference(nodes, tables, local_webs, literal_slots, type_info_slots):
    """Project a lookup arm and a class static-fields arm at their immediate join."""
    read = (0x28, 2, 0)
    try:
        _, def_web, webs = local_webs(nodes)
    except ValueError:
        return

    def project(block, use):
        body = block[1]
        if len(body) != 11 or body[3][0] != 0x04 or body[3][2] or body[-1][0] != 0x21:
            return False
        index, limit, cmp = body[:3]
        if index[0] != 0x20 or limit[0] != 0x41 or cmp[0] not in (0x4f, 0x4b):
            return False
        count = limit[1] + (cmp[0] == 0x4b)
        address = _indexed_load(body[4:10], index[1])
        if address is None or not 0 < count <= MAX_ENTRIES or not 0 < address <= 2**32-4*count or address % 4:
            return False

        default = body[3][1]
        assignment = body[-1]
        if (len(default) != 5 or default[0][0] != 0x41 or default[0][1] not in type_info_slots
                or default[1:3] != [read, (0x28, 2, 92)] or default[3:] != [assignment, (0x0c, 1)]
                or use != (0x20, assignment[1])):
            return False
        web = webs.get(def_web.get(id(assignment)))
        if (not web or 'entry' in web['defs'] or set(web['writes']) != {id(default[3]), id(assignment)}
                or set(web['reads']) != {id(use)}):
            return False

        # Only the assignment and branch remain after the static pointer.
        # The real field load still needs the usual IL2CPP type/offset proof.
        default.insert(3, read)
        body[4:10] = [body[4], (LOOKUP_TABLE, len(tables))]
        tables.append(dict(address=address, count=count, dereferenced=True, entryLiterals=literal_slots))
        return True

    def walk(rows):
        pos = 0
        while pos < len(rows):
            row = rows[pos]
            if row[0] in (0x02, 0x03, 0x04):
                walk(row[1])
                walk(row[2])
            if row[0] == 0x02 and rows[pos+2:pos+3] == [read] and project(row, rows[pos+1]):
                del rows[pos+2]
            pos += 1

    walk(nodes)


def _literal_leaves(rows, end, slots, call_signature):
    """Find literal arms without changing the instructions that compute the predicate."""
    leaves = []
    limit = max(0, end - 64)

    def operand(end, address):
        if end <= limit:
            return None
        pos = end - 1
        op = rows[pos][0]
        if address:
            if op == 0x41 and rows[pos][1] in slots:
                leaves.append(pos)
                return pos
            if op != 0x1B:
                return None
            parts = (False, True, True)  # condition, false and true arms, in reverse order
        elif op in (0x20, 0x41, 0x42, 0x43, 0x44):
            return pos
        elif op in (0x28, 0x2C, 0x2D, 0x2E, 0x2F, 0x45, 0x50):
            # Integer field loads in the condition stay in their original order.
            # Only the already initialized string references at the arms move.
            parts = (False,)
        elif 0x46 <= op <= 0x66 or op == 0x72:
            parts = (False, False)
        elif op in (0x10, 0x11) and call_signature:
            signature = call_signature(rows[pos])
            if not signature or len(signature['results']) != 1:
                return None
            # call_indirect also consumes its table index. Only the operands
            # contributing to this predicate may be traversed.
            parts = (False,) * (len(signature['params']) + (op == 0x11))
        else:
            return None
        for part in parts:
            pos = operand(pos, part)
            if pos is None:
                return None
        return pos

    return leaves if operand(end, True) is not None else []


def literal_selects(nodes, slots, local_webs=None, call_signature=None):
    """Materialize immutable string literals at a select or at every reaching assignment."""
    if not slots:
        return nodes
    loads, writes = {}, {}
    read = (0x28, 2, 0)

    def scan(rows):
        for i, row in enumerate(rows):
            if row[0] in (0x02, 0x03, 0x04):
                scan(row[1])
                scan(row[2])
            elif row[0] == 0x21 and i and rows[i-1][0] in (0x41, 0x1B):
                leaves = _literal_leaves(rows, i, slots, call_signature)
                if leaves:
                    writes[id(row)] = [(id(rows), k) for k in leaves]
            elif row[0] == 0x20 and i+1 < len(rows) and tuple(rows[i+1]) == read:
                loads[id(row)] = (id(rows), i+1)

    insert, remove = set(), set()
    if local_webs:
        scan(nodes)
    if writes and loads:
        try:
            _, _, webs = local_webs(nodes)
        except ValueError:
            webs = {}
        for web in webs.values():
            defs, uses = web['writes'], web['reads']
            if (not defs or not uses or 'entry' in web['defs'] or not defs.keys() <= writes.keys()
                    or not uses.keys() <= loads.keys()):
                continue
            if len(defs) == 1 and len(writes[next(iter(defs))]) == 1:
                continue
            insert.update(site for d in defs for site in writes[d])
            remove.update(loads[u] for u in uses)

    def rewrite(rows):
        out = []
        for pos, row in enumerate(rows):
            if row[0] in (0x02, 0x03, 0x04):
                out.append((row[0], rewrite(row[1]), rewrite(row[2])))
            elif (id(rows), pos) in insert:
                out.extend([row, read])
            elif (id(rows), pos) not in remove:
                leaves = _literal_leaves(out, len(out), slots, call_signature) if tuple(row) == read and out and out[-1][0] == 0x1B else []
                if leaves:
                    for pos in leaves:
                        out.insert(pos+1, read)
                else:
                    out.append(row)
        return out

    return rewrite(nodes)


def _sink_dereferences(nodes, tables, local_webs):
    try:
        _, def_web, webs = local_webs(nodes)
    except ValueError:
        return

    def walk(rows):
        position = 0
        while position < len(rows):
            row = rows[position]
            if row[0] in (0x02, 0x03, 0x04):
                walk(row[1])
                walk(row[2])
            if row[0] == 0x04 and position + 2 < len(rows):
                yes, no = row[1], row[2]
                read, load = rows[position + 1], rows[position + 2]
                if (len(yes) == 3 and yes[1][0] == LOOKUP_TABLE and yes[2][0] == 0x21 and len(no) == 2 and no[0][0] == 0x41
                        and tuple(no[1]) == tuple(yes[2]) and tuple(read) == (0x20, yes[2][1]) and tuple(load) == (0x28, 2, 0)):
                    web = def_web.get(id(yes[2]))
                    record = webs.get(web) if web is not None else None
                    if (record is not None and def_web.get(id(no[1])) == web and set(record['reads']) == {id(read)}
                            and set(record['writes']) == {id(yes[2]), id(no[1])}):
                        tables[yes[1][1]]['dereferenced'] = True
                        no.insert(1, (0x28, 2, 0))
                        del rows[position + 2]
            position += 1

    walk(nodes)
