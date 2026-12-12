"""Recover a typed catch whose handler sits at its protected call.

Emscripten without native exception handling compiles `try { F(a); } catch (T) { ... }` to an
`invoke_*` import that calls F through the table and records a thrown exception in a global,
followed by a test of that global and a landing pad. The IL2CPP pad catches its one C++ wrapper
type, tests the managed class of the wrapped object and rethrows when it is not assignable.

Only the complete pad below is rewritten; any other use of the exception imports is refused, so a
method is never emitted with a protected call that lost its handler.

    THREW = 0; r = invoke(slot, args...); t = THREW; THREW = 0
    if (t == 1) {
        exc = find_matching_catch(WRAPPER); if (getTempRet0() != typeid(WRAPPER)) -> resume
        w = begin_catch(exc)
        k = invoke(catch-class, usage);          threw -> cleanup
        a = invoke(class-assignable, k, w->ex->klass); threw -> cleanup
        if (!a) -> rethrow
        push active exception; end_catch(); <handler, with one pop of the active exception>
    }

The rewrite keeps the call as an ordinary indirect call inside the first arm of a marked `if`, and
the handler as its second arm; the lowering prints the marked `if` as `try`/`catch (T)`.
"""

from .wasm_record_structures import tree

EXCEPTION_REGION = 0x105
CAUGHT_EXCEPTION = 0x10C
_LETTERS = {'v': None, 'i': 0x7F, 'j': 0x7E, 'f': 0x7D, 'd': 0x7C}
_PUSH = (0x20, 0x41, 0x42, 0x43, 0x44)


def invoke_signature(letters):
    """The WASM types of the function an `invoke_<letters>` import calls: result letter, then parameters."""
    if not letters or any(c not in _LETTERS for c in letters) or 'v' in letters[1:]:
        raise ValueError('Invalid invoke signature letters')
    return dict(params=[_LETTERS[c] for c in letters[1:]], results=[] if letters[0] == 'v' else [_LETTERS[letters[0]]])


def invoke_import_abi(letters):
    """The import's own ABI: the table slot first, and each 64-bit value passed to JavaScript as two i32."""
    target = invoke_signature(letters)
    params = [0x7F]
    for kind in target['params']:
        params.extend([0x7F, 0x7F] if kind == 0x7E else [kind])
    return dict(params=params, results=[0x7F if kind == 0x7E else kind for kind in target['results']])


def flatten(nodes):
    out = []
    for row in nodes:
        if row[0] in (0x02, 0x03, 0x04):
            out.append((row[0],))
            out.extend(flatten(row[1]))
            if row[0] == 0x04 and row[2]:
                out.append((0x05,))
                out.extend(flatten(row[2]))
            out.append((0x0B,))
        else:
            out.append(row)
    return out


def _prune(rows):
    """Drop rows no path reaches and blocks no branch targets. Returns rows, falls through, outer targets."""
    out, targets, live = [], set(), True
    for row in rows:
        if not live:
            break
        op = row[0]
        if op in (0x02, 0x03):
            body, falls, inner = _prune(row[1])
            targets |= {d - 1 for d in inner if d > 0}
            if op == 0x02 and 0 not in inner:
                out.extend(_shift(body, 0))
                live = falls
            else:
                out.append((op, body, []))
                live = falls or (op == 0x02 and 0 in inner)
        elif op == 0x04:
            yes, falls_yes, inner_yes = _prune(row[1])
            no, falls_no, inner_no = _prune(row[2])
            inner = inner_yes | inner_no
            targets |= {d - 1 for d in inner if d > 0}
            out.append((0x04, yes, no))
            live = falls_yes or falls_no or 0 in inner
        else:
            out.append(row)
            if op == 0x0C:
                targets.add(row[1])
                live = False
            elif op == 0x0D:
                targets.add(row[1])
            elif op == 0x0E:
                targets.update(row[1])
                targets.add(row[2])
                live = False
            elif op in (0x0F, 0x00):
                live = False
    return out, live, targets


