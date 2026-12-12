"""Lower reads from a finite choice of managed locations at the original load."""

import json
from dataclasses import dataclass, replace

from .wasm_state_ir_values import Value


UNPROVED_MERGE = 'Object IR symbolic local crosses an unproved merge'
UNPROVED_SELECT = 'Object IR symbolic select requires exact location proof'
LOADS = frozenset(range(0x28, 0x36))
LOCATION_STORES = frozenset((*range(0x36, 0x3c), 0x3e))
NARROW_I64 = {0x30: 0x2c, 0x31: 0x2d, 0x32: 0x2e, 0x33: 0x2f, 0x34: 0x28, 0x35: 0x28}
READ_TYPE = ('identity', 'storage', 'type', 'typeDefinitionIndex', 'genericDefinitionIndex',
             'genericArguments', 'delegateContract')
MAX_SELECT_ARMS = 16


class RetryMergedLocation(ValueError):
    def __init__(self, web, receiver=None):
        super().__init__(UNPROVED_MERGE)
        self.web = web
        self.receiver = receiver


@dataclass(frozen=True)
class LoopLocations:
    # None marks a discovery pass whose output must never be returned.
    roots: dict[tuple[str, int], Value] | None = None


def local_consumers(nodes, web, opcodes, *, minimum_writes=2, accepts=None):
    """Prove all value uses are immediate consumers with the given opcodes."""
    reads, writes = web['reads'], web['writes']
    if 'entry' in web['defs'] or web.get('sharedZeros') or len(writes) < minimum_writes or not reads:
        return False
    work = [nodes]
    found_reads, found_writes = set(), set()
    while work:
        rows = work.pop()
        for index, row in enumerate(rows):
            site = id(row)
            if site in reads and (accepts(rows, index) if accepts else
                                  index + 1 < len(rows) and rows[index + 1][0] in opcodes):
                found_reads.add(site)
            if site in writes and row[0] == 0x21:
                found_writes.add(site)
            if row[0] in (0x02, 0x03, 0x04):
                work.extend(row[1:3])
            elif row[0] == 0x100:
                work.extend(row[1])
    return found_reads == reads.keys() and found_writes == writes.keys()


def location_consumer(nodes, index, *, write=False):
    """Find the access consuming an address pushed at index."""
    tail = nodes[index + 1:index + 4]
    if tail and tail[0][0] in LOADS:
        return tail[0], 1
    if len(tail) == 3 and tail[0][0] == 0x41 and 0 <= tail[0][1] < 1 << 31 and tail[1] == (0x6a,):
        op, align, offset = tail[2] if tail[2][0] in LOADS else (None, None, None)
        if op is not None and offset + tail[0][1] < 1 << 32:
            return (op, align, offset + tail[0][1]), 3
    if write:
        # Permit a constant displacement followed by ordinary stack producers
        # of the store value. They must never consume the selected address.
        start, displacement = index + 1, 0
        if len(tail) >= 2 and tail[0][0] == 0x41 and 0 <= tail[0][1] < 1 << 31 and tail[1] == (0x6a,):
            start, displacement = start + 2, tail[0][1]
        depth = 0
        for row in nodes[start:start + 24]:
            op = row[0]
            if op in LOCATION_STORES and depth == 1 and displacement + row[2] < 1 << 32:
                return (op, row[1], displacement + row[2]), start - index - 1
            if op in (0x20, 0x41, 0x42, 0x43, 0x44):
                depth += 1
            elif op in (*LOADS, 0xa7, 0xac, 0xad, 0xbc, 0xbe) and depth >= 1:
                continue
            elif (op in (0x6a, 0x6b, 0x71, 0x72, 0x74, 0x76, 0x83, 0x84, 0x86, 0x88)
                  or 0x92 <= op <= 0x98 or 0xa0 <= op <= 0xa6) and depth >= 2:
                depth -= 1
            elif op == 0x1b and depth >= 3:
                depth -= 2
            else:
                break
    return None, 0


