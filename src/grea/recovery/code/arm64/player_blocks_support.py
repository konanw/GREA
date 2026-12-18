"""Word packing, condition flags, live inputs and exception-exit helpers shared by the block lifter."""

from dataclasses import replace
import re
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from .components import exact_body, immediate, storage_name
from .layout import Gap
from .lowering import reg_key
from .player_calls import Operand, as_value, integer_register_field, number, packed_color32


def array_type_mismatch_exit(flow, pc, target):
    raise_exception = flow.helpers.get("raiseException")
    return (target is not None and target == flow.helpers.get("arrayTypeMismatchException")
            and raise_exception is not None and flow.ins.get(pc+4) == ("mov", "x1, xzr")
            and flow.ins.get(pc+8) == ("bl", f"#{raise_exception:#x}")
            and not any(lo <= at < hi for lo, hi, _, _ in flow.eh for at in (pc, pc+8)))


def live_inputs(flow, switch_targets=None):
    """Compute live-in registers, conservatively retaining the AAPCS arguments at calls."""
    from .player_eh import captured_catch_continuation

    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    decoder.detail=True
    info={}
    args={"g"+str(i) for i in range(9)}|{"v"+str(i) for i in range(8)}
    volatile={"g"+str(i) for i in range(19)}|{"v"+str(i) for i in (*range(8),*range(16,32))}
    exception_edges = {}
    for site in getattr(flow, "eh", ()):
        try:
            if captured_catch_continuation(flow, site):
                begin, end, landing, _ = site
                exception_edges.update({pc: landing for pc in range(begin, end, 4)
                                        if flow.ins.get(pc, ("", ""))[0] in ("bl", "blr")})
        except Gap:
            continue
    for ins in decoder.disasm(exact_body(flow.layout,flow.low),flow.low):
        pc,op,s=ins.address,ins.mnemonic,ins.op_str
        def keys(ids):
            result=set()
            for i in ids:
                reg=ins.reg_name(i)
                if reg=="lr": reg="x30"
                if reg=="fp": reg="x29"
                if reg=="nzcv": result.add("nzcv")
                if re.fullmatch(r"[qv][0-9]+",reg): result.add("v"+reg[1:])
                if re.fullmatch(r"[xwsd][0-9]+",reg): result.add(reg_key(reg))
            return result
        inputs,outputs=map(keys,ins.regs_access())
        projected=flow.ins.get(pc)
        if op=="b" and projected and projected[0]=="ldr":
            op,s=projected
            registers=re.fullmatch(r"(x\d+), \[(x\d+)(?:, #[^\]]+)?\]",s)
            if not registers: raise Gap("unsupported displaced register load")
            inputs,outputs={reg_key(registers[2])},{reg_key(registers[1])}
        # Capstone marks the first source of these AArch64 aliases as written.
        if op in ("cmp","cmn","tst"):
            inputs={reg_key(reg) for reg in re.findall(r"\b[wx][0-9]+\b",s)}
            outputs={"nzcv"}
        if op=="bfi":
            inputs.add(reg_key(s.split(", ",1)[0]))
        if op == "mov" and (lane := re.fullmatch(r"(v\d+)\.s\[1\], w(?:\d+|zr)", s)):
            inputs.add(lane[1])
        edges=[pc+4] if pc+4<flow.end else []
        if op=="bl" and (immediate(s) in (flow.helpers.get("indexOutOfRangeException"),flow.helpers.get("nullException"))
                         or array_type_mismatch_exit(flow, pc, immediate(s))):
            inputs=set()
            edges=[]
        elif op=="bl" and immediate(s)==flow.helpers.get("memoryBarrier"):
            # The proven DMB/RET implementation preserves the data registers.
            pass
        elif op in ("bl","blr"):
            inputs|=args
            outputs|=volatile|{"nzcv"}
        elif op=="ret":
            inputs|={"g0","v0"}
            edges=[]
        elif op=="br" and switch_targets and pc in switch_targets:
            edges=switch_targets[pc]
        elif op=="br":
            # A register branch can reach any in-extent case or leave via a managed tail.
            inputs|=volatile|{"g"+str(i) for i in range(19,31)}|{"v"+str(i) for i in range(8,16)}
            edges=[]
        elif op=="b":
            target=immediate(s)
            edges=[target] if target in flow.ins else []
            if not edges: inputs|=args
        elif op.startswith("b.") or op in ("cbz","cbnz","tbz","tbnz"):
            edges.append(immediate(s.split(", ")[-1]))
        if pc in exception_edges:
            edges.append(exception_edges[pc])
        info[pc]=inputs,outputs,edges
    live={pc:set() for pc in info}
    while True:
        changed=False
        for pc,(inputs,writes,edges) in reversed(info.items()):
            after=set().union(*(live.get(dest,set()) for dest in edges))
            before=inputs|(after-writes)
            if before!=live[pc]:
                live[pc]=before
                changed=True
        if not changed: return live


