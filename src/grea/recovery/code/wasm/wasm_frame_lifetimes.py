"""Reaching definitions of private WASM stack storage."""

from collections import defaultdict
from dataclasses import dataclass

from .wasm_enumerator_loops import _READS, _STORES
from .wasm_finally_regions import FINALLY_REGION, _Machine, _Unsupported
from .wasm_record_structures import tree


def _address(value):
    if value[0] == 'fp':
        return True
    if value[0] in ('ld','res','local','c','k','opaque'):
        return False
    return any(_address(part) for part in value if isinstance(part,tuple))


def _native_call_site(code, start, length):
    last = start + length - 1
    return last - (code[last] == (0x1a,))


def _prove(code, frame, producer, copy, transfers, signature, types, call_layout):
    """Check every acyclic path that can observe the result's original bytes."""
    begin, source, dest, width = copy
    native = {id(code[_native_call_site(code,i,length)]):(src,dst,count)
              for i,(length,src,dst,count,_) in transfers.items()}
    copy_site = id(code[_native_call_site(code,begin,transfers[begin][0])])
    make_site = id(code[producer])
    binding = dict(threw=-1,roles={},invokes={},signature=signature,type=types)
    first = _Machine(binding,frame['local'])
    work = [([(tree(code,wide_switch=True),0)],first,frozenset())]
    copied = False
    budget = 12000

    def span(offset, count):
        if count is None or count < 0 or not 0 <= offset <= frame['size']-count:
            raise _Unsupported()
        return frozenset(range(offset,offset+count))

    def jump(frames, depth):
        if not 0 <= depth < len(frames):
            raise _Unsupported()
        del frames[len(frames)-1-depth:]

    try:
        while work:
            frames, machine, alive = work.pop()
            while frames:
                budget -= 1
                if budget < 0 or len(work)>128:
                    return False
                rows,index = frames[-1]
                if index==len(rows):
                    frames.pop()
                    continue
                row = rows[index]
                frames[-1] = (rows,index+1)
                op = row[0]
                if op==2:
                    frames.append((row[1],0))
                    continue
                if op in (3,14) or op >= 0x100:
                    return False
                if op in (4,13):
                    test, = machine.pop()
                    if _address(test):
                        return False
                    if test[0]!='c':
                        alternative = frames.copy()
                        if op==4:
                            alternative.append((row[2],0))
                        work.append((alternative,machine.clone(),alive))
                    if test!=('c',0):
                        if op==4:
                            frames.append((row[1],0))
                        else:
                            jump(frames,row[1])
                    elif op==4:
                        frames.append((row[2],0))
                    continue
                if op==12:
                    jump(frames,row[1])
                    continue
                if op in (0,15):
                    if op==15 and any(_address(value) for value in machine.stack):
                        return False
                    break
                if op in _READS:
                    address = machine.at(machine.stack[-1],row[2])
                    if _address(address) and (address[0]!='fp' or span(address[1],_READS[op]) & alive):
                        return False
                machine.step(row)
                if op in _STORES:
                    effect, = machine.effects[-1:]
                    _, _, address, value = effect
                    if _address(value) or _address(address) and address[0]!='fp':
                        return False
                    if address[0]=='fp':
                        alive -= span(address[1],_STORES[op])
                elif op in (0x10,0x11):
                    _, callee, args, _ = machine.effects[-1]
                    touched = [(n,arg) for n,arg in enumerate(args) if _address(arg)]
                    if id(row)==make_site:
                        if tuple(touched)!=((0,('fp',source)),):
                            return False
                        alive |= span(source,width)
                    elif id(row) in native:
                        src,dst,count = native[id(row)]
                        if id(row)==copy_site:
                            if not span(source,width) <= alive:
                                return False
                            copied = True
                        elif src is not None and span(src,count) & alive:
                            return False
                        alive -= span(dst,count)
                    elif touched:
                        key = ('direct',row[1],0) if op==0x10 else (
                            ('indirect',callee[1],row[1]) if callee[0]=='c' and row[2]==0 else None)
                        layouts = call_layout(key) if key else ()
                        for n,arg in touched:
                            if n>=len(layouts) or arg[0]!='fp' or span(arg[1],layouts[n]) & alive:
                                return False
                elif op==0x24:
                    return False
    except (_Unsupported,ValueError,KeyError,IndexError):
        return False
    return copied


