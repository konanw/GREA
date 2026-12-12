"""Prove that paths leaving an inner typed catch run the same enclosing native cleanup."""

from .wasm_exception_regions import EXCEPTION_REGION
from .wasm_finally_regions import FINALLY_REGION, _CONTROL, _check_path, _refuse, _same_destructor
from .wasm_record_structures import tree

CLEANUP_CAPTURE = 0x11B
CLEANUP_RESET = 0x11C
CLEANUP_RETHROW = 0x11D
CLEANUP_RELEASE = 0x11E


def ended_catch(effects, invoke_index, binding):
    """The successful end of a typed handler, a finally pad, or an intermediate cleanup."""
    if invoke_index is None or invoke_index < 2 or invoke_index != len(effects) - 3:
        return None
    invoke = effects[invoke_index]
    if (invoke[:2] != ('call', 'invoke') or len(invoke[2]) != 1 or invoke[2][0][0] != 'c'
            or binding['slot_role'](invoke[2][0][1]) != 'end-catch'
            or effects[invoke_index-1] != ('clear',) or effects[invoke_index+1] != ('clear',)
            or effects[invoke_index-2][0] != 'store'):
        return None
    return 'handler' if invoke_index >= 3 and effects[invoke_index-3][0] == 'store' else 'destructor'


def project_dispatch(effects, first, selector, start):
    """Project a landing pad onto the exception and selector it actually receives.

    Calls are SSA values indexed in the original effect stream. A suffix that depends on any
    other value removed with the inner dispatch cannot be attributed to the enclosing handler.
    """
    order = [first, selector, *range(start, len(effects))]
    indices = {old: new for new, old in enumerate(order)}
    _refuse(len(indices) != len(order))

    def remap(value):
        if not isinstance(value, tuple):
            return value
        if value[:1] in (('res',), ('typeid',), ('assignable',)):
            _refuse(value[1] not in indices)
            return (value[0], indices[value[1]], *value[2:])
        return tuple(remap(part) for part in value)

    return [remap(effects[i]) for i in order]


def outer_path(effects, first, selector, start, terminal, binding):
    """Verify that the retained exception and selector drive the enclosing finally."""
    result = _check_path(project_dispatch(effects, first, selector, start), terminal, binding)
    _refuse(any(binding['slot_role'](slot) != 'end-catch' for slot in result['endCatchSlots']))
    return result


def shared_cleanup_paths(traces, typed, binding):
    """Find calls whose finally dispatches to a proved enclosing typed handler.

    All the alternatives must have a valid unwind chain. The managed path
    continues to the original destructor; its enclosing catch already handles
    a new exception from the destructor or a rethrow of the saved exception.
    """
    from .wasm_catch_regions import _check_path as check_catch
    from .wasm_finally_regions import _Unsupported

    def outer_handler(effects, exception, selector, start, terminal):
        target = id(effects[start][3])
        if target not in typed:
            return None
        _refuse(exception[0] != 'res' or selector is None)
        projected = project_dispatch(effects, exception[1], selector, start)
        fact = check_catch(projected, terminal, binding)
        if fact['outcome'] == 'handler':
            _refuse(fact['clauses'] != typed[target]['clauses'] or fact['stack'] != typed[target]['stack'])
        return target

    try:
        checked = [_check_path(effects, terminal, binding, outer_handler)
                   for effects, terminal, _, _, _ in traces]
        pads = [(n, p) for n, p in enumerate(checked) if p['kind'] == 'pad']
        _refuse(len(pads) != 1)
        chosen, pad = pads[0]
        _refuse(any(binding['slot_role'](slot) != 'end-catch' for path in checked for slot in path['endCatchSlots']))
        return pad, checked, traces[chosen]
    except _Unsupported:
        return None


def _validate_lineage(paths, lineage, dispatcher, binding):
    """Tie every native unwind edge to the same sequence of managed cleanups."""
    from .wasm_finally_regions import _Unsupported

    try:
        _refuse(not any(path.get('outerHandler') == dispatcher for path in paths))
        for path in paths:
            base, reached, completed = 0, None, False
            for chain in path['chains']:
                _refuse(not chain or base + len(chain) > len(lineage))
                for index, (stage, offset, slot) in enumerate(chain):
                    owner = lineage[base + index]
                    _refuse(offset != owner['frameObject'])
                    if stage == 'cleanup':
                        _refuse(not _same_destructor(binding, owner['destructor'], slot))
                    else:
                        _refuse(stage != 'store' or index + 1 != len(chain))
                reached = lineage[base + len(chain) - 1]
                completed = base + len(chain) == len(lineage)
                # A failed end_catch begins unwinding again at the owner whose
                # exception slot had just been filled.
                if chain[-1][0] == 'store':
                    base += len(chain) - 1
            if path['outcome'] == 'destructor':
                _refuse(reached is None or reached['destructorRow'] is not path['terminalRow']
                        or path['chains'][-1][-1][0] != 'store')
            elif path['outcome'] in ('resume', 'outer-catch'):
                _refuse(not completed or path.get('outerHandler', dispatcher) != dispatcher)
        return True
    except _Unsupported:
        return False