def location_consumers(nodes, web, *, minimum_writes=2):
    return local_consumers(nodes, web, LOADS, minimum_writes=minimum_writes,
                           accepts=lambda rows, index: (len(web['reads'][id(rows[index])]) == 1
                                                        or location_consumer(rows, index, write=True)[0] is not None
                                                        or location_transfer(rows, index) is not None
                                                        or feeds_later_select(rows, index)))


def location_transfer(nodes, index):
    tail = nodes[index + 1:index + 4]
    if tail and tail[0][0] == 0x21:
        return tail[0], 0, 0
    if (len(tail) == 3 and tail[0][0] == 0x41 and 0 <= tail[0][1] < 1 << 31
            and tail[1] == (0x6a,) and tail[2][0] == 0x21):
        return tail[2], tail[0][1], 2
    return None


def guarded_reference_address(lower, nodes, index):
    """Check a structured fallthrough guard on the local used by this add."""
    tail = nodes[index - 2:index + 2] if index >= 2 else ()
    if (len(tail) != 4 or tail[0][0] != 0x20 or tail[1][0] != 0x41 or tail[2] != (0x6a,)
            or tail[3][0] != 0x21 or lower.def_web.get(id(tail[3])) not in lower.merged_location_webs):
        return False
    local = tail[0][1]
    target = tail[0]
    read = (0x20, local)

    def writes(rows):
        return any(row[:2] in ((0x21, local), (0x22, local))
                   or row[0] in (2, 3, 4) and (writes(row[1]) or writes(row[2]))
                   or row[0] == 0x100 and any(writes(case) for case in row[1])
                   for row in rows)

    def find(rows, checked):
        for i, row in enumerate(rows):
            if row is target:
                return checked
            if row[:2] in ((0x21, local), (0x22, local)):
                checked = False
            elif row[0] == 0x0d and i >= 2 and rows[i - 2:i] == [read, (0x45,)]:
                # The null edge leaves this sequence (including a loop back edge).
                checked = True
            elif row[0] in (2, 3, 4):
                overwrites = writes(row[1]) or writes(row[2])
                entry = checked and (row[0] != 3 or not overwrites)
                for arm, child in enumerate(row[1:3]):
                    guarded_arm = row[0] == 4 and arm == 0 and i and rows[i - 1] == read
                    result = find(child, entry or guarded_arm)
                    if result is not None:
                        return result
                checked &= not overwrites
            elif row[0] == 0x100:
                checked &= not any(writes(case) for case in row[1])
        return None

    return find(lower.nodes, False) is True


def transfer_location(lower, web, arms, transfer):
    row, displacement, consumed = transfer
    destination = lower.def_web[id(row)]
    if (destination == web or len(arms) > MAX_SELECT_ARMS
            or not location_consumers(lower.nodes, lower.webs[destination], minimum_writes=1)):
        raise ValueError(UNPROVED_MERGE)
    if destination not in lower.merged_location_webs:
        raise RetryMergedLocation(destination)
    moved = []
    for test, address in arms:
        if displacement:
            kind = location_kind(lower, address)
            if kind == 'frame' and address.constant + displacement < lower.frame['size']:
                address = replace(address, constant=address.constant + displacement)
            elif kind in ('instance', 'static') and (address.interior or 0) + displacement < 1 << 32:
                address = replace(address, interior=(address.interior or 0) + displacement)
            else:
                raise ValueError(UNPROVED_MERGE)
        moved.append((test, address))
    lower.evidence.append(dict(instruction=lower.ordinal, kind='transferred-location-choice',
                               displacement=displacement, locations=len(moved)))
    return Value('', 'selected-location', 'pointer', location_arms=tuple(moved)), consumed


ZERO_TESTS = (0x04, 0x0d, 0x1b, 0x45)


def local_zero_test(nodes, index):
    tail = nodes[index + 1:index + 4]
    if not tail:
        return False
    if tail[0][0] in ZERO_TESTS:
        return True
    if (len(tail) >= 2 and tail[0] == (0x41, 0) and tail[1][0] in (0x46, 0x47)
            or index and nodes[index - 1] == (0x41, 0) and tail[0][0] in (0x46, 0x47)):
        return True
    if len(tail) >= 2 and tail[0][0] == 0x72:
        return tail[1][0] in ZERO_TESTS
    if len(tail) == 3 and tail[0][0] in (0x20, 0x41) and tail[1][0] == 0x72:
        return tail[2][0] in ZERO_TESTS
    return False