def word(flow, value, width, signed=False):
    target=("int" if signed else "uint") if width==32 else ("long" if signed else "ulong")
    if value.kind=="bits":
        bits=value.data&((1<<width)-1)
        if signed and bits>=1<<(width-1): bits-=1<<width
        return str(bits)+{"uint":"u","ulong":"UL","long":"L","int":""}[target]
    kind=value.kind
    if isinstance(kind,int) and flow.layout.bits[kind]&2: kind=flow.layout.scalar(kind)
    if isinstance(kind, int) and packed_color32(flow.layout, kind) and value.text:
        channels = [f"((uint)({value.text}).{name} << {shift})" for name, shift in zip("rgba", (0, 8, 16, 24))]
        packed = "(" + " | ".join(channels) + ")"
        return packed if target == "uint" else f"unchecked(({target}){packed})"
    if isinstance(value.kind, int) and value.text and value.width == 64 and (field := integer_register_field(flow.layout, value.kind)):
        name = storage_name(flow.layout.fields[field.index]["name"])
        return word(flow, Operand(field.kind, f"({value.text}).{name}"), width, signed)
    if kind not in ("bool","byte","sbyte","char","short","ushort","int","uint","long","ulong") or not value.text:
        raise Gap("expected an integral register")
    if kind=="bool":
        return f"({value.text} ? {word(flow,number(1,width),width,signed)} : {word(flow,number(0,width),width,signed)})"
    expression=value.text
    if width==64 and value.width==32:
        expression=f"unchecked((uint)({expression}))"
    return expression if value.kind==target else f"unchecked(({target})({expression}))"


def unpack_words(value):
    if value.kind == "bits" and value.width == 64:
        return tuple(f"{(value.data >> shift) & 0xffffffff}u" for shift in (0, 32))
    if (value.kind == "ulong" and value.width == 64 and isinstance(value.data, tuple)
            and len(value.data) == 3 and value.data[0] == "adjacent32"):
        return f"unchecked((uint){value.text})", f"(uint)({value.text} >> 32)"
    raise Gap("unproven pair of SIMD words")


def pack_words(flow, low, high, lane_kind):
    value = flow.local("ulong", f"((ulong)({low}) | ((ulong)({high}) << 32))")
    return replace(value, data=("adjacent32", lane_kind, lane_kind))


