"""Read bounded Itanium call-site tables used by LLVM's Android ARM64 backend."""

from .layout import Gap


def uleb(data, offset, end):
    value = 0
    for shift in range(0,63,7):
        if offset >= end:
            break
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value,offset
    raise Gap("invalid unwind-table integer")


def protected_sites(elf, entry, size, *, include_empty=False):
    if entry not in elf.exception_tables:
        return []
    addr = elf.exception_tables[entry]
    if not addr:
        raise Gap("unsupported native exception table encoding")
    start = elf.offset(addr,16)
    data = elf.data
    if data[start:start+2] != bytes.fromhex("ff9c"):
        raise Gap("unsupported landing-pad or exception type encoding")
    type_offset, pos = uleb(data,start+2,start+16)
    type_end = pos+type_offset
    if type_end>=len(data) or data[pos]!=1:
        raise Gap("unsupported exception call-site encoding")
    length,pos = uleb(data,pos+1,type_end)
    end = pos+length
    if end>type_end or elf.offset(addr,type_end-start) != start:
        raise Gap("truncated exception call-site table")
    sites = []
    previous = 0
    while pos < end:
        values = []
        for _ in range(4):
            v,pos = uleb(data,pos,end)
            values.append(v)
        begin,count,pad,action = values
        if not previous <= begin <= size-count or pad>=size:
            raise Gap("invalid exception call-site range")
        previous = begin+count
        if pad or include_empty:
            sites.append((entry+begin,entry+begin+count,entry+pad if pad else 0,action))
    return sites


def plt_name(elf, decoder, address):
    from .components import immediate
    off = elf.offset(address,16,executable=True)
    ops = [(op,s) for _,_,op,s in decoder.disasm_lite(elf.data[off:off+16],address)]
    if len(ops)!=4 or ops[0][0]!="adrp" or not ops[0][1].startswith("x16, ") or ops[3]!=("br","x17"):
        raise Gap("invalid external exception-runtime call")
    page = immediate(ops[0][1].split(", ")[1])
    if ops[2][0]!="add" or not ops[2][1].startswith("x16, x16, "):
        raise Gap("unresolved external thunk")
    disp = ops[2][1].split(", ")[2]
    if ops[1]!=("ldr","x17, [x16, "+disp+"]"):
        raise Gap("inconsistent external thunk")
    return elf.plt.get(page+immediate(disp))


def thread_stack_guard(flow, register):
    """Prove a Bionic TLS stack guard against its stack slot and imported failure target."""
    import re
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .components import immediate

    if not re.fullmatch(r"x(?:19|2[0-8])", register):
        return None
    load, fail = flow.pc + 4, flow.end - 4
    instruction = flow.ins.get(load)
    if not instruction or instruction[0] != "ldr":
        return None
    source = re.fullmatch(rf"(x\d+), \[{register}, #0x28\]", instruction[1])
    if not source:
        return None
    failure = flow.ins[fail]
    if failure[0] != "bl" or flow.ins.get(fail - 4) != ("ret", ""):
        return None
    for epilogue in range(max(load + 8, fail - 48), fail - 12, 4):
        if flow.ins.get(epilogue) != instruction or flow.ins.get(epilogue + 12) != ("b.ne", f"#{fail:#x}"):
            continue
        load_op, load_args = flow.ins[epilogue + 4]
        saved = re.fullmatch(r"(x\d+), (\[sp(?:, #(0x[0-9a-f]+|\d+))?\])", load_args)
        if (load_op != "ldr" or not saved or saved[1] == source[1]
                or flow.ins.get(epilogue + 8) != ("cmp", f"{source[1]}, {saved[1]}")):
            continue
        # The compiler can schedule address setup between the first load and spill.
        spill = ("str", f"{source[1]}, {saved[2]}")
        for pc in range(load + 4, min(load + 24, epilogue), 4):
            op, args = flow.ins[pc]
            if (op, args) == spill:
                break
            operands = args.split(", ")
            if ((op != "adrp" and (op != "mov" or not re.fullmatch(r"x\d+, x\d+", args)))
                    or any(operand in (register, source[1]) for operand in operands)):
                break
        else:
            continue
        if flow.ins[pc] != spill:
            continue
        decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        if plt_name(flow.layout.elf, decoder, immediate(failure[1])) == "__stack_chk_fail":
            return load, epilogue, fail
    return None