def _shift(rows, level):
    """Rows of a removed block: every branch past that block now crosses one label fewer."""
    out = []
    for row in rows:
        op = row[0]
        if op in (0x02, 0x03, 0x04):
            out.append((op, _shift(row[1], level + 1), _shift(row[2], level + 1)))
        elif op in (0x0C, 0x0D):
            out.append((op, row[1] - 1 if row[1] > level else row[1]))
        elif op == 0x0E:
            out.append((op, tuple(d - 1 if d > level else d for d in row[1]), row[2] - 1 if row[2] > level else row[2]))
        else:
            out.append(row)
    return out


class _Cursor:
    def __init__(self, rows):
        self.rows, self.at = rows, 0

    def take(self, *expected):
        got = self.rows[self.at:self.at + len(expected)]
        if list(got) != list(expected):
            raise LookupError
        self.at += len(expected)

    def local(self, op=0x21):
        row = self.rows[self.at:self.at + 1]
        if not row or row[0][0] != op:
            raise LookupError
        self.at += 1
        return row[0][1]

    def branch(self):
        row = self.rows[self.at:self.at + 1]
        if not row or row[0][0] != 0x0D:
            raise LookupError
        self.at += 1
        return row[0][1]


def _region(seq, start, binding):
    """Match one protected call beginning at seq[start]; return its parts or None."""
    threw, wrapper, roles = binding['threw'], binding['wrapper'], binding['roles']
    clear = [(0x41, threw), (0x41, 0), (0x36, 2, 0)]
    call = lambda role: next((0x10, i) for i, r in roles.items() if r == role)
    try:
        c = _Cursor(seq)
        c.at = start
        c.take(*clear)
        if c.rows[c.at][0] != 0x41:
            return None
        slot = c.rows[c.at][1]
        c.at += 1
        arguments = []
        while c.at < len(seq) and seq[c.at][0] in _PUSH:
            arguments.append(seq[c.at])
            c.at += 1
        invoke = seq[c.at]
        signature = binding['invokes'].get(invoke[1]) if invoke[0] == 0x10 else None
        if signature is None or len(arguments) != len(signature['params']):
            return None
        c.at += 1
        result = c.local() if signature['results'] else None
        c.take((0x41, threw), (0x28, 2, 0))
        flag = c.local()
        c.take(*clear)
        # The test may sit inside blocks opened only to give the pad its exits.
        chain, inner, at = [], seq, c.at
        while at < len(inner) and inner[at][0] == 0x02:
            chain.append((inner, at))
            inner, at = inner[at][1], 0
        if (not chain or inner[at:at + 3] != [(0x20, flag), (0x41, 1), (0x46,)] or len(inner) < at + 4
                or inner[at + 3][0] != 0x04 or inner[at + 3][2]):
            return None
        pad = _Cursor(inner[at + 3][1])
        pad.take((0x41, wrapper), call('find-matching-catch'))
        exception = pad.local()
        pad.take(call('temp-ret'), (0x41, wrapper), call('type-id'), (0x47,))
        resume = pad.branch()
        pad.take((0x20, exception), call('begin-catch'))
        caught = pad.local()

        def helper(kind, *operands):
            pad.take(*clear)
            row = pad.rows[pad.at]
            if row[0] != 0x41 or binding['helper'](row[1]) != kind:
                raise LookupError
            pad.at += 1
            pad.take(*operands)
            inv = pad.rows[pad.at]
            if inv[0] != 0x10 or binding['invokes'].get(inv[1]) != dict(params=[0x7F] * len(operands), results=[0x7F]):
                raise LookupError
            pad.at += 1
            value = pad.local()
            pad.take((0x41, threw), (0x28, 2, 0))
            failed = pad.local()
            pad.take(*clear, (0x20, failed), (0x41, 1), (0x46,))
            return value, pad.branch()

        usage_row = pad.rows[pad.at + 4]
        if usage_row[0] != 0x41:
            return None
        klass, cleanup = helper('catch-class', usage_row)
        pad.take((0x20, caught), (0x28, 2, 0), (0x28, 2, 0))
        thrown_class = pad.local()
        assignable, cleanup_again = helper('class-assignable', (0x20, klass), (0x20, thrown_class))
        pad.take((0x20, assignable), (0x45,))
        rethrow = pad.branch()
        stack = pad.local(0x20)
        pad.take((0x28, 2, 4))
        count = pad.local()
        pad.take((0x20, stack), (0x20, count), (0x41, 2), (0x74,), (0x6A,), (0x20, caught), (0x28, 2, 0), (0x36, 2, 0),
                 (0x20, stack), (0x20, count), (0x41, 1), (0x6A,), (0x36, 2, 4), call('end-catch'))
    except (LookupError, IndexError, StopIteration):
        return None
    handler = pad.rows[pad.at:]
    pop = [(0x20, stack), (0x20, stack), (0x28, 2, 4), (0x41, 1), (0x6B,), (0x36, 2, 4)]
    found = [i for i in range(len(handler)) if handler[i:i + len(pop)] == pop]
    if len(found) != 1 or cleanup != cleanup_again:
        return None
    handler = handler[:found[0]] + handler[found[0] + len(pop):]
    # The handler starts from the state before the call: it may not read what the call or the pad wrote.
    written = {result, exception, caught, klass, thrown_class, assignable, count, flag} - {None}
    if not _independent(handler, written, stack):
        return None
    depth = len(chain)

    def continuation(d):
        # A branch of depth d inside the pad leaves d of the enclosing blocks, innermost first.
        if not 1 <= d <= depth:
            raise LookupError
        rows, index = chain[depth - d]
        return rows[index + 1:]

    try:
        tails = continuation(rethrow), continuation(cleanup), continuation(resume)
        if (tails[0][:2] != [(0x41, 4), call('allocate-exception')] or tails[1][:1] != [call('find-cleanup')]
                or tails[2][:3] != [(0x20, exception), call('resume'), (0x00,)]):
            return None
    except (LookupError, StopIteration):
        return None
    return dict(start=start, chain=chain, inner=inner, at=at, slot=slot, arguments=arguments, signature=signature,
                result=result, usage=usage_row[1], handler=handler)