def immediate_result_copy(code, frame, hints, writes, transfers, signature, types, call_layout):
    """Return a movable result only when both the source binding and the immediate copy survive replay."""
    if not signature or not writes:
        return None
    for (site,argument),(instruction,source,identity,storage,width) in sorted(writes.items(),key=lambda item:item[0][0]):
        transfer = transfers.get(site+1)
        if (argument is not None or storage!='managed-value' or not 0 <= site < len(code)
                or code[site]!=instruction or instruction[0] not in (0x10,0x11)
                or transfer is None or (transfer[1],transfer[3])!=(source,width)):
            continue
        _, _, dest, _, helper = transfer
        matches = [(at,record) for at,record in hints if at==source and record['size']==width
                   and record['fields'].get(0,{}).get('identity')==identity]
        if not matches or any(at==source and (at,record) not in matches for at,record in hints):
            continue
        if any(n!=site and at==source for (n,_),(_,at,*_) in writes.items()):
            continue
        if _prove(code,frame,site,(site+1,source,dest,width),transfers,signature,types,call_layout):
            return dict(producer=site, transfer=site+1, sourceOffset=source, offset=dest, bytes=width, source=helper)
    return None


@dataclass(frozen=True)
class _FrameAccess:
    reads: tuple = ()
    writes: tuple = ()
    result: dict | None = None
    operand: tuple | None = None
    load: bool = False
    escape: bool = False


def private_call_effect(key, args, calls, generic_calls, resolve_usage, zero_fill, *, payload_size=None):
    """Use the resolved call ABI to bound every operand that points into the frame."""
    from .wasm_state_methods import MEMORY

    def pieces(value, *, result=False):
        if value.get('frameValueBytes') and (value.get('returnStorage') or not result and payload_size is not None):
            return [(0,value['frameValueBytes'])]
        components = value.get('components',{})
        if components and all(f['storage'] in MEMORY for f in components.values()):
            return [(at,1<<MEMORY[f['storage']][1]) for at,f in components.items()]
        return []

    def full_extent(value, windows):
        size = value.get('frameValueBytes') or value.get('mixedRecord', {}).get('size')
        if not size and isinstance(value.get('typeDefinitionIndex'), int):
            size = payload_size(value['typeDefinitionIndex'])
        return size if size and all(at + width <= size for at, width in windows) else None

    if (zero_fill and len(args)==2 and args[0][0]=='fp' and args[1][0]=='c'
            and args[1][1]>0 and zero_fill(key,args[0][1],args[1][1])):
        return (), [(0,0,args[1][1])], None
    target = None
    tail = args[-1] if args else ()
    if (generic_calls and resolve_usage and tail[:2]==('ld',0x28) and tail[2][0]=='c'):
        usage = resolve_usage(tail[2][1])
        if usage.get('kind')=='generic-method':
            target = generic_calls(key,usage)
    if target is None:
        target = calls(key)
    if not target or any(target.get(k) for k in ('callAdapter','foldedCandidates','foldedLazy','invoker','erasedGetterReceiver')):
        return None
    result = target['result']
    output = pieces(result, result=True)
    receivers = int(not target['static'])
    hidden = int(target.get('methodInfoParameter',True))
    formals = target['parameters']
    if len(args)!=bool(output)+receivers+len(formals)+hidden:
        return None

    reads, writes = [], []
    for n,arg in enumerate(args):
        if not _address(arg):
            continue
        if arg[0]!='fp':
            return None
        if n==0 and output:
            if payload_size is not None:
                width = full_extent(result, output)
                if width is None:
                    return None
                # A native result writer can preserve padding. Treat all bytes
                # as potentially observed and clobbered for zero elimination.
                reads.append((n,0,width))
                writes.append((n,0,width))
                continue
            writes.extend((n,at,width) for at,width in output)
            continue
        parameter = n-bool(output)-receivers
        if parameter==-1 and receivers:
            if target.get('receiverUnused'):
                continue
            if target.get('integralReceiverRead') in ('int','uint'):
                reads.append((n,0,4))
                continue
            receiver = target.get('valueReceiver',{})
            if receiver.get('enumeratorLayout') and receiver.get('payloadBytes'):
                window = (n,0,receiver['payloadBytes'])
                reads.append(window)
                if payload_size is not None:
                    writes.append(window)
                continue
        if n==len(args)-1 and hidden and target.get('methodInfoUnused'):
            continue
        if 0<=parameter<len(formals) and not formals[parameter].get('byRef'):
            formal = formals[parameter]
            windows = pieces(formal)
            if windows:
                if payload_size is not None:
                    width = full_extent(formal, windows)
                    if width is None:
                        return None
                    # The compiler may let the callee mutate its by-value
                    # argument copy, which lives in the caller's native frame.
                    writes.append((n,0,width))
                    windows = [(0,width)]
                reads.extend((n,at,width) for at,width in windows)
                continue
        return None
    return reads,writes,result if output and args[0][0]=='fp' else None