def attach_shared_cleanups(traces_by_site, typed, protected, handled, dead, decisions, binding, frame_local):
    """Preserve each original branch to its destructor, starting at the outer catch."""
    groups = {}
    known = {key: (site, fact, dispatch, ()) for key, (site, fact, dispatch) in protected.items()}
    candidates = []
    for site, traces in traces_by_site:
        source = id(site['rows'][site['call']])
        if source not in known:
            proof = shared_cleanup_paths(traces, typed, binding)
            if proof is not None:
                candidates.append((source, site, proof))

    def attach(source, site, proof):
        pad, paths, (_, _, rows, taken, entry) = proof
        original = id(pad['destructorRow'])
        if original not in known:
            return False
        target, fact, dispatcher, parents = known[original]
        lineage = (pad, *parents)
        if not _validate_lineage(paths, lineage, dispatcher, binding):
            return False
        suffix = target['rows'][target['start']:target['call'] + 1]
        _refuse(len(rows) < len(suffix) or list(map(id, rows[-len(suffix):])) != list(map(id, suffix)))
        prefix = rows[:-len(suffix)]
        # Keep plain register assignments on this edge. A shared success
        # continuation can still read them after the destructor returns.
        local_defaults = set()
        for before, after in zip(prefix, prefix[1:]):
            if before[0] == 0x41 and after[0] == 0x21:
                _refuse(after[1] == frame_local)
                local_defaults.update((id(before), id(after)))
        for row in prefix:
            if id(row) not in local_defaults:
                dead[id(row)] = row
        for row, way in taken:
            _refuse(decisions.setdefault(id(row), way) != way)
        owner = groups.setdefault(original, dict(group=len(groups), frameObject=pad['frameObject'],
                                                 destructor=pad['destructor']))
        _refuse(owner['frameObject'] != pad['frameObject'] or owner['destructor'] != pad['destructor'])
        fact['cleanupOwner'] = owner
        leaf = dict(pendingCleanup=owner['group'])
        known[source] = (site, leaf, dispatcher, lineage)
        handled.append((site, leaf, entry))
        return True

    while candidates:
        remaining = [item for item in candidates if not attach(*item)]
        if len(remaining) == len(candidates):
            break
        candidates = remaining
    _refuse(not groups)


def inline_shared_cleanups(nodes, catches, first_region, frame_local, binding, local_webs, first_local):
    """Inline the shared destructor at its guarded site and verify its captures."""
    from .wasm_catch_regions import _uses
    from .wasm_finally_regions import _destructor_call, _lists, _Unsupported, finally_object
    from .wasm_exception_regions import flatten

    new_locals = ()
    owners = {}
    protected_groups = set()
    for rows in _lists(nodes):
        for index, row in enumerate(rows):
            if row[0] != EXCEPTION_REGION:
                continue
            region = catches[row[1] - first_region]
            if 'pendingCleanup' in region:
                protected_groups.add(region['pendingCleanup'])
            if 'cleanupOwner' in region:
                owner = region['cleanupOwner']
                _refuse(owner['group'] in owners)
                owners[owner['group']] = (row, rows[index + 1][1], owner)
    _refuse(owners.keys() != protected_groups)
    claimed = set()
    reused = False
    markers, resets = {}, {}
    for group, (marker, protected, owner) in owners.items():
        kind, value = owner['destructor']
        function = binding['slot_body'](value) if kind == 'slot' else binding['function'](value)
        _refuse(not function or not binding.get('fault_call'))
        frame_object = owner['frameObject']
        indices = [i for i, row in enumerate(protected) if row[0] in (0x10, 0x11)]
        _refuse(len(indices) != 1)
        call_index, = indices
        start, address, end = _destructor_call(protected, call_index, frame_local)
        _refuse(start != 0 or address != frame_object)
        constructors = []
        zero_exception = [(0x20, frame_local), (0x41, 0), (0x36, 2, frame_object)]
        for holder in _lists(nodes):
            if not any(holder[i:i + 3] == zero_exception for i in range(len(holder) - 2)):
                continue
            try:
                construction = finally_object(holder, len(holder), binding, frame_local, frame_object,
                                              function, first_local + len(new_locals))
            except _Unsupported:
                continue
            constructors.append((holder, construction))
        _refuse(len(constructors) != 1)
        (holder, (body, rethrow, slots, begin, kept, captures, handler, copied)), = constructors
        _refuse('handler' in handler or 'functionIndex' not in rethrow)
        verified = binding['fault_call'](function.get('foreign'), [(0x10, rethrow['functionIndex'])], rethrow=True)
        _refuse(not verified)
        reset = (CLEANUP_RESET, group)
        holder[:begin] = kept + [reset]
        protected[:end] = [(CLEANUP_RELEASE, group)] + body + [(CLEANUP_RETHROW, group)]
        owner.update(sha256=function['sha256'], captures=captures, rethrow=verified[1], **handler)
        # For the proof only, model the reset as a local definition and every
        # protected call and the destructor as uses of that definition.
        tag = first_local + len(new_locals) + len(function['locals'])
        initialized = tuple([0x21, tag])
        reads = []
        object_bytes = {b for at in slots for b in range(at, at + 4)}
        resets[id(reset)] = {b for at in slots | copied for b in range(at, at + 4)}

        def annotate(rows):
            view = []
            for row in rows:
                if row is reset:
                    view.append(initialized)
                if row is marker or row[0] == EXCEPTION_REGION and catches[row[1] - first_region].get('pendingCleanup') == group:
                    markers.setdefault(id(row), []).append((id(reset), object_bytes))
                    read = tuple([0x20, tag])
                    reads.append(read)
                    view.append(read)
                view.append((row[0], annotate(row[1]), annotate(row[2])) if row[0] in _CONTROL else row)
            return view

        uses, definitions, webs = local_webs(annotate(nodes))
        reset_definition = webs[definitions[id(initialized)]]['writes'][id(initialized)]
        _refuse(any(id(r) not in uses or webs[uses[id(r)]]['reads'][id(r)] != {reset_definition} for r in reads))
        reused |= bool(claimed & (slots | copied))
        claimed.update(slots | copied)
        new_locals += function['locals']
    if reused or _uses(nodes, claimed, binding, frame_local, {}, check_overlaps=True):
        from .wasm_cleanup_storage import prove_lifetimes
        prove_lifetimes(nodes, markers, resets, binding, frame_local, local_webs, first_local + len(new_locals))
    return new_locals


