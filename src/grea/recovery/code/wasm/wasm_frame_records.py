"""Bind byte ranges in a private WASM frame to native managed locals.

Layout seeds come from a registered by-value copy or a typed i64 producer.
Propagate them only across instruction-exact, equal-width local copies.
Padding can travel with a record but can never supply an observable value.
"""
from collections import defaultdict, deque

from .wasm_record_structures import tree
from .wasm_state_methods import MEMORY


COPY, ZERO = 0x10E, 0x10F


class FrameWriteSites:
    """Carry typed producer sites into definite assignment and recheck each on the final lowering."""
    def __init__(self, code, hints, plan):
        self.code = code
        self.positions = {}
        for i,row in enumerate(code):
            key = id(row)
            self.positions[key] = None if key in self.positions else i
        self.hints = hints
        self.plan = plan or {}
        self.applied = set()
        self.seen = set()

    def observe(self, row, at, cell, *, argument=None):
        site = self.positions.get(id(row))
        if site is None:
            return
        key = (site,argument)
        proof = (tuple(row),at,cell['identity'],cell['storage'],field_size(cell))
        if self.hints is not None and self.hints.setdefault(key,proof) != proof:
            raise ValueError('Object IR frame producer has inconsistent typed destinations')
        if self.plan.get(key) == proof:
            self.seen.add(key)

    def bind(self, records):
        for (site,argument),(instruction,at,identity,storage,size) in self.plan.items():
            cell = records.slots.get(at)
            if (not 0 <= site < len(self.code) or self.code[site] != instruction or self.positions[id(self.code[site])] != site
                    or not cell or (cell['identity'],cell['storage'],field_size(cell)) != (identity,storage,size)):
                raise ValueError('Object IR frame producer differs from its typed destination')
            records.producer_writes[id(self.code[site])].add(at)
            self.applied.add((site,argument))

    def verify(self):
        if self.applied - self.seen:
            raise ValueError('Object IR frame producer was not proved during final lowering')


def field_size(field):
    if field['storage']=='managed-value':
        return field['payloadBytes']
    return 8 if field['storage'] == 'managed-i64' else 1 << MEMORY[field['storage']][1]


def zero_word_layout(start, count, frame_size, slots):
    """Partition a word-aligned native fill into complete typed cells and remaining raw words."""
    if start<0 or count<=0 or start%4 or count%4 or start+count>frame_size:
        return None
    raw=set(range(start,start+count,4))
    managed=[]
    for at,field in sorted(slots.items()):
        if field['storage'] not in MEMORY and field['storage'] not in ('managed-value','managed-i64'):
            return None
        size=field_size(field)
        if at+size<=start or at>=start+count:
            continue
        if at%4 or size%4 or at<start or at+size>start+count:
            return None
        cells=set(range(at,at+size,4))
        if not cells<=raw:
            return None
        raw-=cells
        managed.append(at)
    return managed,sorted(raw)


def _interleaved_value_copies(sites, owners, begin):
    """Collect consecutive lane copies of separate aggregates when their ranges cannot interfere."""
    records = {}
    parts = {}
    at = begin
    for _ in range(32):
        if at not in sites:
            return None
        length, src, dst, width = sites[at]
        owner = owners.get(dst)
        if src is None or owner is None:
            return None
        start, size = owner
        source = src-(dst-start)
        if dst+width > start+size or source < 0 or abs(source-start) < size:
            return None
        key = (source,start,size)
        if key not in records:
            # Source ranges may be shared. No destination may alias another
            # destination or any other source that the grouped stores advance.
            for old_source, old_start, old_size in records:
                if any(a < b+old_size and b < a+size for a,b in
                       ((start,old_start),(start,old_source),(source,old_start))):
                    return None
            records[key] = (at,length,set())
        written = records[key][2]
        lanes = set(range(dst,dst+width))
        if written & lanes:
            return None
        written.update(lanes)
        parts[at] = length
        at += length
        if all(len(written)==extent for (_,_,extent),(_,_,written) in records.items()):
            combined = {first:(span,source,dest,extent)
                        for (source,dest,extent),(first,span,_) in records.items()}
            return at, combined, {i:n for i,n in parts.items() if i not in combined}
    return None