def _independent(rows, written, stack):
    """No read of a local the call or the pad wrote before the handler writes it; no use of the exception stack."""
    assigned = set()

    def walk(items, top):
        for row in items:
            op = row[0]
            if op in (0x02, 0x03, 0x04):
                if not walk(row[1], False) or not walk(row[2], False):
                    return False
            elif op in (0x20, 0x21, 0x22) and row[1] == stack:
                return False
            elif op == 0x20 and row[1] in written and row[1] not in assigned:
                return False
            elif op in (0x21, 0x22) and top:
                assigned.add(row[1])
        return True

    return walk(rows, True)


def rewrite(code, binding, regions):
    """Return code with every recognised region rewritten, or raise when an exception import remains."""
    used = {r[1] for r in code if r[0] == 0x10} & (set(binding['roles']) | set(binding['invokes']))
    if not used:
        return code
    nodes = tree(code)
    if flatten(nodes) + [(0x0B,)] != list(code):
        raise ValueError('Exception region rewrite cannot rebuild the source instruction order')

    def visit(seq):
        index = 0
        while index < len(seq):
            row = seq[index]
            found = _region(seq, index, binding) if row == (0x41, binding['threw']) else None
            if found:
                type_index = binding['type_index'](found['signature'])
                if type_index is None:
                    raise ValueError('Exception region call type is absent from the source module')
                protected = found['arguments'] + [(0x41, found['slot']), (0x11, type_index, 0)]
                if found['result'] is not None:
                    protected.append((0x21, found['result']))
                marker = (EXCEPTION_REGION, len(regions))
                regions.append(dict(usageAddress=found['usage'], tableSlot=found['slot']))
                inner, at = found['inner'], found['at']
                visit(found['handler'])
                inner[at:at + 4] = [marker, (0x04, protected, found['handler'])]
                outer, opened = found['chain'][0]
                del outer[found['start']:opened]
                index = found['start']
                continue
            if row[0] in (0x02, 0x03, 0x04):
                visit(row[1])
                visit(row[2])
            index += 1

    visit(nodes)
    nodes, _, _ = _prune(nodes)
    out = flatten(nodes) + [(0x0B,)]
    remaining = {r[1] for r in out if r[0] == 0x10} & (set(binding['roles']) | set(binding['invokes']))
    if remaining or any(r == (0x41, binding['threw']) for r in out):
        raise ValueError('Exception handling shape is not recovered')
    return out