def enclosing_destructor(paths, binding):
    """Retain one enclosing object only when all unwind chains agree on the destructor it runs."""
    facts = [p[0]['outerCleanup'] for p in paths if 'outerCleanup' in p[0]]
    if not facts:
        return None
    owners = {(p['frameObject'], p['destructor']) for p in facts if p['kind'] == 'pad'}
    _refuse(len(owners) != 1)
    frame, target = owners.pop()
    body = binding['function'](target[1]) if target[0] == 'fn' else binding['slot_body'](target[1])
    _refuse(not body)
    for fact in facts:
        for chain in fact['chains']:
            _refuse(len(chain) != 1)
            stage, offset, slot = chain[0]
            _refuse(offset != frame or stage == 'cleanup' and not _same_destructor(binding, target, slot))
        if fact['outcome'] == 'destructor':
            _refuse(fact['terminalObject'] != frame or fact['terminalDestructor'] != target)
    return dict(frameObject=frame, destructorSha256=body['sha256'])


def dispatch_read(code, at, definitions, binding):
    """A remaining use of a removed landing pad's result must belong to the enclosing dispatch."""
    roles = binding['roles']
    def role(row):
        return roles.get(row[1]) if row[0] == 0x10 else None
    consumer = role(code[at+1]) if at+1 < len(code) else None
    if consumer in ('begin-catch', 'resume'):
        expected = {'find-matching-catch'}
        if consumer == 'resume':
            # The resume block can also be reached from end_catch's native
            # cleanup landing pad, which returns a handle with no type selector.
            expected.add('find-cleanup')
    elif (at >= 2 and at+2 < len(code) and code[at-2] == (0x41, binding['wrapper'])
          and role(code[at-1]) == 'type-id' and code[at+1][0] in (0x46, 0x47)
          and code[at+2][0] in (0x04, 0x0d)):
        expected = {'temp-ret'}
    else:
        return False
    return bool(definitions) and all(i >= 1 and code[i] == (0x21, code[at][1]) and role(code[i-1]) in expected
                                     and (role(code[i-1]) != 'find-matching-catch' or
                                          i >= 2 and code[i-2] == (0x41, binding['wrapper']))
                                     for i in definitions)


def covers_inner_catches(code, catches, cleanups):
    expected = {i: r['enclosingCleanup'] for i, r in enumerate(catches) if 'enclosingCleanup' in r}
    if not expected:
        return True

    covered = set()
    placed = set()

    def visit(rows, scope):
        for i, row in enumerate(rows):
            if row[0] == EXCEPTION_REGION and row[1] in expected:
                proof = expected[row[1]]
                # A compiler can reuse one stack slot and destructor in sibling
                # regions. Only cleanups active at this catch can own it.
                matched = [i for i in scope if cleanups[i]['frameObject'] == proof['frameObject']
                           and cleanups[i]['destructor']['sha256'] == proof['destructorSha256']]
                if row[1] in covered or len(matched) != 1 or matched[0] != scope[-1]:
                    return False
                covered.add(row[1])
            elif row[0] in _CONTROL:
                nested = scope
                if i and rows[i-1][0] == FINALLY_REGION and row[0] == 0x02:
                    owner = rows[i-1][1]
                    if owner in placed or not 0 <= owner < len(cleanups):
                        return False
                    placed.add(owner)
                    nested = (*scope, owner)
                if not visit(row[1], nested) or not visit(row[2], nested):
                    return False
        return True

    return visit(tree(code), ()) and expected.keys() == covered and len(placed) == len(cleanups)
