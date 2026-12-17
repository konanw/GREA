"""Recognize the two v29 MethodInfo RGCTX setup edges around class initialization."""

from dataclasses import dataclass, replace
import re

SAVED = r"x(?:19|2[0-8])"
SCRATCH = r"x(?:[89]|1[0-7])"
WORD = r"w(?:[89]|1[0-7])"
LIMIT = 21  # Class temporary, an independent field read, and two ADRP/LDR pairs.


@dataclass(frozen=True)
class Guards:
    source: str
    length: int
    calls: tuple[int, int, int]
    pages: tuple[tuple[str, int, str], ...] = ()
    snapshot: tuple[str, str] | None = None


def guards(code):
    """Track independent table and flag registers, retaining interleaved page loads."""
    if len(code) < 13 or code[0][1] != "ldr":
        return None
    first = re.fullmatch(rf"({SCRATCH}), \[({SAVED}), #0x38\]", code[0][2])
    if not first:
        return None
    table, source = first.groups()
    # An independent field snapshot before the first cold arm is executed
    # by the normal memory lowerer. It cannot use the new table as a base.
    scheduled = re.fullmatch(r"([wx](?:19|2[0-8])), \[(x\d+)(?:, #(?:0x[\da-f]+|\d+))?\]", code[1][2])
    if scheduled and code[1][1] in ("ldr", "ldrb"):
        if scheduled[1][1:] == source[1:] or scheduled[2] == table:
            return None
        match = _guards([code[0], *code[2:]], table, source)
        if match is None:
            return None
        return replace(match, length=match.length + 1, calls=tuple(i + 1 for i in match.calls),
                       snapshot=code[1][1:])
    return _guards(code, table, source)


def _guards(code, table, source):
    load = re.fullmatch(rf"(x0|{SCRATCH}), \[{table}\]", code[1][2])
    if not load or code[1][1] != "ldr":
        return None
    klass = load[1]
    temp = klass != "x0"
    move = (("mov", f"x0, {klass}"),) if temp else ()
    restore = (("mov", f"{klass}, x0"),) if temp else ()
    setup = 5 if temp else 4
    join = setup + 1 + len(restore)
    flag = re.fullmatch(rf"({WORD}), \[{klass}, #0x132\]", code[2][2])
    if (not flag or code[2][1] != "ldrb" or flag[1][1:] == klass[1:]
            or code[3][1:] != ("tbnz", f"{flag[1]}, #0, #{code[join][0]:#x}")
            or tuple(i[1:] for i in code[4:setup]) != move or code[setup][1] != "bl"
            or tuple(i[1:] for i in code[setup + 1:join]) != restore):
        return None

    # Before reloading the table the preserved MethodInfo must survive.
    # Afterwards even its register can be reused for a different page.
    extras = []

    def page_loads(start, gap):
        pages = {}
        at = start
        while at < len(code) and code[at][1] == "adrp":
            page = re.fullmatch(rf"({SAVED}), #(0x[\da-f]+|\d+)", code[at][2])
            if (not page or not gap and page[1] == source or page[1] in pages
                    or len(extras) + len(pages) == 2):
                return None
            pages[page[1]] = int(page[2], 0)
            at += 1
        for i, (reg, address) in enumerate(pages.items(), at + gap):
            if i >= len(code):
                return None
            _, op, operands = code[i]
            if op != "ldr" or not re.fullmatch(rf"{reg}, \[{reg}(?:, #(0x[\da-f]+|\d+))?\]", operands):
                return None
            extras.append((reg, address, operands))
        return at, at + gap + len(pages)

    before = page_loads(join, 0)
    if before is None:
        return None
    _, at = before
    init = at + 2 + len(move)
    if len(code) < init + 6:
        return None
    ready = re.fullmatch(rf"({WORD}), \[{klass}, #0xe0\]", code[at][2])
    if (not ready or code[at][1] != "ldr" or ready[1][1:] == klass[1:]
            or code[at + 1][1:] != ("cbnz", f"{ready[1]}, #{code[init + 1][0]:#x}")
            or tuple(i[1:] for i in code[at + 2:init]) != move or code[init][1] != "bl"):
        return None
    reload = re.fullmatch(rf"({SCRATCH}), \[{source}, #0x38\]", code[init + 1][2])
    if not reload or code[init + 1][1] != "ldr":
        return None
    after = page_loads(init + 2, 2)
    if after is None:
        return None
    at, branch = after
    last = branch + 1
    if len(code) <= last:
        return None
    flag = re.fullmatch(rf"({WORD}), \[x0, #0x132\]", code[at + 1][2])
    if (code[at][1:] != ("ldr", f"x0, [{reload[1]}]") or code[at + 1][1] != "ldrb" or not flag
            or code[last - 1][1:] != ("tbnz", f"{flag[1]}, #0, #{code[last][0] + 4:#x}")
            or code[last][1:] != code[setup][1:]):
        return None
    return Guards(source, last + 1, (setup, init, last), tuple(extras))