def catch_return(flow, site):
    """Prove a System.Exception catch ending in a void or constant boolean return."""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .components import immediate
    from .lowering import reg_key, reg_width
    if flow.return_kind not in ("void","bool") or not site[3] or not {"resolveMetadata","classAssignable"}<=flow.helpers.keys():
        return False
    ins,elf=flow.ins,flow.layout.elf
    pad=site[2]
    if ins[pad][0]=="b": pad=immediate(ins[pad][1])
    at=lambda n:ins.get(pad+4*n,("",""))
    if ([at(0),at(1)] not in ([("mov","x19, x0"),("cmp","w1, #1")],[("cmp","w1, #1"),("mov","x19, x0")])
            or at(2)[0]!="b.ne" or at(3)!=("mov","x0, x19") or at(4)[0]!="bl" or at(5)!=("mov","x19, x0")
            or at(6)[0]!="adrp" or at(7)[0]!="ldr" or at(8)!=("bl",f"#{flow.helpers['resolveMetadata']:#x}")
            or at(9)!=("ldr","x8, [x19]") or at(10)!=("ldr","x1, [x8]") or at(11)!=("bl",f"#{flow.helpers['classAssignable']:#x}")
            or at(12)[0]!="tbz" or not at(12)[1].startswith("w0, #0, ")): return False
    mismatch=immediate(at(12)[1].split(", ")[-1])
    if not pad+56<=mismatch<flow.end: return False
    frame=flow.frame.copy()
    if flow.return_kind=="void":
        for pc in range(pad+52,mismatch-4,4):
            op,operand=ins[pc]
            if op not in ("ldr","ldp") or "[sp" not in operand: return False
            frame.access(op,operand,{},reg_key,reg_width)
        end_catch=ins[mismatch-4]
        if frame.sp or end_catch[0]!="b": return False
        statement="return;"
    else:
        end_catch=at(13)
        constants={("mov","w0, wzr"):"false",("mov","w0, #1"):"true"}
        if end_catch[0]!="bl": return False
        if mismatch==pad+64 and at(14) in constants and at(15)[0]=="b":
            result=constants[at(14)]
            epilogue=immediate(at(15)[1])
        elif mismatch==pad+60 and at(14)[0]=="b":
            result=None
            epilogue=immediate(at(14)[1])
        else: return False
        if not flow.low<=epilogue<pad: return False
        for pc in range(epilogue,min(pad,epilogue+40),4):
            op,operand=ins[pc]
            if (op,operand)==("ret",""): break
            if (op,operand)==("and","w0, w0, #1"): continue
            if result is None and (op,operand) in constants:
                result=constants[op,operand]
                continue
            if op not in ("ldr","ldp") or not operand.startswith("x") or "[sp" not in operand: return False
            restored=operand.split(", [sp",1)[0].split(", ")
            if not all(r in {f"x{i}" for i in range(19,31)} for r in restored): return False
            frame.access(op,operand,{},reg_key,reg_width)
        else: return False
        if frame.sp or result is None: return False
        statement="return "+result+";"
    tail=lambda n:ins.get(mismatch+4*n,("",""))
    if (tail(0)!=("mov","w0, #8") or tail(1)[0]!="bl" or tail(2)!=("ldr","x8, [x19]") or tail(3)!=("str","x8, [x0]")
            or tail(4)[0]!="adrp" or not tail(4)[1].startswith("x1, #") or tail(5)[0]!="add" or not tail(5)[1].startswith("x1, x1, #")
            or tail(6)!=("mov","x2, xzr") or tail(7)[0]!="bl" or tail(8)!=("mov","x19, x0") or tail(9)[0]!="bl" or
            immediate(at(2)[1])!=mismatch+40 or tail(10)!=("mov","x0, x19") or tail(11)[0]!="bl"): return False
    decoder=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    for entry,symbol in ((at(4),"__cxa_begin_catch"),(end_catch,"__cxa_end_catch"),(tail(1),"__cxa_allocate_exception"),
                         (tail(7),"__cxa_throw"),(tail(9),"__cxa_end_catch"),(tail(11),"_Unwind_Resume")):
        if plt_name(elf,decoder,immediate(entry[1]))!=symbol: return False
    if exception_wrapper(flow, site, at(6)[1], at(7)[1], tail(4)[1], tail(5)[1]):
        return statement
    return False


def exception_wrapper(flow, site, type_page, type_load, rtti_page, rtti_add):
    import struct
    from .components import encoded_slot, immediate
    elf = flow.layout.elf
    _,tag,index=encoded_slot(flow.layout,type_page,type_load,"x0")
    if tag!=1: return False
    kind=flow.registration.kind(index)
    if not isinstance(kind,int) or flow.layout.assembly[kind]!="mscorlib" or flow.layout.names[kind]!=("System","Exception"): return False
    lsda=elf.offset(elf.exception_tables[flow.low],16)
    delta,pos=uleb(elf.data,lsda+2,lsda+16)
    end=pos+delta
    size,first=uleb(elf.data,pos+1,end)
    filt,next_action=uleb(elf.data,first+size+site[3]-1,end)
    if filt!=1 or next_action>=end-8: return False
    displacement=elf.data[next_action]
    if displacement:
        if displacement&0x80: return False
        cleanup=next_action+(displacement-128 if displacement&64 else displacement)
        if not first+size<=cleanup<=end-10 or elf.data[cleanup:cleanup+2]!=b"\0\0": return False
    field=elf.exception_tables[flow.low]+end-lsda-8
    rtti=elf.pointer(field+struct.unpack_from("<q",elf.data,end-8)[0])
    return (rtti == immediate(rtti_page.split(", ")[1]) + immediate(rtti_add.split(", ")[2])
            and elf.name(elf.pointer(rtti + 8)) == "22Il2CppExceptionWrapper")


