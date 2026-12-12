"""Prove field addresses retained in a local across branches before a later typed load."""

from .wasm_state_methods import field_at


def boolean_component_store(rows, add, stride, fields):
    """Locate the immediate store to one of two nonoverlapping scalar fields of a value."""
    if (add < 3 or not 0x45 <= rows[add-3][0] <= 0x66 or rows[add-2][0] != 0x41
            or rows[add-1][0] not in (0x74,0x6c) or add+2 >= len(rows)):
        return None
    source = rows[add+1]
    if source[0] not in (0x20,0x41,0x43):
        return None
    site = add+2
    if source[0] == 0x20 and rows[site][0] in (0x28,0x2a,0x2c,0x2d,0x2e,0x2f):
        site += 1
    if site >= len(rows) or rows[site][0] not in (0x36,0x38,0x3a,0x3b):
        return None
    op, align, offset = rows[site]
    if stride < 1 << align or offset % (1 << align) or stride % (1 << align):
        return None
    try:
        first, second = (field_at(fields,n,op,align,store=True) for n in (offset,offset+stride))
    except ValueError:
        return None
    if (first.get('identity') != second.get('identity') or first['type'] != second['type']
            or not first.get('target') or not second.get('target') or first['target'] == second['target'] or
            any(f.get('readOnly') or f.get('sourceFieldReadonly') or f.get('sourceExplicitLayout')
                or f.get('getter') or f.get('valueSetter') or f.get('callSetter') for f in (first,second))):
        return None
    return site


def receiver_field_choices(nodes, webs, use_web, this_index, fields):
    """Every write picks a constant offset of the entry receiver and every use immediately loads it."""
    definitions, copies, loads = {}, {}, {}

    def collect(rows):
        for pos, row in enumerate(rows):
            if row[0] in (0x02, 0x03, 0x04):
                collect(row[1])
                collect(row[2])
            elif row[0] == 0x21:
                if pos >= 3:
                    base, offset, add = rows[pos-3:pos]
                    if (base == (0x20, this_index) and offset[0] == 0x41 and offset[1] >= 0
                            and add == (0x6a,) and id(base) in use_web
                            and webs[use_web[id(base)]]['reads'][id(base)] == {'entry'}):
                        definitions[id(row)] = offset[1]
                if pos and rows[pos-1][0] == 0x20 and (read := id(rows[pos-1])) in use_web:
                    reaching = webs[use_web[read]]['reads'][read]
                    if len(reaching) == 1 and 'entry' not in reaching:
                        copies[id(row)] = next(iter(reaching))
            elif row[0] == 0x20 and pos+1 < len(rows) and 0x28 <= rows[pos+1][0] <= 0x2f:
                loads[id(row)] = rows[pos+1]

    collect(nodes)
    # Resolve precomputed addresses by their reaching definition, including
    # copies made inside a switch or loop. A cycle or an entry word is no proof.
    sites = {origin:site for web in webs.values() for site,origin in web['writes'].items()}
    for site in copies:
        origin, seen = site, set()
        while origin in copies and origin not in seen:
            seen.add(origin)
            origin = sites.get(copies[origin])
        if origin in definitions:
            definitions[site] = definitions[origin]
    writes, reads = {}, {}
    type_keys = ('storage','identity','type','typeDefinitionIndex','genericDefinitionIndex','genericArguments','delegateContract')
    for web in webs.values():
        if (len(web['writes']) < 2 or 'entry' in web['defs'] or not web['writes'].keys() <= definitions.keys()
                or not web['reads'] or not web['reads'].keys() <= loads.keys()):
            continue
        offsets = {origin:definitions[site] for site,origin in web['writes'].items()}
        alternatives = {site:sorted({offsets[d] for d in reaching}) for site,reaching in web['reads'].items()}
        if not any(len(choices) > 1 for choices in alternatives.values()):
            continue
        for site, choices in alternatives.items():
            op, align, displacement = loads[site]
            if not all(off+displacement in fields for off in choices):
                break
            try:
                items = [field_at(fields,off+displacement,op,align) for off in choices]
            except ValueError:
                break
            first = items[0]
            if (first.get('storage') not in ('reference','int','uint','float','long','ulong','double','enum',
                                             'bool','byte','sbyte','short','ushort','char')
                    or any(any(item.get(k) != first.get(k) for k in type_keys) for item in items)):
                break
        else:
            writes.update((site, definitions[site]) for site in web['writes'])
            reads.update(alternatives)
    return writes, reads
