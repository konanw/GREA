"""Compare original implementations before lowering one open generic method."""

from .wasm_metadata_guards import rewrite
from .wasm_record_structures import instructions, tree
from .wasm_state_frames import strip_dispatch_register


class DifferentImplementations(ValueError):
    """The original functions are known, but do not have one complete instruction shape."""


def guard_normal_form(body, initializer, resolve_usage, globals_=()):
    """Keep the complete instruction tree, local types, and the order and identity of metadata effects."""
    code, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    if any(r in ((0x23,3),(0x24,3)) for r in code):
        if (len(globals_) <= 3 or globals_[3] != dict(module='wasm_split',name='__wasm_split_waitTableId',type=127,mutable=1)
                or any(r in ((0x23,3),(0x24,3)) for r in strip_dispatch_register(code))):
            raise ValueError('Generic method uses an unverified indirect dispatch global')
    facts = []
    nodes = rewrite(tree(code), initializer, resolve_usage, facts)
    # Different cells can implement the same per-specialization once guard. Repeated
    # uses of one cell must keep that relationship in every compared implementation.
    cells = {}
    effects = []
    for fact in facts:
        guard = fact['guard']
        cell = guard['flag']
        effects.append(dict(fact, guard=dict(guard, flag=cells.setdefault(cell, len(cells)))))

    def references_cell(rows):
        for row in rows:
            if row[0] in (0x02, 0x03, 0x04):
                if references_cell(row[1]) or references_cell(row[2]):
                    return True
            elif row[0] == 0x41 and row[1] in cells:
                return True
        return False

    if cells and (references_cell(nodes) or any(f['address'] in cells for f in facts)):
        raise ValueError('Generic metadata guard cell also used outside its flag operation')
    return (locals_, nodes, effects), list(cells)


def split_shape(normalized, abi, resolve_call, signatures, *, imports=None, bindings=None,
                exceptions=None, resolve_context=None):
    """Resolve module-local calls against the shared table before comparing two bodies."""
    from .wasm_boxed_parameters import comparable
    from .wasm_exception_regions import flatten

    locals_, nodes, effects = normalized
    calls = []

    def target(key):
        if imports and key[0] == 'direct' and key[1] in imports:
            source = imports[key[1]]
            identity = (source['module'], source['name'],
                        tuple(source['signature']['params']), tuple(source['signature']['results']))
            calls.append(dict(kind='import', index=key[1], module=source['module'], name=source['name'],
                              signature=source['signature']))
            return None, {'import': identity}
        segment, body = resolve_call(key)
        if not body:
            raise ValueError('Generic implementation calls an unbound native function')
        calls.append(dict(kind=key[0], index=key[1], typeIndex=key[2], segmentSha256=segment,
                          functionIndex=body['functionIndex'], sha256=body['sha256']))
        return segment, body

    guards = []
    for effect in effects:
        guard = effect['guard']
        call = guard['dispatch']
        sh, body = target((call['kind'], call['index'], call.get('typeIndex', 0)))
        identity = body.get('import') or (sh, body['functionIndex'], body['sha256'])
        guards.append(dict(effect, guard=dict(guard, dispatch=identity)))
    ops = flatten(nodes) + [(0x0b,)]
    frame_global = None
    if resolve_context:
        from .wasm_finally_regions import literal_invokes
        from .wasm_state_frames import extract

        # The raw frame writes and reads remain in the comparison. Only the
        # verified, transparent split dispatch register can be erased.
        ops = strip_dispatch_register(ops)
        frame_body, frame = extract(ops)
        if frame:
            index = frame['globalIndex']
            registered = bindings['globals'][index] if 0 <= index < len(bindings['globals']) else {}
            if (registered.get('module'), registered.get('name'), registered.get('type'), registered.get('mutable')) not in (
                    ('primary', 'global$0', 127, 1), ('env', '__stack_pointer', 127, 1)):
                raise ValueError('Unverified private frame import in generic specialization')
            frame_global = index
            spill = frame_body[:3]
            if (len(spill) == 3 and spill[:2] == [(0x20, frame['local']), (0x20, len(abi['params'])-1)]
                    and spill[2][:2] == (0x36,2) and spill[2][2] % 4 == 0
                    and 0 <= spill[2][2] <= frame['size']-4):
                frame = dict(frame, methodInfoSpill=spill[2][2])
        if exceptions:
            positions = {}
            invoke_nodes = tree(ops)
            for site in literal_invokes(invoke_nodes, exceptions):
                slot = site['slot'][1]
                slot_segment, body = resolve_call(('invoke', slot, site['signature']))
                if not body or body['typeSignature'] != site['signature']:
                    raise ValueError('Generic protected call table slot does not match its reviewed invoke ABI')
                identity = body.get('import') or (slot_segment, body['functionIndex'], body['sha256'])
                evidence = dict(kind='protected-table-slot', index=slot, segmentSha256=slot_segment,
                                functionIndex=body['functionIndex'], signature=site['signature'])
                if 'import' in body:
                    evidence['import'] = identity
                else:
                    evidence['sha256'] = body['sha256']
                    context = resolve_context(site, frame, slot_segment, body)
                    if context:
                        identity = (context['contextMethodSpecIndex'], context['metadataMethodIndex'])
                        evidence['context'] = context
                positions[id(site['slot'])] = (-4, identity)
                calls.append(evidence)
            ops = [positions.get(id(row), row) for row in flatten(invoke_nodes)] + [(0x0b,)]
    shape = comparable(ops, abi, locals_, target, signatures, frame_global=frame_global)
    return (abi, locals_, shape, guards), calls