def _frame_accesses(code, nodes, frame, transfers, signature, types, contract, *, record_escapes=False,
                    address_limits=None):
    """Collect fixed-width private accesses without allowing frame addresses across blocks."""
    fp = frame['local']
    get = (0x20, fp)
    positions = {id(row): n for n, row in enumerate(code)}
    native = {_native_call_site(code,i,length): (src, dst, count)
              for i, (length, src, dst, count, _) in transfers.items()}
    accesses = {}
    handlers = set()
    binding = dict(threw=-1, roles={}, invokes={}, signature=signature, type=types)

    def span(addr, width, displacement=0):
        if addr[0]!='fp' or width is None:
            raise _Unsupported()
        start = addr[1]+displacement
        if not 0 <= start <= frame['size']-width:
            raise _Unsupported()
        return start, width

    def boundary(machine):
        if any(_address(value) for value in machine.stack) or any(
                local!=fp and _address(value) for local,value in machine.env.items()):
            raise _Unsupported()

    def output_operand(rows, start, end, arg_count, offset):
        address = [get,(0x41,offset),(0x6a,)] if offset else [get]
        after = start+len(address)
        if after>end or rows[start:after]!=address:
            return None
        # Keep the result operand on the bottom of the stack until the call.
        # Giving it a unique symbol rejects a local tee, reload or consumption
        # by an earlier instruction even if the final address would be equal.
        output = ('output',)
        probe = _Machine(binding,fp)
        probe.stack.append(output)
        for row in rows[after:end]:
            probe.step(row)
            if not probe.stack or probe.stack[0] is not output or any(v is output for v in probe.env.values()):
                return None
        if len(probe.stack)==arg_count+int(rows[end][0]==0x11):
            return positions[id(rows[start])],len(address)

    def statement(rows, machine, handler=False):
        start, cleanup = 0, 0
        for index, row in enumerate(rows):
            op = row[0]
            if op == FINALLY_REGION:
                cleanup = 2
                start = index+1
                continue
            if op in (2,3,4):
                if op == 4 and _address(machine.pop()[0]):
                    raise _Unsupported()
                boundary(machine)
                statement(row[1], machine.clone(), handler or cleanup==1)
                statement(row[2], machine.clone(), handler or cleanup==1)
                cleanup = max(0, cleanup-1)
                machine.env = {fp: ('fp',0)}
                start = index+1
                continue
            if op in (0,12,13,14,15):
                if op in (13,14) and _address(machine.pop()[0]):
                    raise _Unsupported()
                boundary(machine)
                if op!=13:
                    break
                start = index+1
                continue
            site = positions[id(row)]
            if handler:
                handlers.add(site)
            read = None
            if op in _READS and _address(machine.stack[-1]):
                read = span(machine.stack[-1], _READS[op], row[2])
            machine.step(row)
            if address_limits is not None and op in (0x6a, 0x6b) and machine.stack[-1][0] == 'fp':
                if not address_limits[site] <= machine.stack[-1][1] < frame['size']:
                    raise _Unsupported()
            if read is not None:
                accesses[site] = _FrameAccess(reads=(read,), load=index>0 and rows[index-1]==get)
            if op in _STORES:
                _, _, dest, value = machine.effects[-1]
                if _address(value):
                    raise _Unsupported()
                if _address(dest):
                    accesses[site] = _FrameAccess(writes=(span(dest, _STORES[op]),))
            elif op in (0x10,0x11):
                _, callee, args, _ = machine.effects[-1]
                if op==0x11 and _address(callee):
                    raise _Unsupported()
                if site in native:
                    source, dest, width = native[site]
                    reads = () if source is None else (span(('fp',source),width),)
                    accesses[site] = _FrameAccess(reads, (span(('fp',dest),width),))
                elif any(_address(arg) for arg in args):
                    key = ('direct', row[1], 0) if op == 0x10 else (
                        ('indirect', callee[1], row[1]) if callee[0]=='c' and row[2]==0 else None)
                    try:
                        effect = contract(key, args) if key else None
                    except (ValueError, KeyError):
                        if not record_escapes:
                            raise
                        effect = None
                    if effect is None:
                        if not record_escapes:
                            raise _Unsupported()
                        entire = ((0, frame['size']),)
                        accesses[site] = _FrameAccess(entire, entire, escape=True)
                        machine.effects.clear()
                        if not machine.stack:
                            start = index+1
                        continue
                    reads, writes, result = effect
                    reads = tuple(span(args[n], width, displacement) for n, displacement, width in reads)
                    writes = tuple(span(args[n], width, displacement) for n, displacement, width in writes)
                    operand = None
                    if result is not None:
                        # A dedicated hidden output operand starts a complete statement.
                        operand = output_operand(rows,start,index,len(args),args[0][1])
                    accesses[site] = _FrameAccess(reads, writes, result, operand)
            elif op == 0x24 and _address(machine.effects[-1][2]):
                raise _Unsupported()
            machine.effects.clear()
            if not machine.stack:
                start = index+1
        boundary(machine)

    statement(nodes, _Machine(binding,fp))
    return accesses, handlers