def empty_catch_continuation(flow, site):
    """Prove an empty System.Exception catch that resumes at an in-method branch."""
    import re
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .components import immediate
    from .lowering import reg_key
    if not site[3] or not {"resolveMetadata", "classAssignable"} <= flow.helpers.keys():
        return None
    ins, elf = flow.ins, flow.layout.elf
    pad = site[2]
    if ins[pad][0] == "b":
        pad = immediate(ins[pad][1])
    def at(index):
        return ins.get(pad + 4 * index, ("", ""))
    selector = re.fullmatch(r"x(19|2[0-8]), x1", at(0)[1]) if at(0)[0] == "mov" else None
    wrapper = re.fullmatch(r"x(19|2[0-8]), x0", at(1)[1]) if at(1)[0] == "mov" else None
    if not selector or not wrapper or selector[1] == wrapper[1]:
        return None
    select, original = "x" + selector[1], "x" + wrapper[1]
    if (at(2) != ("cmp", "w" + selector[1] + ", #1") or at(3)[0] != "b.ne"
            or at(4) != ("mov", f"x0, {original}") or at(5)[0] != "bl" or at(6) != ("mov", f"{select}, x0")
            or at(7)[0] != "adrp" or at(8)[0] != "ldr" or at(9) != ("bl", f"#{flow.helpers['resolveMetadata']:#x}")
            or at(10) != ("ldr", f"x8, [{select}]") or at(11) != ("ldr", "x1, [x8]")
            or at(12) != ("bl", f"#{flow.helpers['classAssignable']:#x}")
            or at(13) != ("tbz", f"w0, #0, #{pad + 64:#x}") or at(14)[0] != "bl" or at(15)[0] != "b"):
        return None
    destination = immediate(at(15)[1])
    if not flow.low <= destination < pad:
        return None
    if (at(16) != ("mov", "w0, #8") or at(17)[0] != "bl" or at(18) != ("ldr", f"x8, [{select}]")
            or at(19) != ("str", "x8, [x0]") or at(20)[0] != "adrp" or not at(20)[1].startswith("x1, #")
            or at(21)[0] != "add" or not at(21)[1].startswith("x1, x1, #")
            or at(22) != ("mov", "x2, xzr") or at(23)[0] != "bl"):
        return None
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    for index, symbol in ((5, "__cxa_begin_catch"), (14, "__cxa_end_catch"),
                          (17, "__cxa_allocate_exception"), (23, "__cxa_throw")):
        if plt_name(elf, decoder, immediate(at(index)[1])) != symbol:
            return None
    if not exception_wrapper(flow, site, at(7)[1], at(8)[1], at(20)[1], at(21)[1]):
        return None
    return destination, {reg_key(select), reg_key(original)}