def equivalent_implementations(entries, functions, initializer, resolve_usage, bindings, *,
                               dispatch=None, types=None, shared_memory=(), imports=None,
                               exceptions=None, context_dispatch=None):
    """Retain each registered slot and byte identity after checking its exact managed instruction shape."""
    segments = {key[2] for key in entries}
    split = len(segments) > 1
    if split:
        from .wasm_shared_events import table_binding
        if not dispatch or not types or not segments.issubset(shared_memory):
            raise DifferentImplementations('Generic variants do not share verified memory')
        first_segment = min(segments)
        try:
            for other in segments - {first_segment}:
                table_binding(bindings[first_segment], bindings[other])
        except ValueError as error:
            raise DifferentImplementations('Generic variants do not share the original table') from error
    def compare(contextual):
        first = None
        proofs = []
        for (spec, slot, segment, function), shadowed in sorted(entries.items()):
            original, data, effective_segment = functions[slot]
            if effective_segment != segment or original['functionIndex'] != function:
                raise ValueError('Generic method implementation does not own its registered slot')
            body = data[original['offset']:original['offset'] + original['bytes']]
            normalized, cells = guard_normal_form(body, initializer(segment), resolve_usage, bindings[segment]['globals'])
            shape = segment, original['typeSignature'], normalized
            calls = []
            if split:
                def resolve_call(key):
                    target_segment, target = dispatch(segment, key)
                    if target and key[0] in ('indirect', 'invoke'):
                        table_binding(bindings[segment], bindings[target_segment])
                    return target_segment, target
                additional = dict(imports=imports[segment], exceptions=(exceptions or {}).get(segment),
                                  bindings=bindings[segment], resolve_context=lambda site,frame,sh,cb:
                                  context_dispatch(spec, original['typeSignature'], site, frame, sh, cb)) if contextual else {}
                try:
                    shape, calls = split_shape(normalized, original['typeSignature'], resolve_call, types[segment], **additional)
                except ValueError as error:
                    raise DifferentImplementations('Unproved cross-module generic call or local: '+str(error)) from error
            if first is None:
                first = shape
            elif shape != first:
                raise DifferentImplementations('Registered generic method implementations have different instructions, locals, ABI or metadata effects')
            proofs.append(dict(methodSpecIndex=spec, slot=slot, segmentSha256=segment, functionIndex=function,
                               sha256=original['sha256'], metadataGuardCells=cells, shadowedForwarders=shadowed,
                               **({'originalCalls': calls} if split else {})))
        if not proofs:
            raise ValueError('Generic method has no implementation to compare')
        return proofs

    try:
        return compare(False)
    except DifferentImplementations:
        if not (split and imports and context_dispatch):
            raise
        return compare(True)