def _reaching_frame_bytes(code, nodes, accesses, watched, local_webs, *, per_byte=False):
    """Turn exact read/write spans into byte definitions on the existing structured CFG."""
    indices = {id(row): i for i,row in enumerate(code)}
    reads, writes = {}, {}

    def project(rows):
        out = []
        for row in rows:
            op = row[0]
            if op in (2,3,4):
                out.append((op,project(row[1]),project(row[2])))
                continue
            if op in (0,12,13,14,15):
                out.append(row)
                continue
            site = indices[id(row)]
            access = accesses.get(site)
            if access:
                for offset, width in access.reads:
                    for at in sorted(watched.intersection(range(offset,offset+width))):
                        read = tuple([0x20,at])
                        reads[id(read)] = site, at
                        out.append(read)
                for offset, width in access.writes:
                    for at in sorted(watched.intersection(range(offset,offset+width))):
                        write = tuple([0x21,at])
                        writes[id(write)] = site
                        out.append(write)
            if op == FINALLY_REGION:
                out.append(row)
        return out

    uses, _, webs = local_webs(project(nodes))
    reaching = {}
    for read, (site, byte) in reads.items():
        if read not in uses:
            continue
        web = webs[uses[read]]
        sources = {where: writes[id_] for id_,where in web['writes'].items()}
        definitions = web['reads'][read]
        key = (site, byte) if per_byte else site
        reaching.setdefault(key,set()).update(sources.get(origin) for origin in definitions)
    return reaching


def _escaping_paths(code, nodes, accesses, sites, frame, local_webs):
    # Use a separate def/use word for the fact that the frame address may
    # already be available to arbitrary native code. Loops can carry it back.
    escaped = frame['size']
    projected = {site: _FrameAccess(reads=((escaped,1),) if site in sites else (),
                                    writes=((escaped,1),) if access.escape else ())
                 for site, access in accesses.items() if site in sites or access.escape}
    reaching = _reaching_frame_bytes(code, nodes, projected, {escaped}, local_webs)
    return {site for site, sources in reaching.items() if sources - {None}}