def captured_catch_continuation(flow, site):
    """Bind a caught System.Exception to the saved register used by its managed handler."""
    import re

    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .components import encoded_slot, immediate
    from .lowering import reg_key

    if not site[3] or not {"resolveMetadata", "classAssignable"} <= flow.helpers.keys():
        return None
    pad = site[2]
    if flow.ins.get(pad, ("", ""))[0] == "b":
        pad = immediate(flow.ins[pad][1])

    def at(index):
        return flow.ins.get(pad + index * 4, ("", ""))

    wrapper = re.fullmatch(r"(x(?:19|2[0-8])), x0", at(0)[1])
    if at(0)[0] != "mov" or not wrapper or at(1) != ("cmp", "w1, #1") or at(2)[0] != "b.ne":
        return None
    register = wrapper[1]
    captured = re.fullmatch(r"(x(?:19|2[0-8])), \[" + register + r"\]", at(13)[1])
    if (at(3) != ("mov", f"x0, {register}") or at(4)[0] != "bl" or at(5) != at(0)
            or at(6)[0] != "adrp" or at(7)[0] != "ldr"
            or at(8) != ("bl", f"#{flow.helpers['resolveMetadata']:#x}")
            or at(9) != ("ldr", f"x8, [{register}]") or at(10) != ("ldr", "x1, [x8]")
            or at(11) != ("bl", f"#{flow.helpers['classAssignable']:#x}")
            or at(12)[0] != "tbz" or not at(12)[1].startswith("w0, #0, #")
            or at(13)[0] != "ldr" or not captured or captured[1] == register or at(14)[0] != "bl"):
        return None
    mismatch = immediate(at(12)[1].split(", ")[-1])

    def tail(index):
        return flow.ins.get(mismatch + index * 4, ("", ""))

    if (tail(0) != ("mov", "w0, #8") or tail(1)[0] != "bl"
            or tail(2) != ("ldr", f"x8, [{register}]") or tail(3) != ("str", "x8, [x0]")
            or tail(4)[0] != "adrp" or not tail(4)[1].startswith("x1, #")
            or tail(5)[0] != "add" or not tail(5)[1].startswith("x1, x1, #")
            or tail(6) != ("mov", "x2, xzr") or tail(7)[0] != "bl" or tail(8) != at(0) or tail(9)[0] != "bl"
            or immediate(at(2)[1]) != mismatch + 40 or tail(10) != at(3) or tail(11)[0] != "bl"):
        return None
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    elf = flow.layout.elf
    for instruction, symbol in (
        (at(4), "__cxa_begin_catch"), (at(14), "__cxa_end_catch"), (tail(1), "__cxa_allocate_exception"),
        (tail(7), "__cxa_throw"), (tail(9), "__cxa_end_catch"), (tail(11), "_Unwind_Resume"),
    ):
        if plt_name(elf, decoder, immediate(instruction[1])) != symbol:
            return None
    if not exception_wrapper(flow, site, at(6)[1], at(7)[1], tail(4)[1], tail(5)[1]):
        return None
    _, _, type_index = encoded_slot(flow.layout, at(6)[1], at(7)[1], "x0")
    return pad + 60, {reg_key(register)}, reg_key(captured[1]), flow.registration.kind(type_index)


def managed_rethrow_wrapper(flow, address, rtti_page, rtti_add, *, require_no_handlers=False):
    """Verify a nonreturning wrapper that throws its input managed exception."""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .components import exact_body, immediate

    layout = flow.layout
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)

    def operations(entry, size):
        extent = layout.elf.extents.get(entry)
        if extent is None or extent[1] != size or (require_no_handlers and entry in layout.elf.exception_tables):
            return []
        return [(op, args) for _, _, op, args in decoder.disasm_lite(exact_body(layout, entry), entry)]

    thunk = operations(address, 8)
    if len(thunk) != 2 or thunk[0] != ("str", "x30, [sp, #-0x10]!") or thunk[1][0] != "bl":
        return False
    ops = operations(immediate(thunk[1][1]), 36)
    if (len(ops) != 9 or ops[:3] != [("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"), ("mov", "w0, #8")]
            or ops[3][0] != "bl" or ops[4:8] != [("adrp", rtti_page), ("add", rtti_add),
                                                   ("mov", "x2, xzr"), ("str", "x19, [x0]")]
            or ops[8][0] != "bl"):
        return False
    return (plt_name(layout.elf, decoder, immediate(ops[3][1])) == "__cxa_allocate_exception"
            and plt_name(layout.elf, decoder, immediate(ops[8][1])) == "__cxa_throw")


