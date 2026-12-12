"""Move a common address consumer along effect-free, unconditional edges."""


def distribute(nodes, webs, frame=None, calls=None, *, fresh_slot=None, stable_receiver=None):
    edges, assigned, uses, positions = {}, {}, {}, {}
    frame_addresses, call_uses, frame_loads = {}, {}, {}
    common_bases = {}
    number = 0
    if any(web['local']==stable_receiver and web['writes'] for web in webs.values()):
        stable_receiver = None

    def visit(rows, following, labels, inside_loop=False):
        nonlocal number
        next_site = following
        for n in range(len(rows)-1, -1, -1):
            row = rows[n]
            op = row[0]
            site = id(row)
            number += 1
            positions[site] = number
            if op in (0x02, 0x03):
                label = site if op == 0x03 else next_site
                edges[site] = visit(row[1], next_site, labels + (label,), inside_loop or op == 0x03)
            elif op == 0x04:
                visit(row[1], next_site, labels + (next_site,), inside_loop)
                visit(row[2], next_site, labels + (next_site,), inside_loop)
            elif op == 0x0c and row[1] < len(labels):
                edges[site] = labels[-1-row[1]]
            elif op == 0x01:
                edges[site] = next_site
            elif op == 0x21 and n >= 2:
                offset, add = rows[n-2:n]
                if offset[0] == 0x41 and 0 <= offset[1] <= 65535 and add == (0x6a,):
                    assigned[site] = (next_site, offset[1], 2)
                    if frame and n >= 3 and rows[n-3] == (0x20,frame['local']) and offset[1] < frame['size']:
                        frame_addresses[site] = offset[1]
                    if stable_receiver is not None and n >= 3 and rows[n-3] == (0x20,stable_receiver):
                        common_bases[site] = offset[1], rows[n-3:n+1]
                elif (n >= 3 and rows[n-3][0] == 0x41 and rows[n-2:n] == [(0x28,2,0),(0x28,2,92)]):
                    # Leave the actual metadata and static-storage loads at their source positions.
                    assigned[site] = (next_site, 0, 0)
            elif op == 0x20 and n+1 < len(rows) and 0x28 <= rows[n+1][0] <= 0x35:
                uses[site] = rows[n+1]
                if fresh_slot and not inside_loop and rows[n+1][:2]==(0x28,2):
                    frame_loads[site] = (rows,n)
            elif op == 0x20 and not inside_loop and frame and calls and rows[n+1:n+2] == [(0x41,0)]:
                # A repeated consumer could invoke the member twice for the same reaching address.
                tail = rows[n+2:n+4]
                if tail and tail[0][0] == 0x10:
                    call_uses[site] = (rows[n+1:n+3], ('direct',tail[0][1],0))
                elif len(tail)==2 and tail[0][0]==0x41 and tail[1][0]==0x11 and tail[1][2]==0:
                    call_uses[site] = (rows[n+1:n+4], ('indirect',tail[0][1],tail[1][1]))
            # A local.get only places an already evaluated operand on the
            # stack. It cannot change the value of the moving load.
            if op == 0x20:
                edges[site] = next_site
            next_site = site
        return next_site

    def reaches(start, end):
        seen = set()
        while start != end and start in edges and start not in seen:
            seen.add(start)
            start = edges[start]
        return start == end

    visit(nodes, None, ())
    insert, remove, evidence, checked_receivers = {}, set(), [], set()
    moved_calls, snapshots, snapshot_reads = {}, {}, {}
    common_reads = {}
    for web in webs.values():
        writes, reads = web['writes'], web['reads']
        if (len(writes)>1 and reads and 'entry' not in web['defs']
                and writes.keys() <= common_bases.keys() and reads.keys() <= uses.keys()):
            offsets = {common_bases[site][0] for site in writes}
            if len(offsets)==1:
                offset, = offsets
                if all(uses[site][2]+offset<=65535 for site in reads):
                    # Only move the pure, identical address calculation. Every
                    # load stays at its original point, even after other effects.
                    for site in writes:
                        remove.update(id(row) for row in common_bases[site][1])
                    for site in reads:
                        load = uses[site]
                        common_reads[site] = ((0x20,stable_receiver),(*load[:2],load[2]+offset))
                        checked_receivers.add(id(common_reads[site][1]))
                        remove.add(id(load))
                    evidence.append(dict(kind='equivalent-receiver-address',local=web['local'],
                                         receiver=stable_receiver,offset=offset,reads=len(reads)))
                    continue
        if (fresh_slot and len(writes)>1 and 1<len(reads)<=8 and 'entry' not in web['defs']
                and writes.keys() <= frame_addresses.keys() and reads.keys() <= frame_loads.keys()):
            load_sites = sorted((frame_loads[site] for site in reads),key=lambda pair:pair[1])
            rows, first = load_sites[0]
            if (first>0 and all(group is rows for group,_ in load_sites)
                    and rows[first-1]==(0x20,frame['local'])
                    and all(reaches(assigned[site][0],id(rows[first-1])) for site in writes)):
                offsets = [rows[index+1][2] for _,index in load_sites]
                bases = sorted({frame_addresses[site] for site in writes})
                if _private_snapshot(rows[first-1:load_sites[-1][1]+2],frame,web['local'],offsets,bases):
                    slots = [fresh_slot() for _ in offsets]
                    for site in writes:
                        snapshots[site] = (frame_addresses[site],list(zip(offsets,slots)))
                    for (_,index),local in zip(load_sites,slots):
                        snapshot_reads[id(rows[index])] = local
                        remove.add(id(rows[index+1]))
                    evidence.append(dict(kind='merged-frame-address-snapshot',local=web['local'],
                                         addressOffsets=bases,readDisplacements=offsets))
            continue
        if len(writes) < 2 or len(reads) != 1 or 'entry' in web['defs'] or not writes.keys() <= assigned.keys():
            continue
        use, = reads
        if not all(reaches(assigned[k][0], use) for k in writes):
            continue
        if use in call_uses and writes.keys() <= frame_addresses.keys():
            tail, key = call_uses[use]
            try:
                target = calls(key) if callable(calls) else calls.get(key)
            except ValueError:
                target = None
            if (target and not target['static'] and not target['parameters'] and target.get('methodInfoParameter',True)
                    and not any(target.get(k) for k in ('constructor','invoker','genericSpecification','callAdapter','forwardedCall'))
                    and target['result']['storage'] in ('reference','int','uint','bool','enum','byte','sbyte','short','ushort','char')):
                for site in writes:
                    moved_calls[site] = tail
                remove.update(id(row) for row in tail)
                evidence.append(dict(kind='common-frame-receiver-call',local=web['local'],
                                     addressOffsets=sorted({frame_addresses[k] for k in writes}),
                                     metadataMethodIndex=target['metadataMethodIndex'],source=target['evidence']))
            continue
        if use not in uses:
            continue
        load = uses[use]
        if any(load[2] + assigned[k][1] > 65535 for k in writes):
            continue
        for site in writes:
            insert[site] = (load[0], load[1], load[2]+assigned[site][1])
            if site not in frame_addresses:
                checked_receivers.add(id(insert[site]))
        remove.add(id(load))
        evidence.append(dict(kind='common-address-load',local=web['local'],opcode=load[0],alignment=load[1],
                             displacement=load[2],addressOffsets=[assigned[k][1] for k in sorted(writes,key=positions.get)]))

    def rewrite(rows):
        result = []
        for row in rows:
            if id(row) in remove:
                continue
            if id(row) in common_reads:
                result.extend(common_reads[id(row)])
                continue
            if id(row) in snapshots:
                base, fields = snapshots[id(row)]
                del result[-3:]
                for offset,local in fields:
                    result.extend([tuple([0x20,frame['local']]),(0x28,2,base+offset),(0x21,local)])
                continue
            if id(row) in snapshot_reads:
                result.append((0x20,snapshot_reads[id(row)]))
                continue
            if id(row) in insert:
                # Replace const/add by the effective displacement. The typed
                # emitter checks that each original base is a managed object.
                trim = assigned[id(row)][2]
                if trim:
                    del result[-trim:]
                result.append(insert[id(row)])
            elif id(row) in moved_calls:
                # Each path gets independent instruction sites for reaching-definition analysis.
                result.extend(tuple(list(op)) for op in moved_calls[id(row)])
            if row[0] in (0x02,0x03,0x04):
                row = (row[0],rewrite(row[1]),rewrite(row[2]))
            result.append(row)
        return result

    return (rewrite(nodes),evidence,checked_receivers) if evidence else (nodes,[],set())