def _whole_value_transfers(sites, slots, *, erasures=None):
    """Group consecutive private stores that copy or clear every byte of one opaque value."""
    owners={at+n:(at,field_size(field)) for at,field in slots.items() if field['storage']=='managed-value'
            for n in range(field_size(field))}
    if not owners:
        return sites
    merged={}
    skip=0
    for i,site in sorted(sites.items()):
        if i<skip:
            continue
        length,src,dst,width=site
        owner=owners.get(dst)
        if not owner or owner==(dst,width):
            merged[i]=site
            continue
        start,size=owner
        source_start=None if src is None else src-(dst-start)
        if source_start is not None and abs(start-source_start)<size:
            raise ValueError('Object IR overlapping aggregate frame copy')
        covered=set()
        j=i
        while j in sites and len(covered)<size:
            span,read,write,n=sites[j]
            if (write<start or write+n>start+size or read!=(None if source_start is None else source_start+write-start)
                    or covered.intersection(range(write,write+n))):
                break
            covered.update(range(write,write+n))
            j+=span
        if len(covered)!=size:
            woven = _interleaved_value_copies(sites,owners,i) if erasures is not None and src is not None else None
            if woven:
                skip, transfers, erased = woven
                merged.update(transfers)
                erasures.update(erased)
                continue
            raise ValueError('Object IR frame transfer exposes part of an opaque value')
        merged[i]=j-i,source_start,start,size
        skip=j
    return merged


def _copy_range(load, store, size):
    width = {(0x28, 0x36): 4, (0x29, 0x37): 8}.get((load[0], store[0]))
    if not width:
        return None
    for _, align, at in (load, store):
        if align not in (2, width.bit_length() - 1) or at < 0 or at % (1 << align) or at + width > size:
            return None
    return load[2], store[2], width


def _frame_address(code, end, frame_get):
    if end and code[end-1] == frame_get:
        return end-1, 0
    if (end >= 3 and code[end-3] == frame_get and code[end-2][0] == 0x41
            and code[end-1] in ((0x6a,), (0x6b,))):
        offset = code[end-2][1]
        return end-3, offset if code[end-1] == (0x6a,) else -offset
    return None


def expand_frame_snapshots(code, frame, local_webs):
    """Expand private lane snapshots whose every use is an exact copy store."""
    from .wasm_enumerator_loops import _STORES
    from .wasm_frame_views import snapshot_effect

    frame_get = (0x20, frame['local'])
    size = frame['size']
    snapshots = [i for i in range(len(code) - 2)
                 if code[i] == frame_get and code[i+1][0] in (0x28, 0x29)
                 and code[i+2][0] == 0x21 and code[i+2][1] != frame['local']]
    if not snapshots:
        return code, []
    occurrences = [tuple(list(row)) for row in code]
    _, definitions, webs = local_webs(tree(occurrences, wide_switch=True))
    positions = {id(row): i for i, row in enumerate(occurrences)}
    stores = {}
    for i in range(2, len(code)):
        if code[i][0] in _STORES and code[i-1][0] in (0x20, 0x41, 0x42, 0x43, 0x44):
            dest = _frame_address(code, i-1, frame_get)
            if dest and 0 <= dest[1] <= size:
                stores[i] = dest[0], dest[1]+code[i][2], _STORES[code[i][0]]

    edits, evidence = {}, []
    for start in snapshots:
        definition = id(occurrences[start+2])
        if definition not in definitions:
            continue
        web = webs[definitions[definition]]
        origin = web['writes'][definition]
        uses = sorted(positions[read] for read, origins in web['reads'].items() if origin in origins)
        if not uses or uses[0] <= start+2 or uses[-1]-start > 128 or any(
                web['reads'][id(occurrences[i])] != {origin} or i+1 not in stores for i in uses):
            continue
        load = code[start+1]
        source, width = load[2], 8 if load[0] == 0x29 else 4
        copies = {}
        for i in uses:
            begin, dest, _ = stores[i+1]
            store = code[i+1]
            span = _copy_range(load, (store[0], store[1], dest), size)
            if not span or begin <= start+2 or abs(dest-source) < width:
                break
            copies[begin] = (i+2-begin, [frame_get, frame_get, load, (*store[:2], dest)])
        else:
            if not all(snapshot_effect(code[i], stores.get(i), source, width, size)
                       for i in range(start+3, uses[-1]+1)):
                continue
            edits[start] = (3, [])
            edits.update(copies)
            evidence.append(dict(kind='private-frame-lane-snapshot', instruction=start, sourceOffset=source,
                                 bytes=width, stores=[i+1 for i in uses]))
    rewritten, i = [], 0
    while i < len(code):
        count, rows = edits.get(i, (1, [code[i]]))
        rewritten.extend(rows)
        i += count
    return (rewritten, evidence) if evidence else (code, [])