def floating_extreme(flow, op, left, right, width):
    """Select the original scalar bits, including signed zeros and quieted NaNs."""
    kind, signed, unsigned, encode, decode, infinity, quiet = {
        32: ("float", "int", "uint", "SingleToInt32Bits", "Int32BitsToSingle", 0x7f800000, 0x00400000),
        64: ("double", "long", "ulong", "DoubleToInt64Bits", "Int64BitsToDouble", 0x7ff0000000000000, 0x0008000000000000),
    }[width]
    suffix = "u" if width == 32 else "UL"
    magnitude_mask = f"{(1 << (width - 1)) - 1:#x}{suffix}"
    infinity_bits = f"{infinity:#x}{suffix}"
    quiet_bit = f"{quiet:#x}{suffix}"
    a, b = (flow.local(kind, as_value(flow.layout, value, kind)).text for value in (left, right))
    a_bits, b_bits = (
        flow.local(unsigned, f"unchecked(({unsigned})global::System.BitConverter.{encode}({value}))").text
        for value in (a, b))
    a_magnitude, b_magnitude = (
        flow.local(unsigned, f"{bits} & {magnitude_mask}").text for bits in (a_bits, b_bits))
    a_nan, b_nan = (flow.local("bool", f"{value} > {infinity_bits}").text for value in (a_magnitude, b_magnitude))
    operator, zero_bits = ("<", "|") if op == "fmin" else (">", "&")
    # With the normal FPCR mode, signaling NaNs take priority over quiet NaNs.
    selected = flow.local(unsigned,
        f"{a_nan} && ({a_bits} & {quiet_bit}) == 0 ? {a_bits} | {quiet_bit} : "
        f"{b_nan} && ({b_bits} & {quiet_bit}) == 0 ? {b_bits} | {quiet_bit} : "
        f"{a_nan} ? {a_bits} : {b_nan} ? {b_bits} : "
        f"({a_magnitude} | {b_magnitude}) == 0 ? {a_bits} {zero_bits} {b_bits} : "
        f"{a} {operator} {b} ? {a_bits} : {b_bits}").text
    return flow.local(kind, f"global::System.BitConverter.{decode}(unchecked(({signed}){selected}))")


def floating_arithmetic(flow, op, left, right, width):
    """Round once and select the result bits by the A64 NaN rules, which x64 hosts do not share."""
    kind, signed, unsigned, encode, decode, infinity, quiet, default = {
        32: ("float", "int", "uint", "SingleToInt32Bits", "Int32BitsToSingle", 0x7f800000, 0x00400000, 0x7fc00000),
        64: ("double", "long", "ulong", "DoubleToInt64Bits", "Int64BitsToDouble",
             0x7ff0000000000000, 0x0008000000000000, 0x7ff8000000000000),
    }[width]
    suffix = "u" if width == 32 else "UL"
    magnitude_mask, infinity_bits, quiet_bit, default_bits = (
        f"{value:#x}{suffix}" for value in ((1 << (width - 1)) - 1, infinity, quiet, default))
    a, b = (flow.local(kind, as_value(flow.layout, value, kind)).text for value in (left, right))
    a_bits, b_bits = (
        flow.local(unsigned, f"unchecked(({unsigned})global::System.BitConverter.{encode}({value}))").text
        for value in (a, b))
    a_nan, b_nan = (flow.local("bool", f"({bits} & {magnitude_mask}) > {infinity_bits}").text for bits in (a_bits, b_bits))
    symbol = {"fadd": "+", "fsub": "-", "fmul": "*", "fdiv": "/"}[op]
    result = flow.local(kind, f"{a} {symbol} {b}").text
    # A signalling NaN wins and is quieted, then the first NaN operand. An invalid
    # operation gives the positive default NaN; x64 would give a negative one.
    selected = flow.local(unsigned,
        f"{a_nan} && ({a_bits} & {quiet_bit}) == 0 ? {a_bits} | {quiet_bit} : "
        f"{b_nan} && ({b_bits} & {quiet_bit}) == 0 ? {b_bits} | {quiet_bit} : "
        f"{a_nan} ? {a_bits} : {b_nan} ? {b_bits} : {kind}.IsNaN({result}) ? {default_bits} : "
        f"unchecked(({unsigned})global::System.BitConverter.{encode}({result}))").text
    return flow.local(kind, f"global::System.BitConverter.{decode}(unchecked(({signed}){selected}))")


