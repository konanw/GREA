"""Model non-escaping AAPCS64 stack spills for direct calls."""
import re

from .layout import Gap
from .stack_fragments import preserved_slots


class Frame:
    def __init__(self):
        self.sp = 0
        self.stack_epoch = 0
        self.guard = None
        self.slots = {}
        self.incoming = {}
        self.initialized = frozenset()
        self.writes = set()
        self.switch_bound = None

    def copy(self):
        other = Frame()
        other.sp, other.slots = self.sp, self.slots.copy()
        other.stack_epoch = self.stack_epoch
        other.guard = self.guard
        other.incoming = self.incoming
        other.initialized = self.initialized
        other.writes = self.writes.copy()
        other.switch_bound = self.switch_bound
        return other

    def adjust(self, amount):
        new = self.sp + amount
        if not -65536 <= new <= 0 or new % 16:
            raise Gap("unproven stack frame")
        if amount > 0:
            self.slots = {k: v for k, v in self.slots.items() if k[0] >= new}
        if amount:
            self.stack_epoch += 1
        self.sp = new

    def access(self, op, text, regs, key, width, read=None, *, vector=None, load=None):
        match = re.fullmatch(r"([wxsdq]\d+)(?:, ([wxsdq]\d+))?, \[sp(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\](!)?(?:, #(-?(?:0x[0-9a-f]+|\d+)))?", text)
        if not match:
            raise Gap("unsupported stack access")
        first, second, immediate, pre, post = match.groups()
        if bool(second) != (op in ("stp", "ldp")) or (second and second[0] != first[0]) or (pre and post):
            raise Gap("stack operation width")
        disp = int(immediate or "0", 0)
        if pre:
            self.adjust(disp)
        addr = self.sp if pre else self.sp + disp
        for reg in [first] + ([second] if second else []):
            self.check_guard(addr, 16 if reg.startswith("q") else width(reg) // 8)
            if reg.startswith("q"):
                if vector is None:
                    raise Gap("unsupported stack access")
                vector(self, op, addr, regs, key(reg))
                addr += 16
                continue
            n = width(reg) // 8
            if op.startswith("st"):
                value = regs.get(key(reg))
                if value is not None and value.width != n*8:
                    if read is None:
                        raise Gap("stack spill width")
                    value = read(reg)
                    if value.width != n*8:
                        raise Gap("stack spill width")
                self.store_slot(addr, n, value)
            else:
                value = load(self, addr, n, reg) if load else self.load_slot(addr, n)
                if value is None:
                    regs.pop(key(reg), None)
                else:
                    regs[key(reg)] = value
            addr += n
        if post:
            self.adjust(int(post, 0))

    def check_guard(self, address, size):
        if self.guard and any(address < slot + 8 and slot < address + size for slot in self.guard.slots):
            raise Gap("private stack access overlaps stack protector")

    def store_slot(self, address, size, value):
        self.check_guard(address, size)
        if not self.sp <= address <= -size:
            raise Gap("stack access outside private frame")
        self.slots = preserved_slots(self.slots, address, address + size)
        self.slots[address, size] = value

    def load_slot(self, address, size):
        self.check_guard(address, size)
        slot = (address, size)
        if slot in self.incoming:
            return self.incoming[slot]
        if not self.sp <= address <= -size:
            raise Gap("stack access outside private frame")
        if slot not in self.slots:
            raise Gap("uninitialized or overlapping stack slot")
        return self.slots[slot]


class PlayerFrame(Frame):
    """Keep overlapping constant spills and typed non-escaping stack values."""
    def store(self,address,size,value):
        from .player_calls import number
        if not self.sp<=address<=-size:
            raise Gap("Player stack write outside frame")
        end = address+size
        updated = self.slots.copy()
        for (pos,n),item in self.slots.items():
            if pos+n<=address or pos>=end:
                continue
            del updated[pos,n]
            if address<=pos and pos+n<=end:
                continue
            if item is not None and item.kind in ("enumerator","listEnumerator"):
                # A reused spill no longer carries a complete managed enumerator.
                continue
            if item is None or item.kind!="bits":
                raise Gap("partial overwrite of nonconstant stack value")
            for a in range(pos,pos+n):
                if a<address or a>=end:
                    updated[a,1] = number(item.data >> (8*(a-pos)),8)
        if value.kind=="bits":
            for i in range(size):
                updated[address+i,1] = number(value.data>>(8*i),8)
        else:
            updated[address,size] = value
        self.slots = updated

    def load(self,address,size):
        from .player_calls import number
        existing = self.slots.get((address,size))
        if existing is not None:
            return existing
        value=0
        for i in range(size):
            byte=self.slots.get((address+i,1))
            if byte is None or byte.kind!="bits":
                raise Gap("unproven stack value")
            value |= byte.data << (8*i)
        return number(value,size*8)

    def copy(self):
        other=PlayerFrame()
        other.sp,other.slots = self.sp,self.slots.copy()
        return other
