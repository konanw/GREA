"""Prove scalar boxing in a scratch range also used for a value-type enumerator return."""

from .wasm_finally_regions import _CONTROL, _Machine, _Unsupported


def _store_base(rows, index, frame, binding):
    """Find the untouched frame operand beneath the computed scalar value."""
    base = ('store-base',)
    for start in range(index - 1, max(-1, index - 33), -1):
        op = rows[start][0]
        if op in _CONTROL or op in (0x00, 0x0c, 0x0d, 0x0e, 0x0f, 0x21, 0x22) or 0x36 <= op <= 0x3e:
            break
        if rows[start] != (0x20, frame):
            continue
        machine = _Machine(binding, frame)
        machine.stack.append(base)
        try:
            for row in rows[start+1:index]:
                machine.step(row)
        except (_Unsupported, ValueError, IndexError):
            continue
        if len(machine.stack) == 2 and machine.stack[0] == base:
            return start
    return None


def _box_after_store(rows, index, address, frame, binding):
    """Allow independent stack operands for the eventual consumer of the box."""
    for metadata in range(index + 1, min(index + 6, len(rows))):
        row = rows[metadata]
        call = metadata + 2 + len(address)
        if (row[0] == 0x41 and call < len(rows) and rows[metadata + 1] == (0x28, 2, 0)
                and rows[metadata + 2:call] == address):
            info, store = row[1], rows[index][0]
            if rows[call][0] == 0x10:
                proof = binding['scalar_box'](rows[call][1], info, store)
                if proof:
                    return metadata, call, proof
            if (binding.get('scalar_slot_box') and rows[call][0] == 0x41 and call + 1 < len(rows)
                    and rows[call + 1][0] == 0x11 and rows[call + 1][2] == 0):
                proof = binding['scalar_slot_box'](rows[call][1], rows[call + 1][1], info, store)
                if proof:
                    return metadata, call + 1, proof
        if row[0] not in (0x20, 0x41, 0x42, 0x43, 0x44) or row == (0x20, frame):
            break


def boxed_frame_accesses(nodes, ranges, frame, binding, *, clobbers=None):
    """Build a view for the alias check. The generated program keeps the original store and Box.

    The full-width scalar write immediately dominates the call, and the reviewed helper copies
    exactly this primitive. All value computation, other operands and uses elsewhere remain in
    the check. A write to the live enumerator itself cannot qualify.
    """
    resolve = binding.get('scalar_box')
    if not resolve:
        return nodes, []
    proofs = []

    def project(rows):
        out = []
        i = 0
        while i < len(rows):
            row = rows[i]
            if row[0] in _CONTROL:
                out.append((row[0], project(row[1]), project(row[2])))
            elif row[0] in (0x36, 0x37, 0x38, 0x39):
                align = 3 if row[0] in (0x37, 0x39) else 2
                offset = row[2]
                address = [(0x20, frame)] + ([(0x41, offset), (0x6a,)] if offset else [])
                width = 1 << align
                if row[1] == align and offset % width == 0 and any(start <= offset <= end-width for start,end in ranges):
                    box = _box_after_store(rows, i, address, frame, binding)
                    base = _store_base(rows, i, frame, binding) if box else None
                    if base is not None:
                        metadata, call, proof = box
                        proofs.append(dict(frameOffset=offset, bytes=width, **proof))
                        if clobbers is not None:
                            clobbers[id(row)] = range(offset,offset+width,4)
                        # Redirect only the two known addresses in the analysis view.
                        # The stored value stays a store operand so its own aliases are checked.
                        out[base-i] = (0x41, 0)
                        out.extend([*rows[i:metadata + 2], (0x41, 0), *rows[metadata + 2 + len(address):call+1]])
                        i = call + 1
                        continue
                out.append(row)
            else:
                out.append(row)
            i += 1
        return out

    return project(nodes), proofs


def snapshot_words_live(nodes, first_local, slots, clobbers, local_webs):
    """Detect any promoted local still read after its native word was overwritten."""
    writes = []
    locals_by_offset = {offset:first_local+i for i,offset in enumerate(slots)}
    def annotate(rows):
        out = []
        for row in rows:
            if row[0] in _CONTROL:
                out.append((row[0],annotate(row[1]),annotate(row[2])))
            else:
                out.append(row)
                for at in clobbers.get(id(row),()):
                    if at in locals_by_offset:
                        write = tuple([0x21,locals_by_offset[at]])
                        writes.append(write)
                        out.append(write)
        return out
    _, definitions, webs = local_webs(annotate(nodes))
    for write in writes:
        web = webs[definitions[id(write)]]
        if any(web['writes'][id(write)] in sources for sources in web['reads'].values()):
            return True
    return False