def fold_private_zero_fills(code, frame, transfers, signature, types, contract, local_webs, *,
                            trim_live_clears=True):
    """Erase a clear only when every observation of its bytes is replaced by the WASM zero value."""
    from .wasm_frame_records import _frame_address

    helpers = {_native_call_site(code,i,length): (i,length,proof)
               for i,(length,src,_,_,proof) in transfers.items() if src is None}
    if not helpers or not signature or len(code) > 4096 or any(row[0] >= 0x100 for row in code):
        return code, []
    original = code
    code = [tuple(list(row)) for row in code]
    try:
        nodes = tree(code, wide_switch=True)
        accesses, _ = _frame_accesses(code,nodes,frame,transfers,signature,types,contract,record_escapes=True)
        fp = (0x20, frame['local'])
        zero_writes = {site:(site-2,3,None) for site,access in accesses.items()
                       if access.writes and code[site][0] in _STORES and site >= 2 and code[site-2] == fp
                       and code[site-1] in ((0x41,0),(0x42,0),(0x43,0),(0x44,0))}
        zero_writes.update({site:data for site,data in helpers.items() if site in accesses})
        loads = {site: operand[0] for site, access in accesses.items()
                 if code[site][0] in _READS and access.reads
                 and (operand := _frame_address(code, site, fp)) and 0 <= operand[1] < frame['size']}
        if any(access.escape for access in accesses.values()):
            unsafe = _escaping_paths(code, nodes, accesses, zero_writes.keys() | loads.keys(), frame, local_webs)
            zero_writes = {site: data for site, data in zero_writes.items() if site not in unsafe}
        else:
            unsafe = set()
        watched = {n for site in zero_writes for at,width in accesses[site].writes for n in range(at,at+width)}
        reaching = _reaching_frame_bytes(code,nodes,accesses,watched,local_webs,per_byte=True)
    except (_Unsupported, ValueError, IndexError, KeyError, RecursionError):
        return original, []
    observed, folded = defaultdict(set), {}
    for site, access in accesses.items():
        read_bytes = {n for at,width in access.reads for n in range(at,at+width)}
        relevant = read_bytes & watched
        if not relevant:
            continue
        sources = {byte: reaching.get((site, byte)) for byte in relevant}
        if not all(sources.values()):
            return original, []
        if site in loads and site not in unsafe and read_bytes <= watched and all(
                definitions <= zero_writes.keys() for definitions in sources.values()):
            op = code[site][0]
            constant = 0x43 if op == 0x2a else 0x44 if op == 0x2b else 0x42 if op == 0x29 or op >= 0x30 else 0x41
            first = loads[site]
            folded[first] = (site+1-first, [(constant,0)])
        else:
            for byte, definitions in sources.items():
                for definition in definitions & zero_writes.keys():
                    observed[definition].add(byte)
    evidence = []
    for site, (start, length, proof) in sorted(zero_writes.items()):
        live = observed.get(site)
        if not live:
            folded[start] = (length, [])
        elif site in helpers and trim_live_clears:
            at, width = accesses[site].writes[0]
            words = {byte & ~3 for byte in live}
            if at % 4 or width % 4 or len(words) * 4 == width:
                continue
            # Preserve whole words within the proved write range. The rest
            # have no remaining observers on any path before a new writer.
            stores = [(0x20, frame['local']), (0x41, 0)]
            folded[start] = (length, [row for word in sorted(words)
                                      for row in (*stores, (0x36, 2, word))])
        else:
            continue
        if site in helpers:
            at, width = accesses[site].writes[0]
            evidence.append(dict(kind='private-frame-zero-fill', instruction=site, offset=at, bytes=width,
                                 retainedWords=sorted({byte & ~3 for byte in live}) if live else [],
                                 source=proof))
    if not evidence:
        return original, []
    result = []
    i = 0
    while i < len(code):
        count, rows = folded.get(i, (1, [original[i]]))
        result.extend(rows)
        i += count
    return result, evidence