def _frame_copies(code, frame_get, size):
    """Replace a scratch-local snapshot only when these stores exhaust its reaching uses."""
    copies = {}
    webs = None
    for i in range(len(code) - 3):
        if code[i] != frame_get:
            continue
        load, spill = code[i + 1:i + 3]
        if load[0] not in (0x28, 0x29) or spill[0] != 0x21 or spill[1] == frame_get[1]:
            continue
        stores = []
        j = i + 3
        while j + 2 < len(code) and code[j] == frame_get and code[j + 1] == (0x20, spill[1]):
            span = _copy_range(load, code[j + 2], size)
            if not span or abs(span[0] - span[1]) < span[2]:
                break
            stores.append((j, span))
            j += 3
        if not stores:
            continue
        if webs is None:
            from .wasm_state_ir import local_webs
            # Distinguish occurrences even when a decoder interned equal tuples.
            occurrences = [tuple(list(row)) for row in code]
            _, definitions, webs = local_webs(tree(occurrences))
        key = id(occurrences[i + 2])
        web = webs[definitions[key]]
        uses = {id(occurrences[j + 1]) for j, _ in stores}
        origin = web['writes'][key]
        if uses != {read for read, origins in web['reads'].items() if origin in origins}:
            continue
        if any(web['reads'][read] != {origin} for read in uses):
            continue
        copies[i] = (6, *stores[0][1])
        for j, span in stores[1:]:
            copies[j] = (3, *span)
    for i in range(3, len(code)):
        store = code[i]
        if store[0] not in (0x36, 0x37) or code[i-1][0] not in (0x28, 0x29):
            continue
        source = _frame_address(code, i-1, frame_get)
        destination = _frame_address(code, source[0], frame_get) if source else None
        if not destination:
            continue
        start, dst = destination
        _, src = source
        load = code[i-1]
        span = _copy_range((load[0], load[1], src+load[2]), (store[0], store[1], dst+store[2]), size)
        if span and min(dst,src)>=0 and max(dst,src)<=size:
            copies[start] = (i+1-start, *span)
    return copies