def identical_metadata(reaching):
    if not reaching or reaching[0] is None:
        return None
    first = reaching[0]
    # A resolved metadata operand has no managed runtime value to merge.
    # Include the complete MethodSpec and receiver context in the equality.
    if (first.storage == 'metadata' and first.identity in ('method-info', 'type-info')
            and first.constant is not None and not first.rgctx and not first.virtual_receiver
            and all(value == first for value in reaching[1:])):
        return first
    return None


def location_kind(lower, value):
    if value.storage == 'i32' and value.constant is not None:
        if any(item['address'] == value.constant and item['usage']['kind'] == 'string-literal'
               for item in lower.initialized):
            return 'literal'
    if (value.storage != 'pointer' or value.allocation is not None or value.element is not None
            or value.parameter_location is not None or value.value_parameter is not None):
        return None
    if value.identity == 'static-fields' and value.members and value.type:
        return 'static'
    if value.identity == 'frame' and value.constant is not None:
        return 'frame'
    if value.interior is not None and value.type and (value.source_type_index is not None
            or value.generic_definition is not None and value.generic_arguments):
        return 'instance'
    return None


def location_root(lower, value):
    if (value.location_arms or location_kind(lower, value) != 'instance'
            or value.rgctx or value.virtual_receiver or value.dispatch or value.boxed_value):
        return None
    # Only reads use this join. The capture stores the already-evaluated root;
    # the layout and fixed offset are checked again at every assignment.
    return Value('', value.identity, 'pointer', value.members, root=value.root, type=value.type,
                 source_type_index=value.source_type_index, interior=value.interior,
                 generic_definition=value.generic_definition, generic_arguments=value.generic_arguments)


def loop_location_root(lower, web, reaching):
    # A definition below a loop consumer has no Value on the first pass.
    # Replay can declare a managed root based on the known definitions, but
    # may return only after every write has checked the proposed location.
    if None not in reaching or not local_consumers(
            lower.nodes, lower.webs[web], LOADS,
            accepts=lambda rows, index: (location_consumer(rows, index)[0] is not None)):
        return None
    roots = [location_root(lower, value) for value in reaching if value is not None]
    if roots and all(root is not None for root in roots):
        if all(root == roots[0] for root in roots):
            return roots[0]
        if len(lower.webs[web]['writes']) <= MAX_SELECT_ARMS:
            return LoopLocations()
    return None


def root_name(lower, web):
    return 'greaLocationReceiver' + str(lower.web_numbers[web])


def loop_capture(lower, web, origin, root):
    name = 'greaLoopLocationRoot' + str(origin[1])
    selector = 'greaLoopLocation' + str(lower.web_numbers[web])
    lower.alias_declarations[selector] = 'int'
    lower.variables[name] = dict(type=root.type, storage='reference', name=name, initial='default')
    return selector, replace(root, text=name)


def remember_loop_location(lower, web, origin, value, out, plan):
    root = location_root(lower, value)
    if root is None or (plan.roots is not None and root != plan.roots.get(origin)):
        raise ValueError(UNPROVED_MERGE)
    selector, capture = loop_capture(lower, web, origin, root)
    out.append(capture.text + ' = ' + value.text + ';')
    out.append(selector + ' = ' + str(origin[1]) + ';')
    lower.remember_definition(web, origin, root)