def prove_frame_reads(code, frame, transfers, signature, types, contract, local_webs):
    """Prove each private read, including arguments to calls, on all reaching paths."""
    from .wasm_parameter_locations import definite_writes

    if not signature or len(code)>4096:
        raise ValueError('Object IR private frame read proof needs the source ABI')
    nodes = tree(code,wide_switch=True)
    try:
        accesses, _ = _frame_accesses(code,nodes,frame,transfers,signature,types,contract)
    except (_Unsupported, ValueError, IndexError, KeyError) as exc:
        raise ValueError('Object IR private frame read has an unproved memory access') from exc
    positions = {id(row): n for n,row in enumerate(code)}
    reached = set()

    def visit(row, assigned):
        site = positions.get(id(row))
        access = accesses.get(site)
        if access is None:
            return
        reached.add(site)
        for offset, width in access.reads:
            if not set(range(offset,offset+width)) <= assigned:
                raise ValueError('Object IR frame read precedes definite write on a reaching path')
        for offset, width in access.writes:
            assigned.update(range(offset,offset+width))

    definite_writes(nodes,visit,cleanup_marker=FINALLY_REGION)
    reaching = {}
    # A finally handler can enter after any protected call. Its definite
    # assignment is checked against the pre-try state above.
    if all(row[0]!=FINALLY_REGION for row in code):
        watched = {byte for site in reached for offset,width in accesses[site].reads
                   for byte in range(offset,offset+width)}
        if watched:
            reaching = _reaching_frame_bytes(code,nodes,accesses,watched,local_webs)

    def ranges(spans):
        return [dict(offset=offset,bytes=width) for offset,width in spans]

    reads, writes = [], []
    for site in sorted(reached):
        access = accesses[site]
        if access.reads:
            proof = dict(sourceInstruction=site,ranges=ranges(access.reads))
            if site in reaching:
                if None in reaching[site]:
                    raise ValueError('Object IR frame read has an uninitialized reaching definition')
                proof['reachingWrites'] = sorted(reaching[site])
            reads.append(proof)
        if access.writes:
            proof = dict(sourceInstruction=site,ranges=ranges(access.writes))
            if access.result:
                proof['resultType'] = access.result['type']
            writes.append(proof)
    return dict(kind='definite-frame-reads',sourceFrameBytes=frame['size'],reads=reads,writes=writes)


def _stable_cleanup_reads(code, nodes, accesses, captures):
    """A capture can attest to the same value lifetime from entry through cleanup."""
    positions = {id(row): n for n,row in enumerate(code)}

    def body_writes(rows):
        for row in rows:
            if row[0] in (2,3,4):
                yield from body_writes(row[1])
                yield from body_writes(row[2])
            else:
                yield from accesses.get(positions[id(row)],_FrameAccess()).writes

    def walk(rows):
        for index,row in enumerate(rows):
            if row[0] in (2,3,4):
                yield from walk(row[1])
                yield from walk(row[2])
            elif row[0]==FINALLY_REGION and row[1] in captures:
                windows = captures[row[1]]
                protected, handler = rows[index+1:index+3]
                if protected[0]!=2 or handler[0]!=2:
                    raise ValueError('Frame lifetime cleanup has unproved control flow')
                writes = [*body_writes(protected[1]), *body_writes(handler[1])]
                if all(not (at<start+width and start<at+size) for at,size in windows for start,width in writes):
                    yield positions[id(row)],_FrameAccess(reads=windows)

    return walk(nodes)


