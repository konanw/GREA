"""Verify bounded native fills and copies of private WASM frame storage."""

from .wasm_record_structures import instructions, tree


def zero_wrapper(body):
    try:
        ops, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except ValueError:
        return None
    if (
        not locals_
        and len(ops) == 6
        and ops[:3] == [(0x20, 0), (0x41, 0), (0x20, 1)]
        and ops[3][0] == 0x10
        and ops[4:] == [(0x1A,), (0x0B,)]
    ):
        return ops[3][1]
    return None


def returns_first_argument(body):
    """Recognize a native helper whose only normal result is its unchanged first argument."""
    try:
        code, _ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except ValueError:
        return False
    get = (0x20,0)
    if code[-3:] != [get, (0x0f,), (0x0b,)] and code[-2:] != [get, (0x0b,)]:
        return False
    depth = 0
    for i, row in enumerate(code):
        op = row[0]
        if op in (2,3,4):
            depth += 1
        elif op == 0x0b:
            depth -= 1
        elif row in ((0x21,0),(0x22,0)) or op == 0x0f and code[i-1:i] != [get]:
            return False
        elif op in (0x0c,0x0d,0x0e):
            if max((*row[1], row[2]) if op == 0x0e else (row[1],)) >= depth:
                return False
    return True


def proves_fill(body, offset, size):
    return proves_transfer(body, offset + size, offset, None, size)


def proves_transfer(body, frame_size, dst, src, size, limit=1024):
    """Prove the result and every memory access for this original fixed-size call.

    Addresses are affine in the unknown frame base. All sixteen possible low
    nibbles are explored. Source bytes remain independent symbolic values.
    """
    if (
        not 0 < size <= limit
        or len(body) > 2048
        or not 0 <= dst <= frame_size - size
        or frame_size > 0xFFFFFFFF
        or src is not None
        and (not 0 <= src <= frame_size - size or abs(src - dst) < size)
    ):
        return False
    try:
        code, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
        nodes = tree(code)
        return all(_prove_base_cases(nodes, locals_, frame_size, dst, src, size, low)
                   for low in range(16))
    except (ValueError, IndexError, RecursionError):
        return False


def tiled_fields(slots, offset, size, instance_end):
    """The fields of an instance that exactly tile the byte range [offset, offset+size).

    `slots` maps a field offset to the fields stored there. The range has to start at a field and end
    at a field or at the end of the instance, and each offset inside may hold one field only: then every
    byte of the range belongs to one whole field or to the padding behind it."""
    end = offset + size
    if size <= 0 or offset not in slots or end > instance_end or end != instance_end and end not in slots:
        return None
    covered = []
    for at in sorted(a for a in slots if offset <= a < end):
        if len(slots[at]) != 1:
            return None
        covered.append((at, slots[at][0]))
    return covered


def proves_member_copy(body, dst, src, size):
    """Check an entire fixed-size copy between fields of independently placed objects.

    Reads must originate at the source and every store must reproduce the original
    byte at the same relative offset. This also preserves an exactly aliased field.
    """
    if not 0 < size <= 1024 or len(body) > 2048 or min(src, dst) < 0 or max(src, dst) + size > 0xffffffff:
        return False
    try:
        ops, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
        nodes = tree(ops)
        return all(_prove_base_cases(nodes, locals_, dst+size, dst, src, size, dst_low, src_low)
                   for dst_low in range(16) for src_low in range(16))
    except (ValueError, IndexError, RecursionError):
        return False


def disjoint_copy_delegate(body):
    """Return the callee of the equal/disjoint arms of a native overlap-safe copy.

    For nonwrapping ranges of n bytes (0 < n < 2**31), the unsigned comparison
    (src - (dst+n)) <= -2*n holds exactly when the ranges are disjoint.
    """
    try:
        ops, locals_ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
        nodes = tree(ops)
    except (ValueError, IndexError, RecursionError):
        return None
    if len(nodes)!=3 or nodes[0][0]!=2 or nodes[0][2] or nodes[1:]!=[(0x20,0),(0x0f,)]:
        return None
    rows=nodes[0][1]
    if len(rows)<18 or rows[7][0]!=0x21:
        return None
    end=rows[7][1]
    if not 3 <= end < 3+len(locals_) or locals_[end-3]!=0x7f:
        return None
    if rows[:17]!=[(0x20,0),(0x20,1),(0x46,),(0x0d,0),
                    (0x20,0),(0x20,2),(0x6a,),(0x21,end),(0x20,1),(0x20,end),(0x6b,),
                    (0x41,0),(0x20,2),(0x41,1),(0x74,),(0x6b,),(0x4d,)]:
        return None
    branch=rows[17]
    if branch[0]!=4 or branch[2]:
        return None
    arm=branch[1]
    if len(arm)==5 and arm[:3]==[(0x20,0),(0x20,1),(0x20,2)] and arm[3][0]==0x10 and arm[4]==(0x0f,):
        return arm[3][1]
    return None