def remember_local(lower, web, origin, value, out):
    receiver = lower.merged_location_webs.get(web)
    if isinstance(receiver, LoopLocations):
        remember_loop_location(lower, web, origin, value, out, receiver)
        return
    if receiver is not None:
        if location_root(lower, value) != receiver:
            if len(lower.webs[web]['writes']) <= MAX_SELECT_ARMS:
                raise RetryMergedLocation(web, LoopLocations())
            raise ValueError(UNPROVED_MERGE)
        name = root_name(lower, web)
        lower.alias_declarations[name] = receiver.type
        out.append(name + ' = ' + value.text + ';')
        lower.remember_definition(web, origin, receiver)
        return
    selector = 'greaLocation' + str(lower.web_numbers[web])
    lower.alias_declarations[selector] = 'int'
    choices = value.location_arms or (('', value),)
    captured, tags = [], []
    for arm, (test, address) in enumerate(choices):
        kind = location_kind(lower, address)
        if kind is None:
            raise ValueError(UNPROVED_MERGE)
        tag = str(4 * origin[1] + arm) if arm < 4 else str(-MAX_SELECT_ARMS * origin[1] - arm)
        if kind == 'instance' and address.text != 'this':
            # The address still refers to the original object if the source
            # local is overwritten. Read the capture only under its own tag.
            name = 'greaLocationRoot' + tag.replace('-', 'Extra')
            lower.variables[name] = dict(type=address.type, storage='reference', name=name, initial='default')
            out.append(name + ' = ' + address.text + ';')
            address = replace(address, text=name)
        if kind == 'frame':
            # A fact at the address assignment is valid only under this tag.
            # Initialized bytes of the private frame remain initialized.
            address = replace(address, location_frame_writes=frozenset(lower.frame_written))
        captured.append((selector + ' == ' + tag, address))
        tags.append((test, tag))
    out.append(selector + ' = ' + choose(tags) + ';')
    lower.remember_definition(web, origin, replace(value, location_arms=tuple(captured)))


def local_arms(lower, web, origins, written=()):
    receiver = lower.merged_location_webs.get(web)
    if isinstance(receiver, LoopLocations):
        arms = []
        for origin in sorted(origins):
            root = (lower.definition_values.get((web, origin)) if receiver.roots is None
                    else receiver.roots.get(origin))
            if root is None and receiver.roots is None:
                continue
            if root is None:
                raise ValueError(UNPROVED_MERGE)
            selector, capture = loop_capture(lower, web, origin, root)
            arms.append((selector + ' == ' + str(origin[1]), capture))
        if not arms:
            raise ValueError(UNPROVED_MERGE)
        return tuple(arms)
    if receiver is not None:
        return (('', replace(receiver, text=root_name(lower, web))),)
    arms = []
    for origin in sorted(origins):
        value = lower.definition_values.get((web, origin))
        if value is None or not value.location_arms:
            raise ValueError(UNPROVED_MERGE)
        for test, address in value.location_arms:
            if written and location_kind(lower, address) == 'frame':
                address = replace(address, location_frame_writes=address.location_frame_writes |
                                  {address.constant + offset for offset in written})
            arms.append((test, address))
    return tuple(arms)


def verify_location_roots(lower):
    for web, receiver in lower.merged_location_webs.items():
        if receiver is None:
            continue
        actual = {origin: lower.definition_values.get((web, origin))
                  for origin in lower.webs[web]['writes'].values()}
        if isinstance(receiver, LoopLocations):
            if any(root is None for root in actual.values()):
                raise ValueError(UNPROVED_MERGE)
            if receiver.roots is None:
                raise RetryMergedLocation(web, LoopLocations(actual))
            if actual == receiver.roots:
                continue
        elif all(root == receiver for root in actual.values()):
            continue
        raise ValueError(UNPROVED_MERGE)


def load_frame_location(lower, value, op, align, displacement, reason):
    offset = value.constant + displacement
    slot = lower.frame_slots.get(offset)
    writes = lower.frame_written
    lower.frame_written = writes | value.location_frame_writes
    try:
        if slot is not None:
            if not lower.typed_frame_cell_written(offset, slot):
                raise ValueError(reason)
            desc, _, expression = lower.field(value, displacement, op, align, value_load=True)
            return desc, expression
        if op == 0x28 and align == 2 and offset in lower.frame_written:
            return dict(identity='uint', storage='uint', type='uint'), lower.read_bits(value, displacement)
        if op == 0x2a and align == 2 and offset in lower.frame_written:
            desc, _, expression = lower.field(value, displacement, op, align, value_load=True)
            return desc, expression
        if (op == 0x29 and align in (2, 3) and offset % (1 << align) == 0
                and {offset, offset + 4} <= lower.frame_written):
            lo, hi = (lower.read_bits(value, displacement + delta) for delta in (0, 4))
            return dict(identity='i64', storage='i64', type='ulong'), '((ulong)(' + lo + ') | ((ulong)(' + hi + ') << 32))'
        raise ValueError(reason)
    finally:
        lower.frame_written = writes