def rethrow_buffer_compaction(flow, site):
    """Recover a managed exceptional exit that consumes a processed byte segment before rethrowing."""
    import re
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .components import immediate
    from .player_blocks import word

    if not site[3] or not {"resolveMetadata", "classAssignable"} <= flow.helpers.keys():
        return None
    ins, pad, layout = flow.ins, site[2], flow.layout

    def at(pc, index):
        return ins.get(pc + 4 * index, ("", ""))

    def target(pc, index, op):
        instruction, operand = at(pc, index)
        return immediate(operand.split(", ")[-1]) if instruction == op else None

    checked = target(pad, 3, "b.eq")
    continuation = target(pad, 12, "b")
    fixed = {0: ("mov", "x24, x1"), 1: ("cmp", "w24, #1"), 2: ("mov", "x23, x0"),
             4: ("mov", "w8, #1"), 5: ("cmp", "w24, w8"), 7: ("mov", "x0, x23"),
             9: ("ldr", "x24, [x0]"), 11: ("mov", "w25, wzr")}
    if (checked is None or continuation is None or checked != pad + 52 or at(pad, 6)[0] != "b.ne"
            or any(at(pad, index) != pair for index, pair in fixed.items())):
        return None

    checked_ops = {0: ("mov", "x0, x23"), 2: ("mov", "x23, x0"),
                   5: ("bl", f"#{flow.helpers['resolveMetadata']:#x}"),
                   6: ("ldr", "x8, [x23]"), 7: ("ldr", "x1, [x8]"),
                   8: ("bl", f"#{flow.helpers['classAssignable']:#x}"),
                   9: ("tbz", f"w0, #0, #{checked + 60:#x}"),
                   10: ("ldr", "x23, [x23]"), 12: ("mov", "x0, x23"),
                   15: ("mov", "w0, #8"), 17: ("ldr", "x8, [x23]"),
                   18: ("str", "x8, [x0]"), 21: ("mov", "x2, xzr")}
    if (any(at(checked, index) != pair for index, pair in checked_ops.items())
            or [at(checked, i)[0] for i in (3, 4, 19, 20)] != ["adrp", "ldr", "adrp", "add"]):
        return None
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    symbols = [(pad, 8, "__cxa_begin_catch"), (pad, 10, "__cxa_end_catch"),
               (checked, 1, "__cxa_begin_catch"), (checked, 11, "__cxa_end_catch"),
               (checked, 16, "__cxa_allocate_exception"), (checked, 22, "__cxa_throw")]
    for pc, index, symbol in symbols:
        address = target(pc, index, "bl")
        if address is None or plt_name(layout.elf, decoder, address) != symbol:
            return None

    # The typed rethrow is nested in another protected range. Its landing
    # returns to the same pending-exception and cleanup branches.
    throw_pc = checked + 52
    sites = [row for row in flow.eh if row[0] <= throw_pc < row[1] and row[3] == site[3]]
    if len(sites) != 1:
        return None
    landing = sites[0][2]
    if at(landing, 0)[0] == "b":
        landing = target(landing, 0, "b")
    if [at(landing, i) for i in range(3)] != [fixed[0], fixed[2], ("b", f"#{pad + 16:#x}")]:
        return None
    rtti_page, rtti_add = at(checked, 19)[1], at(checked, 20)[1]
    if (not exception_wrapper(flow, site, at(checked, 3)[1], at(checked, 4)[1], rtti_page, rtti_add)
            or (raised := target(checked, 13, "bl")) is None
            or not managed_rethrow_wrapper(flow, raised, rtti_page, rtti_add)):
        return None

    load, consume, branch, array, *copy, store, pending = [at(continuation, i) for i in range(12)]
    member = re.fullmatch(r"w8, \[(x\d+), #(0x[\da-f]+|\d+)\]", load[1])
    buffer = re.fullmatch(r"x0, \[(x\d+), #(0x[\da-f]+|\d+)\]", array[1])
    subtract = re.fullmatch(r"(w\d+), w8, (w\d+)", consume[1])
    exit_pc = target(continuation, 11, "cbnz")
    if (load[0] != "ldr" or array[0] != "ldr" or consume[0] != "subs" or not member or not buffer or not subtract
            or member[1] != buffer[1] or branch != ("b.mi", f"#{continuation + 40:#x}")
            or store != ("str", f"{subtract[1]}, [{member[1]}, #{member[2]}]")
            or exit_pc is None or pending != ("cbnz", f"x24, #{exit_pc:#x}")
            or at(exit_pc, 0) != ("mov", "x0, x24")):
        return None
    receiver_register, remaining_register, consumed_register = member[1][1:], subtract[1][1:], subtract[2][1:]
    if ({receiver_register, remaining_register, consumed_register} & {"24"}
            or {receiver_register, consumed_register} & {"23", "25"}
            or len({receiver_register, remaining_register, consumed_register}) != 3
            or any(not 19 <= int(reg) <= 28 for reg in (receiver_register, remaining_register, consumed_register))):
        return None
    if (copy[:5] != [("mov", f"w1, {subtract[2]}"), ("mov", "w3, wzr"), ("mov", f"w4, {subtract[1]}"),
                    ("mov", "x2, x0"), ("mov", "x5, xzr")]
            or (raised := target(exit_pc, 1, "bl")) is None
            or not managed_rethrow_wrapper(flow, raised, rtti_page, rtti_add)):
        return None
    method = flow.targets.get(target(continuation, 9, "bl"))
    if not method or method["name"] != "BlockCopy" or method["flags"] & 0x17 != 0x16:
        return None
    owner = method["declaringType"]
    if layout.assembly[owner] != "mscorlib" or layout.names[owner] != ("System", "Buffer"):
        return None
    params = [kind for kind, _ in layout.parameters(method, flow.registration.kind)]
    if (len(params) != 5 or params != [params[0], "int", params[0], "int", "int"]
            or layout.names.get(params[0]) != ("System", "Array") or layout.assembly[params[0]] != "mscorlib"
            or flow.registration.kind(method["returnTypeIndex"]) != "void"):
        return None

    receiver = flow.read(member[1])
    tail, tail_text = flow.get_field(receiver, int(member[2], 0))
    data, data_text = flow.get_field(receiver, int(buffer[2], 0))
    if tail.kind != "int" or data.kind != "byte[]":
        return None
    consumed = word(flow, flow.read(subtract[2]), 32, signed=True)
    flow.fields.update((tail.index, data.index))
    return [
        f"int GreaCompiler_ConsumedBytes = {consumed};",
        f"int GreaCompiler_RemainingBytes = unchecked({tail_text} - GreaCompiler_ConsumedBytes);",
        "if (GreaCompiler_RemainingBytes >= 0)",
        "{",
        f"    byte[] GreaCompiler_CompactionBuffer = {data_text};",
        "    global::System.Buffer.BlockCopy(GreaCompiler_CompactionBuffer, GreaCompiler_ConsumedBytes,",
        "        GreaCompiler_CompactionBuffer, 0, GreaCompiler_RemainingBytes);",
        "}",
        f"{tail_text} = GreaCompiler_RemainingBytes;",
        "throw;",
    ]