class _SplitBase(Exception):
    """An unsigned branch partitions a fixed low nibble into two intervals."""


def _base_interval(low, extent):
    last = 0xFFFFFFFF - extent
    return low, last - (last - low) % 16


def _prove_base_cases(nodes, locals_, frame_size, dst, src, size, low, source_low=None):
    # Model independent source and destination bases as a product of ranges.
    # A comparison of the two bases has no affine proof in this domain.
    destination = _base_interval(low, frame_size)
    source = _base_interval(source_low, src + size) if source_low is not None else None
    pending = [(destination, source)]
    splits = 0
    while pending:
        intervals = pending.pop()
        try:
            if not _transfer_path(nodes, locals_, dst, src, size, low, source_low, intervals):
                return False
        except _SplitBase as branch:
            splits += 1
            if splits > 32:
                return False
            axis, left, right = branch.args
            if axis == 0:
                pending.extend(((left, intervals[1]), (right, intervals[1])))
            else:
                pending.extend(((intervals[0], left), (intervals[0], right)))
    return True


def _transfer_path(nodes, locals_, dst, src, size, low, source_low, intervals):
    mask = 0xFFFFFFFF

    # (coefficient, offset) is a 32-bit address expression. Other tags
    # distinguish a wide constant, known low bits, and copied data bytes.
    def num(n):
        return (0, n & mask)

    def signed(n):
        return n if n < 0x80000000 else n - 0x100000000

    def bits(v):
        a, b = v
        if a in ('bits', 'nonzero-xor'):
            return b
        if a == 'source':
            return (source_low + b) & 15
        if type(a) is not int:
            raise ValueError
        return (a * low + b) & 15

    def binary(op, x, y):
        a, b = x
        c, d = y
        if op in (0x6a, 0x6b) and 'source' in (a,c):
            if a=='source' and c==0:
                return a, (b+d if op==0x6a else b-d) & mask
            if a==0 and c=='source' and op==0x6a:
                return c, (b+d) & mask
            if a==c and op==0x6b:
                return num(b-d)
            raise ValueError
        if op in (0x6A, 0x6B) and type(a) is int and type(c) is int:
            n = a + c if op == 0x6A else a - c
            if n not in (-1, 0, 1):
                raise ValueError
            return n, (b + d if op == 0x6A else b - d) & mask
        if op == 0x71 and c == 0 and d < 16:
            return num(bits(x) & d)
        if op == 0x71 and c == 0 and mask ^ d < 16 and (type(a) is int or a=='source'):
            return a, (b - (bits(x) & (mask ^ d))) & mask
        if op == 0x73 and (a != 0 or c != 0):
            if a == c and a in (1, -1, 'source'):
                return ('nonzero-xor', bits(x) ^ bits(y)) if b != d else num(0)
            return "bits", bits(x) ^ bits(y)
        if op in (0x46, 0x47) and a == c and (type(a) is int or a=='source'):
            return num((b == d) if op == 0x46 else (b != d))
        axis = 0
        if op in (0x49,0x4b,0x4d,0x4f) and 'source' in (a,c):
            if 1 in (a,c):
                raise ValueError
            axis = 1
            a=1 if a=='source' else a
            c=1 if c=='source' else c
        if op in (0x49, 0x4B, 0x4D, 0x4F) and (a == 1 or c == 1):
            # The caller allocated a nonwrapping frame from an i32 stack pointer.
            # On its full range of possible bases each in-bounds address is
            # affine. The difference of the operands has both extrema at the ends.
            if a not in (0, 1) or c not in (0, 1):
                raise ValueError
            b = signed(b) if a else b
            d = signed(d) if c else d

            def compare(base):
                left, right = a * base + b, c * base + d
                return {0x49: left < right, 0x4B: left > right, 0x4D: left <= right, 0x4F: left >= right}[op]

            # Alignment branches already constrain the low four bits. Use the
            # extrema of those same bases, including for an independent source.
            first_base, last = intervals[axis]
            if (last < first_base or any(affine and not -first_base <= offset <= mask - last
                                      for affine, offset in ((a,b),(c,d)))):
                raise ValueError
            first = compare(first_base)
            if first != compare(last):
                # On a nonwrapping affine interval the comparison can change
                # truth value only once. Keep both sides, preserving alignment.
                left, right = 0, (last-first_base)//16
                while right-left > 1:
                    middle = (left+right)//2
                    if compare(first_base+16*middle) == first:
                        left = middle
                    else:
                        right = middle
                raise _SplitBase(axis, (first_base,first_base+16*left), (first_base+16*right,last))
            return num(first)
        elif a != 0 or c != 0:
            raise ValueError
        if op == 0x49:
            return num(b < d)
        if op == 0x4B:
            return num(b > d)
        if op == 0x4D:
            return num(b <= d)
        if op == 0x4F:
            return num(b >= d)
        if op == 0x48:
            return num(signed(b) < signed(d))
        if op == 0x6C:
            return num(b * d)
        if op == 0x71:
            return num(b & d)
        if op == 0x72:
            return num(b | d)
        if op == 0x73:
            return num(b ^ d)
        raise ValueError

    def address(value, immediate, origin=1):
        if value[0] != origin:
            raise ValueError
        return value[1] + immediate

    def condition():
        tag, value = stack.pop()
        if tag == 'nonzero-xor':
            return True
        if tag != 0:
            raise ValueError
        return value != 0

    def walk(rows):
        nonlocal budget
        for op, *args in rows:
            budget -= 1
            if budget < 0:
                raise ValueError
            if op in (2, 3, 4):
                arm = args[0 if op != 4 or condition() else 1]
                while True:
                    jump = walk(arm)
                    if jump is None:
                        break
                    if jump == -1:
                        return -1
                    if jump > 0:
                        return jump - 1
                    if op != 3:
                        break
            elif op in (0x0C, 0x0D):
                if op == 0x0C or condition():
                    if stack:
                        raise ValueError
                    return args[0]
            elif op == 0x0F:
                return -1
            elif op == 0x20:
                stack.append(values[args[0]])
            elif op in (0x21, 0x22):
                value = stack[-1]
                if types[args[0]] != (0x7E if value[0] == "wide" else 0x7F):
                    raise ValueError
                values[args[0]] = value
                if op == 0x21:
                    stack.pop()
            elif op == 0x41:
                stack.append(num(args[0]))
            elif op == 0x42:
                stack.append(("wide", args[0] & 0xFFFFFFFFFFFFFFFF))
            elif op == 0x45:
                stack.append(num(not condition()))
            elif op in (0x46, 0x47, 0x48, 0x49, 0x4B, 0x4D, 0x4F, 0x6A, 0x6B, 0x6C, 0x71, 0x72, 0x73):
                right = stack.pop()
                stack.append(binary(op, stack.pop(), right))
            elif op == 0xAD:
                tag, value = stack.pop()
                if tag != 0:
                    raise ValueError
                stack.append(("wide", value))
            elif op == 0x7E:
                a, b = stack.pop()
                c, d = stack.pop()
                if a != c or a != "wide":
                    raise ValueError
                stack.append(("wide", (b * d) & 0xFFFFFFFFFFFFFFFF))
            elif op in (0x28, 0x2D):
                start = address(stack.pop(), args[1], 'source' if source_low is not None else 1)
                width = 4 if op == 0x28 else 1
                if src is None or not src <= start <= src + size - width:
                    raise ValueError
                stack.append(("data", tuple(range(start - src, start - src + width)) + (None,) * (4 - width)))
            elif op in (0x36, 0x37, 0x3A, 0x3B):
                tag, value = stack.pop()
                start = address(stack.pop(), args[1])
                width = {0x36: 4, 0x37: 8, 0x3A: 1, 0x3B: 2}[op]
                if not dst <= start <= dst + size - width:
                    raise ValueError
                if src is None:
                    if tag != ("wide" if op == 0x37 else 0) or value & ((1 << (8 * width)) - 1):
                        raise ValueError
                elif tag != "data" or value[:width] != tuple(range(start - dst, start - dst + width)):
                    raise ValueError
                written.update(range(start, start + width))
            else:
                raise ValueError
        return None

    types = (0x7F,) * 3 + tuple(locals_)
    if any(t not in (0x7F, 0x7E) for t in types):
        return False
    values = [(1, dst), num(0) if src is None else ('source' if source_low is not None else 1, src), num(size)]
    values.extend(("wide", 0) if t == 0x7E else num(0) for t in locals_)
    stack = []
    written = set()
    budget = 24576
    return walk(nodes) in (None, -1) and stack == [(1, dst)] and len(written) == size