def load_location(lower, value, load, reason):
    op, align, displacement = load
    kind = location_kind(lower, value)
    if kind == 'literal' and load == (0x28, 2, 0):
        text = next(item['usage']['text'] for item in lower.initialized
                    if item['address'] == value.constant and item['usage']['kind'] == 'string-literal')
        return dict(identity='string', storage='reference', type='string'), json.dumps(text, ensure_ascii=True)
    if kind == 'frame':
        desc, expression = load_frame_location(lower, value, NARROW_I64.get(op, op), align, displacement, reason)
    elif kind == 'instance':
        base, offset = replace(value, interior=None, storage='reference'), value.interior + displacement
    elif kind == 'static':
        base, offset = replace(value, interior=None), (value.interior or 0) + displacement
    else:
        raise ValueError(reason)
    if kind != 'frame':
        desc, _, expression = lower.field(base, offset, NARROW_I64.get(op, op), align, value_load=True)
    if op in NARROW_I64:
        if op in (0x34, 0x35) and desc['storage'] not in ('int', 'uint'):
            raise ValueError(reason)
        extension = {0x34: '(long)(int)', 0x35: '(uint)'}.get(op, '(long)')
        desc = dict(identity='i64', storage='i64', type='ulong')
        expression = 'unchecked((ulong)' + extension + '(' + expression + '))'
    return desc, expression


def choose(arms):
    expression = arms[-1][1]
    for test, text in reversed(arms[:-1]):
        expression = '(' + test + ' ? ' + text + ' : ' + expression + ')'
    return expression


def read_choice(lower, arms, load, out, *, reason):
    kinds = {location_kind(lower, value) for _, value in arms}
    if 'literal' in kinds and any(location_kind(lower, value) == 'instance' and value.text != 'this'
                                  and not value.location_guarded
                                  for _, value in arms):
        raise ValueError(reason)
    locations = [(test, *load_location(lower, value, load, reason)) for test, value in arms]
    first = locations[0][1]
    if not first.get('type') or first['storage'] not in lower.integral_storage + (
            'i64', 'bool', 'long', 'ulong', 'float', 'double', 'reference'):
        raise ValueError(reason)
    if any(any(desc.get(key) != first.get(key) for key in READ_TYPE) for _, desc, _ in locations[1:]):
        # The field checks have already proved the width and any extension.
        # Only WebAssembly numerics can discard the managed field identity.
        if load[0] in (0x28, 0x2c, 0x2d, 0x2e, 0x2f) and all(
                desc['storage'] in lower.integral_storage + ('bool',) for _, desc, _ in locations):
            first = dict(identity='i32', storage='i32', type='int')
            locations = [(test, first, lower.integer(Value(text, desc['identity'], desc['storage'])))
                         for test, desc, text in locations]
        elif load[0] in (0x29, *NARROW_I64) and all(
                desc['storage'] in ('i64', 'long', 'ulong') for _, desc, _ in locations):
            first = dict(identity='i64', storage='i64', type='ulong')
            locations = [(test, first, lower.wide(Value(text, desc['identity'], desc['storage'])))
                         for test, desc, text in locations]
        else:
            raise ValueError(reason)
    expression = choose([(test, text) for test, _, text in locations])
    temp = 'greaStateValue' + str(lower.ordinal)
    out.append('var ' + temp + ' = ' + expression + ';')
    lower.evidence.append(dict(instruction=lower.ordinal, opcode=load[0], displacement=load[2],
                               kind='merged-location-read' if reason == UNPROVED_MERGE else 'selected-location-read',
                               locations=len(arms)))
    return Value(temp, first['identity'], first['storage'], first.get('members'), root=-4, type=first['type'],
                 source_type_index=first.get('typeDefinitionIndex'), generic_definition=first.get('genericDefinitionIndex'),
                 generic_arguments=first.get('genericArguments'), delegate=first.get('delegateContract'),
                 reference_key=lower.ordinal)