def _private_snapshot(rows,frame,local,offsets,bases):
    """Prove every intervening effect is bounded and independent of all moved reads."""
    from .wasm_finally_regions import _Machine, _Unsupported
    allowed = {0x20,0x28,0x36,0x37,0x41,0x42,0x6a,0x84,0x86,0x88,0xa7,0xad}
    for base in bases:
        machine = _Machine(dict(threw=-1),frame['local'])
        machine.env[local] = ('fp',base)
        reads = set()
        for offset in offsets:
            start = base+offset
            if start%4 or not 0<=start<=frame['size']-4:
                return False
            reads.update(range(start,start+4))
        observed = []
        try:
            for row in rows:
                op = row[0]
                if op not in allowed:
                    return False
                if op==0x28:
                    address = machine.at(machine.stack[-1],row[2])
                    if address[0]!='fp' or row[1]!=2:
                        return False
                    observed.append(address[1]-base)
                machine.step(row)
                if op in (0x36,0x37):
                    _, _, address, _ = machine.effects[-1]
                    width = 4 if op==0x36 else 8
                    if (address[0]!='fp' or not 0<=address[1]<=frame['size']-width
                            or reads.intersection(range(address[1],address[1]+width))):
                        return False
        except (_Unsupported,ValueError,IndexError):
            return False
        if observed!=offsets:
            return False
    return True
