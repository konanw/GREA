"""Source by-ref parameters are typed locations, never integer pointer values."""
from dataclasses import dataclass
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, field_at
from grea.recovery.code.wasm.wasm_value_abi import direct_value_member


def complete_out_members(layout, type_index, size, count):
    """Cover the entire sequential payload with writable, named source fields."""
    if len(layout) != count or not count:
        return ()
    end = 0
    for offset, member in sorted(layout.items()):
        abi = MEMORY.get(member['storage'])
        if not abi or offset != end or not direct_value_member(member, type_index, store=True):
            return ()
        end += 1 << abi[1]
    return tuple(sorted(layout)) if end == size else ()


@dataclass(frozen=True)
class ParameterLocation:
    index: int
    descriptor: dict

    def write_keys(self, member=None):
        # Typed keys cannot collide with numeric scratch frame offsets. A
        # whole write/forward and individual member writes meet at the same keys.
        members = self.descriptor.get('outMembers')
        if members:
            return {(self.index, member)} if member in members else {(self.index, at) for at in members}
        return {(self.index, None)}

    def access(self, offset, op, align, store, written):
        if store:
            self.require_writable()
        if self.descriptor['storage']=='struct':
            raise ValueError('Source aggregate field access requires a proved member layout')
        desc=field_at({0:self.descriptor},offset,op,align,store=store)
        if not store:self.require_written(written)
        if store:written.update(self.write_keys())
        return {k:v for k,v in desc.items()if k!='byRef'}

    def require_writable(self):
        if self.descriptor['byRef'] == 'in':
            raise ValueError('Source read-only parameter cannot be written')

    def require_written(self, written, member=None):
        if self.descriptor['byRef']=='out' and not self.write_keys(member) <= written:
            raise ValueError('Object IR out parameter lacks definite write: '+self.descriptor['name'])


def bind(parameters, object_abi):
    result={}
    for index,p in enumerate(parameters):
        if not p.get('byRef'):continue
        if not object_abi or p['byRef']not in ('ref','out','in'):
            raise ValueError('Source by-ref parameter requires typed object ABI')
        whole_struct=(p['storage']=='struct' and p.get('typeKind')==17 and type(p.get('typeDefinitionIndex')) is int
                      and p['typeDefinitionIndex']>=0 and type(p.get('payloadBytes')) is int and 0<p['payloadBytes']<=1024)
        # Component metadata may also describe a callee's scratch-frame
        # reference contract. The entry is still one address with a proved extent.
        if not whole_struct and (p.get('components') or p['storage'] in ('pointer','void','struct')):
            raise ValueError('Source by-ref aggregate parameter requires exact value layout')
        result[index]=ParameterLocation(index,p)
    return result


class OutFlow:
    """Meet definite writes at the actual block exits, using typed IR memory accesses."""

    def __init__(self, locations):
        self.required = set().union(*(p.write_keys() for p in locations.values() if p.descriptor['byRef'] == 'out'))
        self.events = {}
        self.site = None

    def access(self, parameter, *, store=False, member=None):
        if parameter.descriptor['byRef'] != 'out':
            return
        if store and self.site[0] not in range(0x36,0x3f):
            raise ValueError('Out write has no source store instruction')
        self.events.setdefault(id(self.site), []).append((parameter.write_keys(member),store))

    def forward(self, parameter, site):
        """A completed call assigned this parameter through the callee's own `out` parameter."""
        if parameter.descriptor['byRef'] != 'out':
            return
        if site is None or site[0] not in (0x10, 0x11, 0x104):
            raise ValueError('Out forward has no source call instruction')
        self.events.setdefault(id(site), []).append((parameter.write_keys(), True))

    def verify(self, nodes):
        def visit(row, assigned):
            for keys, store in self.events.get(id(row), ()):
                if store:
                    assigned.update(keys)
                elif not keys <= assigned:
                    raise ValueError('Object IR out parameter lacks definite write on reaching path')

        exits = definite_writes(nodes, visit)
        if any(path is not None and not self.required <= path for path in exits):
            raise ValueError('Object IR out parameter lacks definite write on return')


def definite_writes(nodes, visit, *, cleanup_marker=None):
    """Visit reachable instructions with the writes common to every incoming edge."""
    exits = []

    def walk(rows, assigned, labels):
        following = iter(enumerate(rows))
        for index, row in following:
            if assigned is None:
                break
            visit(row, assigned)
            op = row[0]
            if op == cleanup_marker:
                pair = rows[index + 1:index + 3]
                if [block[0] for block in pair] != [2, 2]:
                    raise ValueError('Definite assignment cleanup lacks its protected blocks')
                body, handler = pair
                next(following)
                next(following)
                # An exception may transfer before any assignment in the try. Prove the
                # handler using its entry state and count try writes only on normal exits.
                visit(handler, assigned)
                walk(handler[1], assigned.copy(), labels + [[]])
                visit(body, assigned)
                edges = []
                paths = [walk(body[1], assigned.copy(), labels + [edges]), *edges]
                reachable = [p for p in paths if p is not None]
                assigned = set.intersection(*reachable) if reachable else None
            elif op in (2, 3, 4):
                edges = []
                inner = labels + [edges]
                paths = [walk(row[1], assigned.copy(), inner)]
                if op == 4:
                    paths.append(walk(row[2], assigned.copy(), inner))
                # Writes accumulate. No back edge can weaken the first loop entry.
                if op != 3:
                    paths.extend(edges)
                reachable = [p for p in paths if p is not None]
                assigned = set.intersection(*reachable) if reachable else None
            elif op in (12, 13, 14):
                targets = (*row[1], row[2]) if op == 14 else (row[1],)
                for depth in targets:
                    if depth >= len(labels):
                        raise ValueError('Definite assignment branch depth exceeds source labels')
                    labels[-1-depth].append(assigned.copy())
                if op != 13:
                    assigned = None
            elif op == 15:
                exits.append(assigned)
                assigned = None
            elif op == 0:
                assigned = None
        return assigned

    exits.append(walk(nodes, set(), [exits]))
    return exits