def write_choice(lower, arms, store, value, out):
    op, align, displacement = store
    statements = []
    all_frame = all(location_kind(lower, address) == 'frame' for _, address in arms)
    frame_words = {0x36: (0,), 0x38: (0,)}.get(op)
    bits = None
    if all_frame and op in (0x37, 0x3e):
        frame_words = (0, 4) if op == 0x37 else (0,)
        bits = 'greaSelectedBits' + str(lower.ordinal)
        statements.append('ulong ' + bits + ' = ' + lower.wide(value) + ';')
    for i, (test, address) in enumerate(arms):
        kind = location_kind(lower, address)
        if kind == 'instance':
            receiver = replace(address, interior=None, storage='reference')
            desc, _, dest = lower.field(receiver, address.interior + displacement, op, align, store=True)
            statement = lower.store_statement(desc, dest, lower.cast(value, desc))
        elif kind == 'frame' and frame_words is not None:
            offset = address.constant + displacement
            if align not in ((2, 3) if op == 0x37 else (2,)) or offset % (1 << align):
                raise ValueError(UNPROVED_MERGE)
            if lower.frame_records and lower.frame_records.touches(offset, 4 * len(frame_words)):
                raise ValueError(UNPROVED_MERGE)
            # Each arm owns its write. Do not strengthen the unconditional
            # assignment facts at the join with any branch-only write.
            writes = lower.frame_written
            lower.frame_written = writes.copy()
            try:
                if bits is not None:
                    statement = ' '.join(lower.store_bits(address, displacement + lane,
                                                          '(' + bits + ' >> 32)' if lane else bits)
                                         for lane in frame_words)
                else:
                    desc, _, dest = lower.raw_frame_word(offset, store=True, floating=op == 0x38)
                    statement = lower.store_statement(desc, dest, lower.cast(value, desc))
            finally:
                lower.frame_written = writes
        else:
            raise ValueError(UNPROVED_MERGE)
        if len(arms) == 1:
            statements.append(statement)
        elif i == len(arms) - 1:
            statements.append('else { ' + statement + ' }')
        else:
            statements.append(('else ' if i else '') + 'if (' + test + ') { ' + statement + ' }')
    out.extend(statements)
    lower.evidence.append(dict(instruction=lower.ordinal, opcode=op, displacement=displacement,
                               kind='merged-location-write', locations=len(arms)))
    return {displacement + lane for lane in frame_words} if all_frame and frame_words else set()


def feeds_later_select(nodes, index):
    # Track the result under address and condition producers. Any consumer
    # other than a subsequent select of this address ends the proof.
    above = 0
    for row in nodes[index + 1:index + 24]:
        op = row[0]
        if op in (0x20, 0x41):
            above += 1
        elif op in (*LOADS, 0x45) and above >= 1:
            continue
        elif op in (0x6a, *range(0x46, 0x50)) and above >= 2:
            above -= 1
        elif op == 0x1b:
            if above in (1, 2):
                return True
            if above < 3:
                return False
            above -= 2
        else:
            return False
    return False


def select_method_info(lower, yes, no, condition, nodes, index, out):
    tail = nodes[index + 1:index + 4]
    direct = len(tail) >= 2 and tail[1][0] == 0x10
    indirect = (len(tail) == 3 and tail[1][0] == 0x41 and tail[2][0] == 0x11
                and tail[2][2] == 0)
    if (not (direct or indirect) or tail[0] != (0x41, 0)
            or any(value.identity != 'method-info' or value.storage != 'metadata'
                   or value.constant is None or value.method_usage is not None
                   or value.virtual_receiver is not None for value in (yes, no))):
        return None
    selector = 'greaMethodChoice' + str(lower.ordinal)
    out.append('int ' + selector + ' = (' + condition + ') ? 1 : 0;')
    return Value(selector, 'selected-method-info', 'metadata',
                 method_choices=((1, yes.constant), (0, no.constant)))