def normal_dispose_return(flow, site, depth):
    """Lift the normal exit of a protected expression that disposes its local before returning."""
    import json
    from .components import qualified
    from .lowering import reg_key, reg_width
    from .player_calls import as_value
    begin, end, pad, action = site
    if not action or not begin < end < pad or end-begin>64 or "interfaceLookup" not in flow.helpers:
        return False
    # The saved result, cleared pending-exception register, interface fast and slow
    # paths and normal epilogue must agree. Exceptional landings remain explicit gaps.
    start = end + 8
    at = lambda n: flow.ins.get(start+4*n)
    addr = lambda n: f"#{start+4*n:#x}"
    expected = {
        -2:("mov","x21, x0"), -1:("mov","x20, xzr"), 0:("ldr","x8, [x19]"), 1:("ldr","x1, [x22]"),
        2:("ldrh","w9, [x8, #0x12a]"), 3:("cbz","x9, "+addr(12)), 4:("ldr","x10, [x8, #0xb0]"),
        5:("add","x10, x10, #8"), 6:("ldur","x11, [x10, #-8]"), 7:("cmp","x11, x1"),
        8:("b.eq",addr(16)), 9:("subs","x9, x9, #1"), 10:("add","x10, x10, #0x10"), 11:("b.ne",addr(6)),
        12:("mov","x0, x19"), 13:("mov","w2, wzr"), 14:("bl",f"#{flow.helpers['interfaceLookup']:#x}"),
        15:("b",addr(19)), 16:("ldrsw","x9, [x10]"), 17:("add","x8, x8, x9, lsl #4"),
        18:("add","x0, x8, #0x138"), 19:("ldp","x8, x1, [x0]"), 20:("mov","x0, x19"), 21:("blr","x8"),
        22:("cbnz","x20, "+addr(29)), 23:("mov","x0, x21"), 27:("ret",""),
    }
    if any(at(i)!=ins for i,ins in expected.items()) or any(flow.ins[pc][0] not in ("mov","bl") for pc in range(begin,end,4)):
        return False
    obj=flow.read("x19")
    klass=flow.loaded(flow.read("x22"),0,"x1",8)
    layout=flow.layout
    if (not isinstance(obj.kind,int) or not obj.text or klass.kind!="class" or not isinstance(klass.data,int)
            or layout.assembly[klass.data]!="mscorlib" or layout.names[klass.data]!=("System","IDisposable")):
        return False
    target=flow.registration.interface_target(obj.kind,klass.data,0)
    dispose=layout.methods[target]
    if (target not in flow.allowed or dispose["name"]!="Dispose" or dispose["flags"]&0x17!=6 or dispose["parameterCount"]
            or layout.kind(dispose["returnTypeIndex"])!="void" or dispose["declaringType"]!=obj.kind):
        return False
    frame=flow.frame.copy()
    for i in range(24,27):
        op,operands=at(i)
        if op not in ("ldr","ldp") or "[sp" not in operands:
            return False
        frame.access(op,operands,{},reg_key,reg_width)
    if frame.sp or flow.return_kind=="void":
        return False
    sites,outer=flow.eh,flow.lines
    flow.eh=[other for other in sites if other!=site]
    flow.lines=[]
    try:
        if flow.region(begin,end,depth+1) is not False:
            raise Gap("protected expression has another exit")
        result=as_value(layout,flow.read("x0"),flow.return_kind)
        expression=flow.lines
    finally:
        flow.eh,flow.lines=sites,outer
    flow.counter+=1
    name=f"nativeValue{flow.counter}"
    reason="exceptional cleanup of protected managed expression"
    error=json.dumps(f"GREA ARM64 MethodDef {flow.method['index']} at {pad:#x}: {reason}")
    outer.extend([f"{qualified(layout,flow.return_kind)} {name};","try","{",*("    "+s for s in expression),
                  f"    {name} = {result};","}","catch (global::System.Exception GreaCompiler_CaughtException) when (!(GreaCompiler_CaughtException is global::System.NotSupportedException))",
                  "{",f"    throw new global::System.NotSupportedException({error}, GreaCompiler_CaughtException);","}",f"{obj.text}.Dispose();",f"return {name};"])
    flow.gaps.append(dict(frontierRva=pad,reason=reason))
    flow.calls.append(dict(pc=start+84,method=target,slot=0))
    return True