def condition(flow, flags, cond):
    if flags is None: raise Gap("unproven ARM64 condition flags")
    op,a,b,width=flags
    if op=="ccmp-zero" and cond in ("eq","ne"):
        return a.text if cond=="eq" else "!"+a.text
    if op=="fcmp" and a.kind==b.kind and a.kind in ("float","double"):
        # FCMP produces NZCV=0011 for unordered inputs. CLR ordered comparisons
        # and their logical complements preserve that distinction for NaNs.
        ordered={"eq":"==","ne":"!=","mi":"<","lo":"<","ls":"<=","gt":">","ge":">="}
        complements={"pl":"<","hs":"<","hi":"<=","le":">","lt":">="}
        if cond in ordered: return f"({a.text} {ordered[cond]} {b.text})"
        if cond in complements: return f"!({a.text} {complements[cond]} {b.text})"
        if cond in ("vs","vc"):
            return ("" if cond=="vs" else "!")+f"({a.kind}.IsNaN({a.text}) || {b.kind}.IsNaN({b.text}))"
    if op=="cmp" and cond in ("eq","ne") and (flow.layout.is_ref(a.kind) or flow.layout.is_ref(b.kind)):
        from .player_calls import as_value
        left,right=(as_value(flow.layout,v,"object") for v in (a,b))
        return ("" if cond=="eq" else "!")+f"object.ReferenceEquals({left}, {right})"
    if op=="cmp" and width==64 and a.kind==b.kind=="class" and a.data==b.data and cond in ("eq","ne"):
        return "true" if cond=="eq" else "false"
    if op=="cmp" and cond in ("mi","pl"):
        signed_type="int" if width==32 else "long"
        return f"(unchecked(({signed_type})({word(flow,a,width)} - {word(flow,b,width)})) {'<' if cond=='mi' else '>='} 0)"
    if op=="cmn" and cond in ("lo","hs"):
        left,right=word(flow,a,width),word(flow,b,width)
        return f"(unchecked({left} + {right}) {'>=' if cond=='lo' else '<'} {left})"
    if op=="cmn" and width==32 and cond in ("lt","le","gt","ge"):
        left,right=(word(flow,value,32,True) for value in (a,b))
        operator={"lt":"<","le":"<=","gt":">","ge":">="}[cond]
        return f"(((long)({left}) + {right}) {operator} 0L)"
    if op in ("cmn","tst"):
        if cond not in ("eq","ne"): raise Gap("unsupported addition or bit-test flag")
        term="+" if op=="cmn" else "&"
        return f"(unchecked({word(flow,a,width)} {term} {word(flow,b,width)}) {'==' if cond=='eq' else '!='} 0)"
    operators={"eq":"==","ne":"!=","lo":"<","hs":">=","hi":">","ls":"<=","lt":"<","le":"<=","gt":">","ge":">="}
    if op!="cmp" or cond not in operators: raise Gap("unsupported comparison flags")
    signed=cond in ("lt","le","gt","ge")
    return f"({word(flow,a,width,signed)} {operators[cond]} {word(flow,b,width,signed)})"


def scalar_movi(text):
    """Keep both words of a full-width broadcast and the scalar low word."""
    from .lowering import Value, integer

    match = re.fullmatch(
        r"(?:d\d+|v\d+\.(?:8b|16b|4h|8h|2s|4s|2d)), #(0x[0-9a-f]+|\d+)"
        r"(?:, (lsl|msl) #(\d+))?", text)
    if not match:
        raise Gap("unsupported MOVI arrangement")
    dest = text.split(",", 1)[0]
    immediate_text, shift_kind, shift_text = match.groups()
    lane = {"b": 8, "h": 16, "s": 32, "d": 64}[dest[-1] if "." in dest else "d"]
    value, shift = int(immediate_text, 0), int(shift_text or "0")
    if (lane == 64 and (shift_kind or any(value >> i & 0xff not in (0, 0xff) for i in range(0, 64, 8)))
            or lane < 64 and (value > 0xff or shift >= lane or shift % 8
                              or shift_kind == "msl" and (lane != 32 or shift not in (8, 16)))):
        raise Gap("unsupported MOVI immediate")
    value <<= shift
    if shift_kind == "msl":
        value |= (1 << shift) - 1
    bits = sum(value << i for i in range(0, 64, lane))
    wide = dest.endswith((".16b", ".8h", ".4s", ".2d"))
    parts = (integer(bits, 64),) * 2 if wide else ()
    return "v" + dest[1:].split(".")[0], Value("simd-immediate", "", 128 if wide else 64, bits, parts=parts)


