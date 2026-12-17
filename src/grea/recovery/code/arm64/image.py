"""File-backed ELF addresses, relocations and exact AArch64 unwind extents."""

from bisect import bisect_right
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
from elftools.elf.elffile import ELFFile


class Image:
    def __init__(self, data):
        elf = ELFFile(BytesIO(data))
        if (elf.elfclass, elf.little_endian, elf["e_machine"], elf["e_type"]) != (64, True, "EM_AARCH64", "ET_DYN"):
            raise ValueError("Expected a little-endian AArch64 ELF shared object")
        self.data = data
        self.relro = [(s["p_vaddr"],s["p_vaddr"]+s["p_filesz"]) for s in elf.iter_segments("PT_GNU_RELRO")]
        self.plt = {}
        self.plt_range = (0, 0)
        self.imported_functions = set()
        plt, entries, symbols = (elf.get_section_by_name(n) for n in (".plt",".rela.plt",".dynsym"))
        if plt is not None and entries is not None and symbols is not None:
            self.plt_range = (plt["sh_addr"], plt["sh_addr"] + plt["sh_size"])
            for entry in entries.iter_relocations():
                if entry["r_info_type"] == 1026:
                    symbol = symbols.get_symbol(entry["r_info_sym"])
                    self.plt[entry["r_offset"]] = symbol.name
                    if symbol["st_shndx"] == "SHN_UNDEF" and symbol["st_info"]["type"] == "STT_FUNC":
                        self.imported_functions.add(entry["r_offset"])
        self.segments = sorted((s["p_vaddr"], s["p_vaddr"] + s["p_filesz"], s["p_offset"], s["p_flags"])
                               for s in elf.iter_segments("PT_LOAD") if s["p_filesz"])
        self.writable = [(s["p_vaddr"], s["p_vaddr"] + s["p_filesz"], s["p_vaddr"] + s["p_memsz"])
                         for s in elf.iter_segments("PT_LOAD") if s["p_flags"] & 2]
        self.starts = [s[0] for s in self.segments]
        if any(end > next_start for (_, end, _, _), next_start in zip(self.segments, self.starts[1:])):
            raise ValueError("Overlapping ELF load segments")
        if any(off + end - start > len(data) for start, end, off, _ in self.segments):
            raise ValueError("Truncated ELF load segment")
        self.relocations = {}
        for section in elf.iter_sections():
            if section["sh_type"] == "SHT_RELA" and section["sh_flags"] & 2:
                for addr, info, addend in struct.iter_unpack("<QQq", section.data()):
                    if addr in self.relocations:
                        raise ValueError("Duplicate ELF relocation")
                    self.relocations[addr] = addend if info == 1027 else None
        # Packed relocation formats need a decoder before an address can be
        # proven free of loader writes.
        self.unread_relocations = any(s["sh_type"] in ("SHT_REL", "SHT_RELR", "SHT_ANDROID_RELA", "SHT_ANDROID_REL",
                                                       19, 0x60000001, 0x60000002, 0x6fffff00)
                                      for s in elf.iter_sections())
        self.scalar_sections = [(s["sh_addr"], s["sh_addr"] + s["sh_size"], bool(s["sh_flags"] & 1))
                                for s in elf.iter_sections()
                                if s["sh_type"] == "SHT_PROGBITS" and s["sh_flags"] & 0x406 == 2
                                and any(s.name == prefix or s.name.startswith(prefix + ".")
                                        for prefix in (".rodata", ".srodata", ".data.rel.ro"))]
        rodata = elf.get_section_by_name(".rodata")
        self.constants = None
        if rodata is not None and rodata["sh_flags"] & 3 == 2:
            self.constants = rodata["sh_addr"], rodata["sh_addr"] + rodata["sh_size"]
        hdr = elf.get_section_by_name(".eh_frame_hdr")
        frames = elf.get_section_by_name(".eh_frame")
        if hdr is None or frames is None or hdr.data()[:4] != bytes.fromhex("011b033b"):
            raise ValueError("Unsupported ELF unwind header encoding")
        table, base = hdr.data(), hdr["sh_addr"]
        count = struct.unpack_from("<I", table, 8)[0]
        if count > (len(table) - 12) // 8:
            raise ValueError("Truncated unwind header table")
        self.extents = {}
        self.exception_tables = {}
        supported_cies = set()
        for function, record in struct.iter_unpack("<ii", table[12:12 + count * 8]):
            address, fde = base + function, base + record
            if not frames["sh_addr"] <= fde <= frames["sh_addr"] + frames["sh_size"] - 16:
                raise ValueError("FDE outside unwind section")
            size, cie_delta, delta, length = struct.unpack_from("<IIiI", data, self.offset(fde, 16))
            if size < 12 or fde + size + 4 > frames["sh_addr"] + frames["sh_size"] or fde + 8 + delta != address:
                raise ValueError("Unsupported or invalid FDE")
            cie = fde + 4 - cie_delta
            if cie not in supported_cies:
                if not frames["sh_addr"] <= cie < fde or self.offset(cie, 17) + 17 > len(data):
                    raise ValueError("Invalid unwind CIE address")
                at = self.offset(cie, 17)
                # AArch64 zR CIE, signed PC-relative 32-bit FDE start and u32 range.
                # zPLR additionally specifies an optional personality pointer and LSDA.
                if data[at+4:at+8] != bytes(4) or not self.supported_cie(data, at):
                    raise ValueError("Unsupported unwind CIE encoding")
                supported_cies.add(cie)
            if length:
                aug = self.offset(fde+16,1) if size > 12 else None
                if aug is not None and data[aug]:
                    # The Player backend can interpret LLVM's signed, PC-relative
                    # eight-byte LSDA reference. Other FDE augmentations stay opaque.
                    cie_at = self.offset(cie,17)
                    table_address = None
                    if (data[aug] == 8 and size >= 21 and data[cie_at+8:cie_at+19] == bytes.fromhex("017a504c5200017c1e0b9c")
                            and data[cie_at+27:cie_at+29] == bytes.fromhex("1c1b")):
                        table_address = fde+17 + struct.unpack_from("<q",data,self.offset(fde+17,8))[0]
                    self.exception_tables[address] = table_address
                off = self.offset(address, length, executable=True)
                if address in self.extents and self.extents[address] != (off, length):
                    raise ValueError("Ambiguous method extent")
                self.extents[address] = (off, length)

        self.function_exports = {}
        if symbols is not None:
            for symbol in symbols.iter_symbols():
                address = symbol["st_value"]
                extent = self.extents.get(address)
                if (symbol["st_info"]["type"] == "STT_FUNC" and symbol["st_info"]["bind"] == "STB_GLOBAL"
                        and symbol["st_other"]["visibility"] in ("STV_DEFAULT", "STV_PROTECTED")
                        and isinstance(symbol["st_shndx"], int)
                        and extent is not None and extent[1] == symbol["st_size"]):
                    self.function_exports.setdefault(symbol.name, set()).add(address)

    @staticmethod
    def supported_cie(data, at):
        end = at + 4 + struct.unpack_from("<I", data, at)[0]
        if end > len(data) or data[at+8] != 1:
            return False
        pos = data.find(b"\0", at+9, min(end, at+20))
        augmentation = data[at+9:pos]
        if augmentation not in (b"zR", b"zPLR"):
            return False
        pos += 1
        for _ in range(2):  # code and data alignment LEBs
            while pos < end and data[pos] & 128:
                pos += 1
            pos += 1
        if pos+3 > end or data[pos] != 30:
            return False
        count = data[pos+1]
        return (count < 128 and count > 0 and pos+2+count <= end and data[pos+1+count] == 0x1b
                and (augmentation != b"zR" or count == 1))

    def zero_byte(self, address):
        if any(address - i in self.relocations for i in range(8)):
            return False
        for start, backed_end, end in self.writable:
            if start <= address < end:
                return address >= backed_end or self.data[self.offset(address, 1)] == 0
        return False

    def displaced_load(self, pc, target):
        """Identify an executable unsigned-offset LDR followed by a branch back to pc+4."""
        if target in self.extents or (pc|target)&3 or not -(1<<27)<=pc-target<(1<<27):
            return None
        try:
            offset=self.offset(target,8,executable=True)
        except ValueError:
            return None
        load,back=struct.unpack_from("<II",self.data,offset)
        expected_branch=0x14000000|(((pc-target)//4)&0x03ffffff)
        if load&0xffc00000!=0xf9400000 or (load&31)==31 or (load>>5&31)==31 or back!=expected_branch:
            return None
        return self.data[offset:offset+8]

    def restore_displaced_loads(self, code, targets, decoder, *, decoded=None):
        """Inline only LDR Xt,[Xn,#imm] islands that return to the next PC."""
        evidence = []
        if self.unread_relocations:
            return evidence
        for i, (pc, op, text) in enumerate(code):
            if op != "b" or i + 1 == len(code):
                continue
            target = int(text[1:], 0)
            if code[0][0] <= target <= code[-1][0] or target in targets:
                continue
            raw = self.displaced_load(pc, target)
            if raw is None or any(at in self.relocations for at in range(target - 7, target + 8)):
                continue
            load, = decoder.disasm(raw[:4], pc)
            code[i] = pc, load.mnemonic, load.op_str
            if decoded is not None:
                decoded[i] = load
            evidence.append(dict(pc=pc, rva=target, sha256=sha256(raw).hexdigest()))
        return evidence

    def constant(self, addr, width):
        if self.constants and self.constants[0] <= addr and addr + width <= self.constants[1]:
            off = self.offset(addr, width)
            if not self.segments[bisect_right(self.starts, addr)-1][3] & 2 and not any(
                    addr+i in self.relocations for i in range(-7, width)):
                return int.from_bytes(self.data[off:off+width], "little")
        return None

    def readonly_pointer(self, addr):
        return (not self.unread_relocations and not addr % 8 and self.relocations.get(addr) is not None
                and any(start <= addr and addr + 8 <= end for start, end in self.relro)
                and not any(addr+i in self.relocations for i in range(-7, 8) if i))

    def scalar_data(self, addr, width):
        if self.unread_relocations or width not in (1, 2, 4, 8):
            return None
        for start, end, writable in self.scalar_sections:
            if start <= addr and addr + width <= end:
                break
        else:
            return None
        try:
            off = self.offset(addr, width)
        except ValueError:
            return None
        flags = self.segments[bisect_right(self.starts, addr)-1][3]
        if flags & 1 or not flags & 4:
            return None
        if (writable or flags & 2) and not any(start <= addr and addr + width <= end for start, end in self.relro):
            return None
        if any(addr+i in self.relocations for i in range(-7, width)):
            return None
        return int.from_bytes(self.data[off:off+width], "little")

    def offset(self, address, length, *, executable=False):
        i = bisect_right(self.starts, address) - 1
        if i >= 0:
            start, end, off, flags = self.segments[i]
            if 0 <= length <= end - address and (not executable or flags & 1):
                return off + address - start
        raise ValueError(f"No ELF mapping for {address:#x} and {length} bytes")

    def u64(self, addr):
        return struct.unpack_from("<Q", self.data, self.offset(addr, 8))[0]

    def pointer(self, addr):
        value = self.relocations[addr] if addr in self.relocations else self.u64(addr)
        if value is None or value < 0:
            raise ValueError(f"Unsupported dynamic pointer relocation at {addr:#x}")
        return value

    def table(self, addr, stride):
        count, ptr = self.u64(addr), self.pointer(addr + 8)
        if count:
            self.offset(ptr, count * stride)
        return count, ptr

    def name(self, addr):
        off = self.offset(addr, 1)
        end = self.data.find(b"\0", off, off + 1024)
        if end < 0:
            raise ValueError("Invalid ELF module name")
        self.offset(addr, end - off + 1)
        return self.data[off:end].decode("utf-8")


class RuntimeFunctions:
    """Recognize runtime entry points anchored to exported IL2CPP APIs and exact native shapes."""

    def __init__(self, image):
        self.image = image
        self.decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        self.instructions = lru_cache(maxsize=1024)(self.instructions)
        self.role = lru_cache(maxsize=None)(self.role)
        self.api = lru_cache(maxsize=None)(self.api)

    def instructions(self, address, limit=128):
        offset, size = self.image.extents.get(address, (0, 0))
        if not 0 < size <= limit or size % 4:
            return ()
        code = tuple((op, args) for _, _, op, args in
                     self.decoder.disasm_lite(self.image.data[offset:offset + size], address))
        return code if len(code) * 4 == size else ()

    @staticmethod
    def destination(instruction, opcode):
        op, arg = instruction
        return int(arg[1:], 0) if op == opcode and arg.startswith("#") else None

    def api(self, name):
        exports = self.image.function_exports.get("il2cpp_" + name, ())
        if len(exports) != 1:
            return None
        address, = exports
        code = self.instructions(address)
        target = self.destination(code[0], "b") if len(code) == 1 else None
        return target if target in self.image.extents and target != address else address

    def allocator(self):
        address = self.api("object_new")
        code = self.instructions(address)
        if (len(code) == 8 and code[0] == ("str", "x30, [sp, #-0x10]!")
                and code[2:4] == (("ldr", "x30, [sp], #0x10"), ("ret", ""))):
            # The C API may catch native allocation errors. Bind its successful
            # path's allocator when looking for a codegen thunk.
            return self.destination(code[1], "bl")
        return address

    def exception_factory(self, address):
        code = self.instructions(address)
        if len(code) != 19 or code[:3] != (
                ("stp", "x21, x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"), ("mov", "x19, x3")):
            return False
        lookup, allocate, initialize = self.api("class_from_name"), self.allocator(), self.api("runtime_object_init")
        anchors = lookup, allocate, initialize
        return (None not in anchors and tuple(self.destination(code[i], "bl") for i in (3, 4, 6)) == anchors
                and code[5] == ("mov", "x20, x0")
                and code[7:9] == (("ldr", "x8, [x19, #8]"), ("cbz", f"x8, #{address + 60:#x}"))
                and code[15:] == (("ldp", "x19, x30, [sp, #0x10]"), ("mov", "x0, x20"),
                                  ("ldp", "x21, x20, [sp], #0x20"), ("ret", "")))

    def exception_type(self, address, exception):
        code = self.instructions(address)
        if exception == "NullReferenceException":
            if (len(code) != 5 or code[:4] != (("sub", "sp, sp, #0x20"), ("stp", "xzr, x30, [sp, #8]"),
                    ("mov", "x0, sp"), ("str", "xzr, [sp]"))):
                return False
            address = self.destination(code[4], "bl")
            code = self.instructions(address)
        raise_code = self.instructions(self.api("raise_exception"))
        if (len(raise_code) != 3 or raise_code[:2] != (("str", "x30, [sp, #-0x10]!"), ("mov", "x1, xzr"))
                or len(code) != 4 or code[0] != ("str", "x30, [sp, #-0x10]!") or code[2] != ("mov", "x1, xzr")):
            return False
        raise_target = self.destination(raise_code[2], "bl")
        if raise_target not in self.image.extents or self.destination(code[3], "bl") != raise_target:
            return False
        factory = self.instructions(self.destination(code[1], "bl"))
        if exception == "NullReferenceException":
            if (len(factory) != 10 or factory[:2] != (("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"))
                    or factory[7:9] != (("mov", "x3, x19"), ("ldp", "x19, x30, [sp], #0x10"))):
                return False
            corlib, literals, target = factory[2], factory[3:7], self.destination(factory[9], "b")
        else:
            if (len(factory) != 13 or factory[:3] != (("sub", "sp, sp, #0x20"),
                    ("stp", "xzr, x30, [sp, #8]"), ("str", "xzr, [sp]"))
                    or factory[8] != ("mov", "x3, sp") or factory[10:] != (
                        ("ldr", "x30, [sp, #0x10]"), ("add", "sp, sp, #0x20"), ("ret", ""))):
                return False
            corlib, literals, target = factory[3], factory[4:8], self.destination(factory[9], "bl")
        corlib_target = self.api("get_corlib")
        return (corlib_target is not None and self.destination(corlib, "bl") == corlib_target
                and self.literal_equals(literals[0], literals[2], "x1", "System")
                and self.literal_equals(literals[1], literals[3], "x2", exception)
                and self.exception_factory(target))

    def literal_equals(self, page, add, register, value):
        if not (page[0] == "adrp" and page[1].startswith(register + ", #")
                and add[0] == "add" and add[1].startswith(f"{register}, {register}, #")):
            return False
        address = int(page[1].split("#")[1], 0) + int(add[1].split("#")[1], 0)
        data = value.encode("ascii") + b"\0"
        return self.image.constant(address, len(data)) == int.from_bytes(data, "little")

    def role(self, address):
        from .runtime_atomic import compare_exchange_entry

        code = self.instructions(address)
        if len(code) == 10 and compare_exchange_entry(self.image, address, code):
            return "compareExchangeReference"
        target = self.destination(code[0], "b") if len(code) == 1 else None
        if target is not None:
            code = self.instructions(target)
        if code == (("dmb", "ish"), ("ret", "")):
            return "memoryBarrier"
        if len(code) == 2 and code[0] == ("str", "x30, [sp, #-0x10]!"):
            implementation = self.destination(code[1], "bl")
            for exception in ("NullReferenceException", "IndexOutOfRangeException"):
                if self.exception_type(implementation, exception):
                    return exception
        if target is not None:
            if target == self.allocator():
                return "objectNew"
            for api, role in (("value_box", "box"), ("object_unbox", "unbox")):
                if target == self.api(api):
                    return role
        if (len(code) == 2 and code[0] == ("mov", "w1, w1")
                and (target := self.destination(code[1], "b")) is not None
                and target == self.api("array_new_specific")):
            return "arrayNew"
        return None