def integral_receiver_call(lower, nodes, index):
    tail = nodes[index + 1:index + 3]
    if len(tail) != 2 or tail[0] != (0x41, 0) or tail[1][0] != 0x10:
        return False
    key = ('direct', tail[1][1], 0)
    target = lower.calls(key) if callable(lower.calls) else lower.calls.get(key)
    return integral_receiver_type(target) is not None


def integral_receiver_type(target):
    if target and not (target.get('static') or target.get('parameters') or target.get('callAdapter')
                       or target.get('invoker') or target.get('constructor') or target.get('genericSpecification')):
        word = target.get('integralReceiverRead')
        if word in ('int', 'uint') and target.get('methodInfoParameter', True):
            return word
    return None


def selected_integral_receiver(lower, arms, target):
    word = integral_receiver_type(target)
    if word is None:
        raise ValueError(UNPROVED_SELECT)
    values = []
    for test, address in arms:
        desc, text = load_location(lower, address, (0x28, 2, 0), UNPROVED_SELECT)
        if desc['storage'] not in lower.integral_storage:
            raise ValueError(UNPROVED_SELECT)
        values.append((test, 'unchecked((' + word + ')(' + text + '))'))
    lower.evidence.append(dict(instruction=lower.ordinal, kind='selected-integral-receiver',
                               metadataMethodIndex=target['metadataMethodIndex'], storage=word, locations=len(arms)))
    return choose(values)


def select_location(lower, yes, no, condition, nodes, index, out):
    following = nodes[index + 1] if index + 1 < len(nodes) else ()
    nested = feeds_later_select(nodes, index)
    saved = bool(lower.general and following and following[0] == 0x21)
    access, consumed = location_consumer(nodes, index, write=True)
    receiver_call = not (nested or saved or access) and integral_receiver_call(lower, nodes, index)
    if not nested and not saved and not access and not receiver_call:
        raise ValueError(UNPROVED_SELECT)
    if any(not value.location_arms and location_kind(lower, value) is None for value in (yes, no)):
        raise ValueError(UNPROVED_SELECT)
    if saved:
        web = lower.def_web[id(following)]
        if web not in lower.merged_location_webs:
            if location_consumers(lower.nodes, lower.webs[web], minimum_writes=1):
                raise RetryMergedLocation(web)
            raise ValueError(UNPROVED_SELECT)
        if (index >= 5 and location_kind(lower, yes) == 'instance' and location_kind(lower, no) == 'literal'):
            receiver, offset, add, fallback, test = nodes[index - 5:index]
            if (receiver[0] == 0x20 and test == receiver and offset == (0x41, yes.interior)
                    and add == (0x6a,) and fallback == (0x41, no.constant)):
                yes = replace(yes, location_guarded=True)
    # Snapshot the condition at its select even when the original pointer is
    # subsequently selected again. Neither select dereferences an address.
    flag = 'greaLocationCondition' + str(lower.ordinal)
    out.append('bool ' + flag + ' = ' + condition + ';')
    arms = []
    for test, value in ((flag, yes), ('!' + flag, no)):
        if value.location_arms:
            arms.extend((test + ' && ' + arm_test, arm) for arm_test, arm in value.location_arms)
        else:
            arms.append((test, value))
    if len(arms) > MAX_SELECT_ARMS:
        raise ValueError(UNPROVED_SELECT)
    if nested or saved or receiver_call:
        return Value('', 'selected-location', 'pointer', location_arms=tuple(arms)), 0
    if access[0] in LOADS:
        return read_choice(lower, arms, access, out, reason=UNPROVED_SELECT), consumed
    displacement = nodes[index + 1][1] if consumed else 0
    return Value('', 'selected-location', 'pointer', location_arms=tuple(arms),
                 location_displacement=displacement), consumed
