"""Bind AArch64 imported scalar math calls without substituting CLR arithmetic."""

import struct

from .address_arguments import StackAddress
from .layout import ByReference, Gap
from .open_closure import Boundary
from .scalar_eh import unprotected


def signatures():
    for scalar, suffix in (("double", ""), ("float", "f")):
        for name in ("sin", "cos", "tan", "asin", "acos", "atan", "log", "log10", "exp", "exp2"):
            yield name + suffix, (scalar, (scalar,))
        for name in ("atan2", "pow", "fmod"):
            yield name + suffix, (scalar, (scalar, scalar))
        output = ByReference(scalar, "out")
        yield "modf" + suffix, (scalar, (scalar, output))
        yield "sincos" + suffix, ("void", (scalar, output, output))


SIGNATURES = dict(signatures())


def imported_symbol(elf, address):
    """Require ADRP/LDR/ADD/BR through one aligned JUMP_SLOT, with no shifted ADD."""
    if (not getattr(elf, "plt", None) or elf.unread_relocations or address % 16
            or not elf.plt_range[0] <= address <= elf.plt_range[1] - 16
            or address in elf.extents or address in elf.exception_tables
            or any(i in elf.relocations for i in range(address - 7, address + 16))):
        return None
    try:
        offset = elf.offset(address, 16, executable=True)
    except ValueError:
        return None
    page, load, add, jump = struct.unpack_from("<4I", elf.data, offset)
    if (page & 0x9f00001f != 0x90000010 or load & 0xffc003ff != 0xf9400211
            or add & 0xffc003ff != 0x91000210 or jump != 0xd61f0220):
        return None
    delta = ((page >> 5 & 0x7ffff) << 2) | (page >> 29 & 3)
    if delta & 0x100000:
        delta -= 0x200000
    disp = (load >> 10 & 0xfff) * 8
    slot = (address & ~4095) + delta * 4096 + disp
    if (disp != (add >> 10 & 0xfff) or slot not in elf.imported_functions
            or slot not in elf.relocations or elf.relocations[slot] is not None
            or any(slot + i in elf.relocations for i in range(-7, 8) if i)
            or not any(start <= slot <= end - 8 for start, end in elf.relro)):
        return None
    return elf.plt.get(slot)


def math_import(elf, address):
    symbol = imported_symbol(elf, address)
    return symbol if symbol in SIGNATURES else None


def emit_math(lower, pc, target, symbol, regs, lines, frame):
    result, kinds = SIGNATURES[symbol]
    start = lower.code[0][0]
    if start in lower.layout.elf.exception_tables:
        if not unprotected(lower.layout.elf, start, len(lower.code) * 4, pc):
            raise Gap("unbound or shared direct call (libm with native handler)")
        lower.features.add("unprotected-exception-site")
    params = tuple((kind, f"arg{i}") for i, kind in enumerate(kinds))
    outputs = [k for k in kinds if isinstance(k, ByReference)]
    for i in range(len(outputs)):
        pointer = regs.get(f"g{i}")
        if (frame is None or pointer is None or pointer.width != 64 or pointer.defined_low
                or not isinstance(pointer.kind, StackAddress)):
            raise Gap("unbound or shared direct call (libm output outside private stack)")
        if any(value is None and at == pointer.kind.offset for (at, _), value in frame.slots.items()):
            raise Gap("unbound or shared direct call (libm output overlaps an unknown spill)")
    args = lower.call_arguments(params, regs, frame=frame, lines=lines)
    mid = lower.method["index"]
    boundary = Boundary(mid, libm=symbol)
    call = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)})"
    lower.call_result(result, call, regs, lines)
    lower.open_specs[boundary] = (result, params)
    lower.features.add("open-libm-call")
    lower.call_bindings.append(dict(pc=pc, target=target, method=mid, libm=symbol, openBoundary=boundary.key))