def native_transfers(code, frame, resolve, *, resolve_slot=None, resolve_zero=None, returned_addresses=None):
    """Match exact frame operands and optionally record a live destination result."""
    if not (resolve or resolve_slot or resolve_zero):
        return {}
    frame_get = (0x20, frame['local'])

    result = {}
    for i, row in enumerate(code):
        if row[0] == 0x10:
            bind, target, end = resolve, row[1], i
            key = ('direct', target, 0)
        elif (row[0] == 0x11 and row[2] == 0 and i and code[i-1][0] == 0x41 and code[i-1][1] >= 0):
            bind, target, end = resolve_slot, (code[i-1][1], row[1]), i-1
            key = ('indirect', *target)
        else:
            continue
        # The resolver proves both the exact void ABI and a uniquely bound
        # function body, whether the target is direct or a constant table slot.
        if resolve_zero and end >= 2 and code[end-1][0] == 0x41:
            count = code[end-1][1]
            destination = _frame_address(code, end-1, frame_get)
            if destination:
                start, dst = destination
                proof = resolve_zero(key, dst, count) if 0 <= dst < dst + count <= frame['size'] else None
                if proof:
                    result[start] = (i+1-start, None, dst, count, proof)
                    continue
        dropped = code[i+1:i+2] == [(0x1a,)]
        if not bind or not dropped and returned_addresses is None:
            continue
        if end < 3 or code[end-1][0] != 0x41:
            continue
        count = code[end-1][1]
        source = (end-2, None) if code[end-2] == (0x41, 0) else _frame_address(code, end-1, frame_get)
        if not source:
            continue
        destination = _frame_address(code, source[0], frame_get)
        if not destination:
            continue
        start, dst = destination
        src = source[1]
        if not 0 < count <= frame['size'] or any(at < 0 or at+count > frame['size'] for at in (dst,src) if at is not None):
            continue
        proof = bind(target, frame['size'], dst, src, count)
        if proof:
            result[start] = (i+1+dropped-start, src, dst, count, proof)
            if not dropped:
                returned_addresses[start] = code[start:source[0]]
    return result


def _boolean_sources(code, positions):
    """Prove integer producers have exactly the bits of a managed Boolean."""
    if not positions:
        return set()
    from .wasm_state_ir import local_webs
    source = [tuple(list(row)) for row in code]
    where = {id(row): i for i, row in enumerate(source)}
    uses, _, webs = local_webs(tree(source))
    definitions = {origin: where[site] for web in webs.values() for site, origin in web['writes'].items()}
    memo = {}

    def canonical(at, active):
        if at in memo:
            return memo[at]
        if at < 0 or at in active or len(active) >= 64:
            return False
        row = source[at]
        op = row[0]
        if op == 0x41:
            return row[1] in (0, 1)
        if 0x45 <= op <= 0x66:
            return True  # Every WASM comparison produces exactly zero or one.
        if op in (0x71, 0x72, 0x73) and at and source[at-1] in ((0x41, 0), (0x41, 1)):
            return op == 0x71 or canonical(at-2, active | {at})
        if op == 0x22:
            return canonical(at-1, active | {at})
        if op != 0x20 or id(row) not in uses:
            return False
        origins = webs[uses[id(row)]]['reads'][id(row)]
        proved = bool(origins) and all(origin in definitions and canonical(definitions[origin]-1, active | {at})
                                       for origin in origins)
        if proved:
            memo[at] = True
        return proved

    return {site for site, pos in positions.items() if canonical(pos, set())}


def _field_key(field):
    identity = field['identity']
    definition = field.get('genericDefinitionIndex')
    # A constructed reference and a by-ref parameter can describe the
    # same closed type with different IL2CPP handles.
    if field['storage'] == 'reference' and type(definition) is int and definition >= 0 and '<' in field['type']:
        identity = ('generic-reference', definition)
    return identity, field['type'], field['storage']


def _addressable_layouts(hints):
    """Use one struct location where a registered ref and one of its fields share bytes."""
    fields = defaultdict(set)
    for start, hint in hints:
        for offset, field in hint['fields'].items():
            if field['storage'] != 'managed-value':
                fields[start+offset].add(_field_key(field))
    records = {}
    for start, hint in hints:
        layout = hint.get('receiverLayout') or hint.get('referenceLayout')
        if not layout:
            continue
        if 'receiverLayout' in hint or any(_field_key(field) in fields[start+offset] for offset, field in layout['fields'].items()):
            previous = records.setdefault(start, hint)
            if previous != hint:
                raise ValueError('Object IR conflicting frame value layouts')
    aliases = {}
    for start, hint in records.items():
        limit = start+hint['size']
        if any(other != start and other < limit and start < other+record['size'] for other, record in records.items()):
            raise ValueError('Object IR conflicting frame value layouts')
        layout = hint.get('receiverLayout') or hint['referenceLayout']
        for offset, field in layout['fields'].items():
            aliases[start+offset] = (start, field['target'])
    expanded = [(at, (hint.get('receiverLayout') or hint['referenceLayout']) if records.get(at)==hint else hint)
                for at, hint in hints]
    return expanded, records, aliases


