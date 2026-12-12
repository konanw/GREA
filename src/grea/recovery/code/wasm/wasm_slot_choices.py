"""Expand a virtual call whose slot is one of a few constants chosen on earlier paths.

The compiler merges `if (c) a.OnShown(); else a.OnHidden();` into one invoker call whose slot operand is a
local set to a different constant on each path. Each constant is a distinct source call, so the call is
rewritten into a chain of comparisons with one constant-slot call per case:

    slot = 13 | 14 ... ; invoke(slot, receiver, args)
    ->  if (slot == 13) invoke(13, receiver, args) else invoke(14, receiver, args)

The local keeps its writes; only the call site changes, and only for a void invoker whose other operands are
plain local reads or constants (they are evaluated once per taken branch, as before).
"""
from .wasm_record_structures import tree

MAX_CHOICES = 8


def expand(code, invoker, local_webs):
    """Return (code, proofs); the code is unchanged when no call has a merged constant slot."""
    rows = [tuple(list(row)) for row in code]
    sites = []
    for at, row in enumerate(rows):
        if row[0] != 0x10:
            continue
        info = invoker(('direct', row[1], 0))
        if (not info or info.get('kind') != 'virtual' or info.get('results') or info.get('structReturn')
                or 'fixedSlot' in info or info.get('constantArguments')):
            continue
        first = at - len(info['arguments']) - 2
        if first < 0 or rows[first][0] != 0x20 or any(r[0] not in (0x20, 0x41) for r in rows[first + 1:at]):
            continue
        sites.append((first, at))
    if not sites:
        return code, []
    uses, defs, webs = local_webs(tree(rows))
    position = {id(row): n for n, row in enumerate(rows)}
    edits, proofs = {}, []
    for first, at in sites:
        slot = rows[first]
        web = uses.get(id(slot))
        if web is None:
            continue
        reaching = webs[web]['reads'][id(slot)]
        writes = {origin: site for site, origin in webs[web]['writes'].items()}
        constants = set()
        for origin in reaching:
            site = position.get(writes.get(origin))
            if origin == 'entry' or site is None or site == 0 or rows[site][0] != 0x21 or rows[site - 1][0] != 0x41:
                constants = None
                break
            constants.add(rows[site - 1][1])
        if not constants or not 2 <= len(constants) <= MAX_CHOICES:
            continue
        choices = sorted(constants)
        operands, call = rows[first + 1:at], rows[at]
        replacement, depth = [], 0
        for value in choices[:-1]:
            replacement += [(0x20, slot[1]), (0x41, value), (0x46,), (0x04,), (0x41, value), *operands, call, (0x05,)]
            depth += 1
        replacement += [(0x41, choices[-1]), *operands, call] + [(0x0b,)] * depth
        edits[first] = (at + 1, replacement)
        proofs.append(dict(kind='virtual-slot-choice', local=slot[1], slots=choices, invokerFunctionIndex=call[1]))
    if not edits:
        return code, []
    out, at = [], 0
    while at < len(rows):
        if at in edits:
            end, replacement = edits[at]
            out.extend(tuple(list(r)) for r in replacement)
            at = end
        else:
            out.append(rows[at])
            at += 1
    return out, proofs