def constructor_fallback(flow, allocated, target, alloc_pc, primary):
    """Prove a typed managed catch which rejoins the same cache store and return."""
    import json
    import struct
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from .components import encoded_slot, immediate, literal, qualified
    from .player_calls import Operand
    if not flow.eh:
        return primary
    covered = [s for s in flow.eh if s[0]<=flow.pc<s[1]]
    if not covered:
        return primary
    if len(covered)!=1 or not {"resolveMetadata","classAssignable"} <= flow.helpers.keys():
        raise Gap("unresolved native exception landing pad")
    begin,end,pad,action = covered[0]
    if not begin<=alloc_pc<end or not action:
        raise Gap("constructor and original allocation have different handlers")
    l,elf = flow.layout,flow.layout.elf
    at = lambda n:flow.ins.get(pad+4*n)
    addr = lambda n:f"#{pad+4*n:#x}"
    helper = lambda role:("bl",f"#{flow.helpers[role]:#x}")
    checks = {
        0:("cmp","w1, #1"),1:("mov","x20, x0"),2:("b.ne",addr(47)),3:("mov","x0, x20"),
        5:("mov","x20, x0"),8:helper("resolveMetadata"),9:("ldr","x8, [x20]"),10:("ldr","x1, [x8]"),
        11:helper("classAssignable"),12:("tbz","w0, #0, "+addr(36)),16:helper("resolveMetadata"),
        17:helper("objectNew"),18:("cbz","x0, "+addr(44)),19:("mov","x20, x0"),22:helper("resolveMetadata"),
        23:("mov","x1, x0"),24:("mov","x0, x20"),25:("mov","x2, xzr"),26:("bl",f"#{target:#x}"),
        27:("mov","x0, x19"),28:helper("resolveMetadata"),29:("ldr","x8, [x0, #0xb8]"),30:("mov","x0, x19"),
        32:helper("resolveMetadata"),33:("ldr","x8, [x19]"),34:("ldr","x8, [x8, #0xb8]"),
        35:("b",f"#{flow.pc+16:#x}"),36:("mov","w0, #8"),38:("ldr","x8, [x20]"),39:("str","x8, [x0]"),
        42:("mov","x2, xzr"),44:helper("nullException"),45:("mov","x20, x0"),47:("mov","x0, x20"),
    }
    if any(at(n)!=v for n,v in checks.items()) or pad+200!=flow.end:
        raise Gap("unsupported managed exception handler")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    for i,name in {4:"__cxa_begin_catch",13:"__cxa_end_catch",37:"__cxa_allocate_exception",
                   43:"__cxa_throw",46:"__cxa_end_catch",48:"_Unwind_Resume"}.items():
        if at(i)[0]!="bl" or plt_name(elf,decoder,immediate(at(i)[1]))!=name:
            raise Gap("exception runtime symbol mismatch")
    lsda = elf.offset(elf.exception_tables[flow.low],16)
    delta,pos = uleb(elf.data,lsda+2,lsda+16)
    type_end = pos+delta
    size,entries = uleb(elf.data,pos+1,type_end)
    filt,_ = uleb(elf.data,entries+size+action-1,type_end)
    if filt!=1 or at(40)[0]!="adrp" or at(41)[0]!="add" or not at(40)[1].startswith("x1, ") or not at(41)[1].startswith("x1, x1, "):
        raise Gap("unproven C++ catch type")
    field_addr = elf.exception_tables[flow.low] + type_end-lsda-8
    rtti = elf.pointer(field_addr+struct.unpack_from("<q",elf.data,type_end-8)[0])
    if (rtti != immediate(at(40)[1].split(", ")[1])+immediate(at(41)[1].split(", ")[2])
            or elf.name(elf.pointer(rtti+8))!="22Il2CppExceptionWrapper"):
        raise Gap("unexpected thrown wrapper")
    uses = []
    for row in (6,14,20):
        if at(row)[0]!="adrp" or at(row+1)[0]!="ldr":
            raise Gap("unsupported catch operand")
        uses.append(encoded_slot(l,at(row)[1],at(row+1)[1],"x0"))
    (_,catch_tag,catch_idx),(_,type_tag,type_idx),(_,str_tag,str_idx) = uses
    if ((catch_tag,type_tag,str_tag)!=(1,1,5) or l.kind(type_idx)!=allocated
            or l.names[l.kind(catch_idx)]!=("System","Exception") or l.assembly[l.kind(catch_idx)]!="mscorlib"):
        raise Gap("unsupported managed exception filter or fallback type")
    normal = [flow.ins.get(flow.pc+n) for n in (4,8,12,16)]
    if normal[:2]!=[("ldr","x8, [x19]"),("ldr","x8, [x8, #0xb8]")] or normal[2]!=at(31) or normal[2][0]!="str":
        raise Gap("catch writes a different managed cache")
    from .player_flow import MEMORY
    store = MEMORY.fullmatch(normal[2][1])
    if not store or (store[1],store[2]) != ("x20","x8") or normal[3]!=("ldr",normal[2][1].replace("x20,","x0,",1)):
        raise Gap("catch rejoins a different result load")
    saved = flow.read("x19")
    if saved.kind!="slot" or saved.data[1]!=1 or flow.read("x20")!=Operand("allocation",data=(allocated,alloc_pc)):
        raise Gap("unproven cache or allocated-object identity")
    field,_ = flow.get_field(Operand("static",data=l.kind(saved.data[2])),int(store[3] or "0",0))
    if field.kind!=flow.return_kind:
        raise Gap("catch result type differs")
    flow.handled_sites.add((begin,end,pad,action))
    spelling = qualified(l,allocated)
    value = f"nativeValue{flow.counter+1}"
    flow.counter+=1
    flow.lines.extend([f"{spelling} {value};","try","{",f"    {value} = {primary};","}",
                       "catch (global::System.Exception)","{",
                       f"    {value} = new {spelling}({json.dumps(literal(l,str_idx))});","}"])
    return Operand(allocated,value)