def scalar_simd_copy(regs, text):
    match = re.fullmatch(r"v(\d+)\.16b, v(\d+)\.16b", text)
    if not match:
        return False
    dest, source = ("v" + n for n in match.groups())
    if source in regs:
        regs[dest] = regs[source]
    else:
        regs.pop(dest, None)
    return True


def scalar_extension(regs, operand_text, extension, width):
    from .lowering import Value, integer, read_reg, unsigned

    match = re.fullmatch(r"([su])xt([bhw])(?: #(\d+))?", extension)
    if not match or not re.fullmatch(r"w(?:\d+|zr)", operand_text):
        raise Gap("unsupported register extension")
    sign, unit, shift_text = match.groups()
    size, shift = {"b": 8, "h": 16, "w": 32}[unit], int(shift_text or "0")
    if shift > 4:
        raise Gap("unsupported extended operand shift")
    value = read_reg(regs, operand_text)
    if value.defined_low and value.defined_low < size:
        raise Gap("unspecified argument extension")
    if value.immediate is not None:
        bits = value.immediate & ((1 << size) - 1)
        if sign == "s" and bits >> (size - 1):
            bits -= 1 << size
        return integer(bits << shift, width)
    numeric_type = {("s", 8): "sbyte", ("u", 8): "byte", ("s", 16): "short",
                    ("u", 16): "ushort", ("s", 32): "int", ("u", 32): "uint"}[sign, size]
    kind = {("s", 32): "int", ("u", 32): "uint", ("s", 64): "long", ("u", 64): "ulong"}[sign, width]
    bits = unsigned(replace(value, defined_low=0), 32)
    expression = f"(({kind})({numeric_type})({bits}))"
    if shift:
        expression = f"({expression} << {shift})"
    unchanged_word = size == 32 and not shift
    return Value(kind, expression, width, ext32=unchanged_word and width == 64,
                 at_most_length=value.at_most_length if unchanged_word else None,
                 below=value.below if unchanged_word else None, induced_index=unchanged_word and value.induced_index,
                 prior_bounds=value.prior_bounds if unchanged_word else frozenset(),
                 extended_word=bits if unchanged_word and width == 64 else None)


def scalar_tst(regs, args):
    from .lowering import Value, integer, operand, read_reg, reg_width, unsigned

    if len(args) not in (2, 3):
        raise Gap("unsupported bit test operands")
    width = reg_width(args[0])
    left, right = read_reg(regs, args[0]), operand(regs, args[1], width)
    if len(args) == 2 and left.defined_low and (
            scalar_is_one_bit(right) or right.immediate is not None and right.immediate < 1 << left.defined_low):
        left = replace(left, defined_low=0)
    if len(args) == 2 and right.defined_low and (
            scalar_is_one_bit(left) or left.immediate is not None and left.immediate < 1 << right.defined_low):
        right = replace(right, defined_low=0)
    kind = "uint" if width == 32 else "ulong"
    rhs = unsigned(right, width)
    if len(args) == 3:
        shift = re.fullmatch(r"(lsl|lsr|asr|ror) #(0x[0-9a-f]+|\d+)", args[2])
        if not shift or (amount := int(shift[2], 0)) not in range(width):
            raise Gap("unsupported shifted bit test")
        if shift[1] == "ror" and amount:
            rhs = f"(({rhs} >> {amount}) | ({rhs} << {width - amount}))"
        elif shift[1] == "asr":
            signed = "int" if width == 32 else "long"
            rhs = f"({kind})(({signed})({rhs}) >> {amount})"
        else:
            rhs = f"({rhs} {'<<' if shift[1] == 'lsl' else '>>'} {amount})"
    one_bit = scalar_is_one_bit(left) or len(args) == 2 and scalar_is_one_bit(right)
    masked = Value(kind, f"({unsigned(left, width)} & {rhs})", width, one_bit=one_bit)
    return masked, integer(0, width), width, "tst"