class FrameRecords:
    def __init__(self, code, frame, hints, transfers=None, returned_addresses=None, *, raw_zero_words=False,
                 private_frame_views=False, reference_member=None):
        self.slots = {}
        self.cells = {}
        self.replacements = {}
        self.returned_addresses = returned_addresses or {}
        self.native_helpers = {}
        self.scalar_writes = {}
        self.producer_writes = defaultdict(set)
        hints, self.addressable_records, self.member_aliases = _addressable_layouts(hints)
        self.boxed_booleans = {at for at, desc in hints if desc.get('boxedScalar') and desc['fields'][0]['storage'] == 'bool'}
        size = frame['size']
        frame_get = (0x20, frame['local'])
        copies = _frame_copies(code, frame_get, size)
        for i, (length, src, dst, width, proof) in (transfers or {}).items():
            if src is not None:
                copies[i] = length, src, dst, width
        if private_frame_views:
            from .wasm_frame_views import keep_whole_copy_layouts

            copies = keep_whole_copy_layouts(copies, hints)
        edges = defaultdict(set)
        for _, src, dst, width in copies.values():
            for n in range(width):
                edges[src+n].add(dst+n)
                edges[dst+n].add(src+n)

        queue = deque()
        descriptors = {}

        def mark(at, cell):
            if at in self.cells:
                if self.cells[at] != cell:
                    raise ValueError('Object IR conflicting frame value layouts')
            else:
                self.cells[at] = cell
                queue.append(at)

        def seed(at, record):
            if at < 0 or at % record['alignment'] or at + record['size'] > size:
                raise ValueError('Object IR record extends outside aligned frame storage')
            cells = [None] * record['size']
            for offset, field in record['fields'].items():
                key = _field_key(field)
                descriptors[key] = field
                for n in range(field_size(field)):
                    cells[offset+n] = (key, n)
            for n, cell in enumerate(cells):
                mark(at+n, cell)

        def propagate():
            while queue:
                at = queue.popleft()
                for dest in edges[at]:
                    mark(dest, self.cells[at])

        inferred_references = []
        for at, record in hints:
            if reference_member and record.get('inferredReference'):
                inferred_references.append((at, record))
            else:
                seed(at, record)
        propagate()
        for at, record in inferred_references:
            existing = self.cells.get(at)
            if existing is not None:
                key, part = existing
                aggregate = descriptors[key]
                if aggregate['storage'] == 'managed-value' and part + 4 <= field_size(aggregate):
                    member = reference_member(aggregate, part)
                    if member and _field_key(member) == _field_key(record['fields'][0]):
                        continue
            seed(at, record)
            propagate()
        if raw_zero_words:
            # Layouts and padding from the metadata take priority. The only
            # additional cells are bits of complete, otherwise untyped words.
            raw = dict(identity='uint', storage='uint', type='uint', rawZeroWord=True)
            key = ('raw-zero-word', _field_key(raw))
            descriptors[key] = raw
            for _, src, dst, width, _ in (transfers or {}).values():
                if src is not None or dst % 4 or width % 4:
                    continue
                for at in range(dst, dst+width, 4):
                    if not self.touches(at, 4):
                        for n in range(4):
                            mark(at+n, (key, n))
                        propagate()
        for at, cell in self.cells.items():
            if cell is None:
                continue
            key, part = cell
            start = at - part
            field = descriptors[key]
            width = field_size(field)
            alignment=4 if field['storage']=='managed-value' else width
            if start % alignment or any(self.cells.get(start+n) != (key, n) for n in range(width)):
                raise ValueError('Object IR frame copy splits a managed field')
            self.slots[start] = field
        erasures = {}
        for i, (length, src, dst, width) in _whole_value_transfers(copies,self.slots,erasures=erasures).items():
            if self.touches(src, width) or self.touches(dst, width):
                self.window(src, width)
                self.window(dst, width)
                if src != dst and abs(src-dst) < width:
                    raise ValueError('Object IR overlapping managed frame copy')
                self.replacements[i] = length, (COPY, src, dst, width)
        self.replacements.update((i,(length,None)) for i,length in erasures.items())
        for i, (length, src, dst, width, proof) in (transfers or {}).items():
            if src is None and self.touches(dst, width):
                self.window(dst, width)
                self.replacements[i] = length, (ZERO, dst, width)
            if i in self.returned_addresses and (self.touches(dst, width) or src is not None and self.touches(src, width)):
                expected = (length, (ZERO, dst, width) if src is None else (COPY, src, dst, width))
                if self.replacements.get(i) != expected:
                    raise ValueError('Object IR native transfer with a live result must move a complete frame value')
            if i in self.replacements:
                self.native_helpers[id(self.replacements[i][1])] = proof
        clears={}
        for i in range(len(code) - 2):
            if code[i] != frame_get or code[i+1] not in ((0x41, 0), (0x42, 0)):
                continue
            store = code[i+2]
            width = {(0x41, 0x3a): 1, (0x41, 0x3b): 2, (0x41, 0x36): 4,
                     (0x42, 0x37): 8}.get((code[i+1][0], store[0]))
            if width and self.touches(store[2], width):
                if store[1] > width.bit_length()-1 or store[2] % (1 << store[1]):
                    raise ValueError('Object IR misaligned managed frame clear')
                clears[i]=3,None,store[2],width
        for i,(length,_,dst,width) in _whole_value_transfers(clears,self.slots).items():
            self.window(dst,width)
            self.replacements[i]=length,(ZERO,dst,width)
        boolean_sources = {}
        from .wasm_enumerator_loops import ENUMERATOR_CURRENT
        for i in range(len(code)-2):
            value, store = code[i+1:i+3]
            if (code[i] != frame_get or i in self.replacements or value[0] not in (0x20, 0x41, 0x42, 0x43, 0x44, ENUMERATOR_CURRENT)
                    or not 0x36 <= store[0] <= 0x3e):
                continue
            slot = self.slots.get(store[2])
            memory = MEMORY.get(slot['storage']) if slot else None
            if memory and memory[1:] == (store[1], store[0]):
                # Give each occurrence its own identity, even if the decoder reused a tuple.
                row = tuple(list(store))
                self.replacements[i+2] = 1, row
                self.scalar_writes[id(row)] = store[2]
                if slot['storage'] == 'bool':
                    boolean_sources[id(row)] = i+1
        self.canonical_booleans = _boolean_sources(code, boolean_sources)

    def touches(self, at, width):
        return any(n in self.cells for n in range(at, at+width))

    def addressable(self, at, cell, layout):
        hint = self.addressable_records.get(at)
        return bool(hint and hint['fields']=={0:cell} and hint['referenceLayout']==layout)

    def declarations(self, slots):
        result = [hint['fields'][0]['type']+' greaFrameValue'+str(at)+' = default;'
                  for at,hint in sorted(self.addressable_records.items())]
        for at, field in sorted(slots.items()):
            if at in self.member_aliases:
                base, member = self.member_aliases[at]
                result.append('ref '+field['type']+' greaSlot'+str(at)+' = ref greaFrameValue'+str(base)+'.@'+member+';')
            else:
                result.append(field['type']+' greaSlot'+str(at)+' = default;')
        return result

    def aggregate_at(self, at, width):
        """Find one whole managed value containing the entire native access."""
        cell = self.cells.get(at)
        if cell is None:
            return None
        start = at-cell[1]
        field = self.slots[start]
        if field['storage']=='managed-value' and at+width <= start+field_size(field):
            return start, field

    def window(self, at, width):
        fields = []
        for n in range(at, at+width):
            if n not in self.cells:
                raise ValueError('Object IR frame range lacks a complete layout')
            cell = self.cells[n]
            if cell is None:
                continue
            start = n - cell[1]
            if start < at or start + field_size(self.slots[start]) > at+width:
                raise ValueError('Object IR frame range splits a managed field')
            if start == n:
                fields.append(n)
        return fields

    def rewrite(self, code):
        result = []
        i = 0
        while i < len(code):
            length, row = self.replacements.get(i, (1, code[i]))
            if row is not None:
                result.append(row)
                if row[0] in (COPY, ZERO):
                    result.extend(self.returned_addresses.get(i, ()))
            i += length
        return result

    def cleared_before_branch(self, code):
        """A straight-line frame clear dominates every later label and loop edge."""
        cleared = set()
        for op, *args in code:
            if op in (0x00,0x02,0x03,0x04,0x0c,0x0d,0x0e,0x0f):
                break
            if op == ZERO:
                cleared.update(self.window(*args))
        return bool(self.slots) and self.slots.keys() <= cleared

    def writes_at_entry(self, nodes, *, discover_producers=False):
        """Only exact field stores, clears and snapshot copies establish definite writes."""
        from .wasm_exception_regions import EXCEPTION_REGION
        from .wasm_catch_regions import CAUGHT_EXCEPTION
        from .wasm_enumerator_loops import ENUMERATOR_BEGIN, ENUMERATOR_NEXT, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE
        from .wasm_finally_regions import FINALLY_REGION
        from .wasm_enumerator_fields import COPY_TO_ENUMERATOR_FIELD
        from .wasm_open_context import CONTEXT_CALL
        from .wasm_parameter_locations import definite_writes

        before = {}
        def visit(row, assigned):
            op = row[0]
            if (op >= 0x100 and op not in (COPY, ZERO, EXCEPTION_REGION, CAUGHT_EXCEPTION, CONTEXT_CALL, FINALLY_REGION, COPY_TO_ENUMERATOR_FIELD,
                                   ENUMERATOR_BEGIN, ENUMERATOR_NEXT, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE)):
                raise ValueError('Object IR managed frame has an unproved control marker')
            # A call establishes only the writes checked again by lowering.
            # A catch starts from the state before the protected arm. The IR's
            # following two-arm node already has precisely those incoming edges.
            site = id(row)
            before[site] = before[site].intersection(assigned) if site in before else frozenset(assigned)
            if op == ZERO:
                assigned.update(self.window(row[1], row[2]))
            elif op == COPY:
                destination = self.window(row[2], row[3])
                if not set(self.window(row[1], row[3])) <= assigned:
                    if not discover_producers:
                        raise ValueError('Object IR managed frame copy before definite write')
                    # An unresolved copy cannot furnish a definite write.
                    assigned.difference_update(destination)
                else:
                    assigned.update(destination)
            elif site in self.scalar_writes:
                assigned.add(self.scalar_writes[site])
            assigned.update(self.producer_writes.get(site,()))

        definite_writes(nodes, visit, cleanup_marker=FINALLY_REGION)
        return before

    def assign(self, dst, width, written, src=None):
        fields = self.window(dst, width)
        if src is not None and not set(self.window(src, width)) <= written:
            raise ValueError('Object IR managed frame copy before definite write')
        written.update(fields)
        return ['greaSlot'+str(n)+' = '+('default' if src is None else 'greaSlot'+str(src+n-dst))+';'
                for n in fields]