def scalar_null_helper(elf, decoder, address):
    """Recognize an LLVM IL2CPP null throw by its factory and C++ throw import."""
    import re
    from .components import immediate

    def body(entry, count):
        extent = elf.extents.get(entry)
        if extent is None or extent[1] != 4 * count or entry in elf.exception_tables:
            return []
        off, size = extent
        return [(op, text) for _, _, op, text in decoder.disasm_lite(elf.data[off:off + size], entry)]

    def follows(entry, fixed, calls):
        instructions = body(entry, len(fixed))
        if len(instructions) != len(fixed):
            return None
        targets = []
        for instruction, expected in zip(instructions, fixed):
            if isinstance(expected, tuple):
                if instruction != expected:
                    return None
            else:
                op, operand = instruction
                if op != expected:
                    return None
                if expected in calls:
                    targets.append(immediate(operand))
        return instructions, targets

    try:
        thunk = follows(address, [("str", "x30, [sp, #-0x10]!"), "bl"], {"bl"})
        if not thunk:
            return False
        wrapper = follows(thunk[1][0], [("sub", "sp, sp, #0x20"), ("stp", "xzr, x30, [sp, #8]"),
                                        ("mov", "x0, sp"), ("str", "xzr, [sp]"), "bl"], {"bl"})
        if not wrapper:
            return False
        dispatch = follows(wrapper[1][0], [("str", "x30, [sp, #-0x10]!"), "bl",
                                           ("mov", "x1, xzr"), "bl"], {"bl"})
        if not dispatch:
            return False
        factory, thrower = dispatch[1]
        factory_body = follows(factory, [("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"),
                                         "bl", "adrp", "adrp", "add", "add", ("mov", "x3, x19"),
                                         ("ldp", "x19, x30, [sp], #0x10"), "b"], set())
        if not factory_body:
            return False
        instructions = factory_body[0]
        for index, register, expected in ((3, "x1", b"System\0"), (4, "x2", b"NullReferenceException\0")):
            page = re.fullmatch(rf"{register}, (#[^,]+)", instructions[index][1])
            add = re.fullmatch(rf"{register}, {register}, (#[^,]+)", instructions[index + 2][1])
            if not page or not add or not elf.constants:
                return False
            literal = immediate(page[1]) + immediate(add[1])
            lo, hi = elf.constants
            if not lo <= literal <= hi - len(expected):
                return False
            offset = elf.offset(literal, len(expected))
            if elf.data[offset:offset + len(expected)] != expected:
                return False
        throw_body = follows(thrower, [("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"),
                                       "bl", ("mov", "w0, #8"), "bl", "adrp", "add", ("mov", "x2, xzr"),
                                       ("str", "x19, [x0]"), "bl"], {"bl"})
        return (throw_body is not None
                and re.fullmatch(r"x1, #[^,]+", throw_body[0][5][1]) is not None
                and re.fullmatch(r"x1, x1, #[^,]+", throw_body[0][6][1]) is not None
                and plt_name(elf, decoder, throw_body[1][1]) == "__cxa_allocate_exception"
                and plt_name(elf, decoder, throw_body[1][2]) == "__cxa_throw")
    except (Gap, ValueError):
        return False


def scalar_exception_escapes(elf, code, pos):
    """A managed exception can exit directly only when native has no handler here."""
    entry = code[0][0]
    if entry not in getattr(elf, "exception_tables", ()):
        return True
    pc = code[pos][0]
    sites = protected_sites(elf, entry, code[-1][0] + 4 - entry)
    return all(not lo <= pc < hi for lo, hi, _, _ in sites)