def scalar_condition(flags, cond, layout):
    from .lowering import comparison

    if cond in ("al", "nv"):
        return "true"
    left, right, width = flags[:3]
    if len(flags) == 5:
        from .scalar_instructions import constant_condition

        test = comparison(left, right, cond, width, layout)
        fallback = "true" if constant_condition(flags[4], cond) else "false"
        return f"({flags[3]} ? {test} : {fallback})"
    if len(flags) == 4 and flags[3] != "tst":
        from .scalar_instructions import integer_condition

        test = integer_condition(flags, cond)
        if test is None:
            raise Gap("unsupported arithmetic flags")
        return test
    if len(flags) == 4:
        # TST sets N/Z from the result and clears C/V.
        if cond in ("mi", "pl", "ge", "lt", "gt", "le"):
            cond = {"mi": "lt", "pl": "ge"}.get(cond, cond)
        elif cond in ("hi", "ls", "hs", "cs", "lo", "cc", "vs", "vc"):
            return "true" if cond in ("ls", "lo", "cc", "vc") else "false"
    return comparison(left, right, cond, width, layout)


def scalar_is_one_bit(value):
    return (value.immediate in (0, 1)
            or not (value.defined_low or value.high_unknown) and (value.kind == "bool" or value.one_bit))


def scalar_stack_access(frame, op, text, regs, *, lower=None):
    """Reuse private-frame addressing while treating ZR as constant/discard."""
    from .lowering import integer, read_reg, reg_key, reg_width
    from .scalar_stack import narrow_stack_access, scalar_stack_load, spill_value, vector_stack_access

    if op in ("strb", "strh", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw"):
        narrow_stack_access(frame, op, text, regs)
        return False

    op = {"ldnp": "ldp", "stnp": "stp"}.get(op, op)
    operands, address = text.split(", [sp", 1)
    registers = operands.split(", ")
    if op == "ldp" and len(registers) == 2 and registers[0] == registers[1]:
        raise Gap("overlapping paired registers")
    scratch = {"wzr": "w32", "xzr": "x32"}
    zero = next((register for register in registers if register in scratch), None)
    if zero is None:
        frame.access(op, text, regs, reg_key, reg_width, lambda reg: spill_value(lower, regs, reg),
                     vector=vector_stack_access, load=lambda *args: scalar_stack_load(*args, lower=lower))
        return False
    regs["g32"] = integer(0, reg_width(zero))
    try:
        registers = [scratch.get(register, register) for register in registers]
        frame.access(op, ", ".join(registers) + ", [sp" + address, regs, reg_key, reg_width,
                     lambda reg: read_reg(regs, reg))
    finally:
        regs.pop("g32", None)
    return True


def scalar_branch_test(regs, flags, op, args, layout):
    from .lowering import comparison, integer, read_reg, reg_width
    from .scalar_instructions import masked_register

    if op in ("cbz", "cbnz"):
        width = reg_width(args[0])
        return comparison(read_reg(regs, args[0]), integer(0, width), "eq" if op == "cbz" else "ne", width, layout)
    if op in ("tbz", "tbnz"):
        width = reg_width(args[0])
        bit = int(args[1][1:], 0)
        if not 0 <= bit < width:
            raise Gap("invalid bit test position")
        mask = integer(1 << bit, width)
        value = masked_register(regs, args[0], width, mask.immediate)
        return f"(({value} & {mask.text}) {'==' if op == 'tbz' else '!='} 0)"
    if flags:
        return scalar_condition(flags, op[2:], layout)
    raise Gap("unbound branch flags")



def scalar_field_bitcast(lower, value, size, floating):
    """Transfer exactly-sized field bits between the GP and scalar SIMD banks."""
    if not floating:
        lower.features.add("field-bitcast")
        return lower.bitcast(value, "w0" if size == 4 else "x0")
    from .lowering import Value, unsigned

    kind, signed = ("float", "int") if size == 4 else ("double", "long")
    bits = unsigned(value, size * 8)
    # JIT constant folding can quiet a signaling NaN. Pass the raw word
    # through an uninlined bit conversion so a field store preserves it.
    lower.features.add("field-bitcast")
    lower.fp_ops.add((kind, "FromBits"))
    return Value(kind, f"NativeFloat.FromBits(({signed})({bits}))", size * 8)