def split_result_lifetimes(code, frame, transfers, signature, types, contract, local_webs, *, cleanups=()):
    """Recover exact output temporaries that share physical bytes with another typed return."""
    if not signature or len(code)>4096:
        return None
    nodes = tree(code,wide_switch=True)
    try:
        accesses, handlers = _frame_accesses(code,nodes,frame,transfers,signature,types,contract)
    except (_Unsupported, ValueError, IndexError, KeyError):
        return None
    chosen = {}
    for site, access in accesses.items():
        if (not (access.result and access.result.get('frameValueBytes') and access.result.get('returnStorage'))
                or access.operand is None or len(access.writes)!=1):
            continue
        start,width = access.writes[0]
        overlaps = any(
            other!=site and other_access.operand is not None
            and other_access.result['identity']!=access.result['identity']
            and any(start<at+size and at<start+width for at,size in other_access.writes)
            for other,other_access in accesses.items()
        )
        if overlaps:
            chosen[site] = dict(sourceOffset=start,bytes=width,result=access.result,operand=access.operand)
    if not chosen or len(chosen)>8:
        return None
    watched = {at for p in chosen.values() for at in range(p['sourceOffset'],p['sourceOffset']+p['bytes'])}
    # A native call can fail after a partial write. Never let its relocated bytes
    # escape to a handler, even when the normal CFG would suggest a unique definition.
    if any(watched.intersection(range(at,at+width)) for i in handlers if i in accesses
           for at,width in accesses[i].reads+accesses[i].writes):
        return None
    widths = {}
    for access in accesses.values():
        for at,width in access.reads+access.writes:
            widths[at] = max(width,widths.get(at,0))
    captures = {i:tuple((at,widths.get(at,frame['size']-at)) for at in cleanup['captures'])
                for i,cleanup in enumerate(cleanups) if cleanup['captures']}
    if any(watched.intersection(range(at,at+width)) for windows in captures.values() for at,width in windows):
        return None
    cleanup_reads = dict(_stable_cleanup_reads(code,nodes,accesses,captures))
    copy_sites = {site:transfer for site,p in chosen.items() if (transfer:=transfers.get(site+1))
                  and (transfer[1],transfer[3])==(p['sourceOffset'],p['bytes'])
                  and abs(transfer[2]-p['sourceOffset'])>=p['bytes']}
    observed = watched | {at for _,_,dest,width,_ in copy_sites.values() for at in range(dest,dest+width)}
    reaching = _reaching_frame_bytes(code,nodes,accesses|cleanup_reads,observed,local_webs)
    deltas, edits, proof = {}, {}, []
    end = (frame['size']+7)//8*8
    for site, plan in sorted(chosen.items()):
        at, width = plan['sourceOffset'], plan['bytes']
        record = dict(producer=site, sourceOffset=at, bytes=width, consumers=[],
                      type=plan['result']['type'])
        following = copy_sites.get(site)
        if following:
            length, _, dest, _, helper = following
            copy_call = site+length-1
            if reaching.get(copy_call)!={site}:
                return None
            edits[site+1] = length, ()
            destination_reads = sorted(index for index,defs in reaching.items() if defs=={copy_call})
            record.update(transfer=site+1, source=helper, destinationConsumers=destination_reads,
                          cleanupConsumers=[index for index in destination_reads if index in cleanup_reads])
        else:
            dest = end
            end += (width+7)//8*8
            record['virtualLocal'] = True
        plan['offset'] = record['offset'] = dest
        deltas[site] = dest-at
        proof.append(record)
        begin, count = plan['operand']
        edits[begin] = count, ((0x20,frame['local']),(0x41,dest),(0x6a,))
    for site, definitions in sorted(reaching.items()):
        relocated = definitions & chosen.keys()
        if not relocated:
            continue
        if len(definitions)!=1:
            return None
        producer = next(iter(relocated))
        record = next(p for p in proof if p['producer']==producer)
        record['consumers'].append(site)
        if 'transfer' in record:
            if site != producer+transfers[record['transfer']][0]-1:
                return None
        else:
            access = accesses[site]
            start,width = access.reads[0]
            if (not access.load or len(access.reads)!=1 or not record['sourceOffset']<=start
                    or start+width>record['sourceOffset']+record['bytes']):
                return None
            row = code[site]
            edits[site] = 1, ((*row[:2],row[2]+deltas[producer]),)

    # Keep the earlier typed returns that still supply unchanged reads of these bytes.
    for site,definitions in sorted(reaching.items()):
        if len(definitions)!=1:
            continue
        source = accesses.get(next(iter(definitions)))
        if source is not None and source.result and not source.result.get('frameValueBytes'):
            proof.append(dict(producer=next(iter(definitions)), consumer=site, type=source.result['type'],
                              sourceOffset=source.writes[0][0], bytes=sum(n for _,n in source.writes)))

    out, writes = [], {}
    cursor = 0
    while cursor<len(code):
        if cursor in chosen:
            writes[len(out)] = chosen[cursor]
        length, rows = edits.get(cursor,(1,(code[cursor],)))
        out.extend(rows)
        cursor += length
    return out,max(end,frame['size']),writes,proof
