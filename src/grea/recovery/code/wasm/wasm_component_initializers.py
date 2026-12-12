"""Keep ordered pre-base struct stores and their shared SSA values in one field initializer."""

import re
from collections import defaultdict

from .wasm_state_methods import MEMORY


STORE = re.compile(r"this\.@(\w+)(?:\.@(\w+))? = (.+);")
TEMP = re.compile(r"var (grea\w+) = (.+);")
SSA = re.compile(r"\bgrea\w+\b")
NUMBER = re.compile(r"-?(?:0[xX][0-9a-fA-F]+|[0-9]+)(?:UL|U|L|[ulf])?\Z", re.I)
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
PRIMITIVE = r"(?:s?byte|u?short|u?int|u?long|float|double|char|bool)"
BIT_CAST = r"System\.BitConverter\.(?:Int32BitsToSingle|SingleToInt32Bits)"
SCALAR_TOKEN = re.compile(r"\b(?:" + BIT_CAST + r"(?=\()|unchecked(?=\()|" + PRIMITIVE +
                          r"|true|false)\b|\b(?:0[xX][0-9a-fA-F]+|[0-9]+)(?:UL|ul|[ULulf])?\b")


def _scalar(expr, numbers):
    substituted = SSA.sub(lambda m: "0" if m[0] in numbers else m[0], expr)
    substituted = re.sub(r"(?:^|(?<=\())-(?=[0-9])", "", substituted)
    # No user conversion, member read, division, checked overflow, array access or call.
    return re.fullmatch(r"(?:[\s()&|^~]|<<|>>|!=|==)*", SCALAR_TOKEN.sub("", substituted)) is not None


def _enum_literal(expr, owner):
    """`unchecked((E)(n))` stored into a field declared as the enum E converts a literal: no user code runs."""
    return bool(owner and owner.get("enumUnderlying") and owner.get("type") and
                re.fullmatch(r"unchecked\(\(" + re.escape(owner["type"]) + r"\)\(-?[0-9]+\)\)", expr))


def _enum_scalar(expr, owner, numbers):
    if not owner.get("enumUnderlying"):
        return False
    cast = "unchecked((" + owner["type"] + ")"
    return expr.startswith(cast) and _scalar("unchecked((int)" + expr[len(cast):], numbers)


def _primitive_result(expr):
    # A potentially effectful operand of an explicit outer primitive cast still produces
    # a primitive. A later read of that SSA value can participate in nonthrowing bit work.
    if not re.match(r"(?:unchecked\(\(" + PRIMITIVE + r"\)|" + BIT_CAST + r"\()", expr):
        return False
    depth = 0
    for pos in range(expr.index("("), len(expr)):
        depth += (expr[pos] == "(") - (expr[pos] == ")")
        if depth == 0:
            return pos == len(expr) - 1
    return False


def _scheduled_groups(lines, owners, order, *, allow_factories=False):
    """Keep each field store on the same side of every potentially observable evaluation."""
    uses = defaultdict(set)
    definitions, numbers, constants = {}, set(), set()
    potential, before_store, members = [], {}, {}
    tagged = []
    source_ranges = []
    for field in order:
        owner = owners[field]
        start = owner.get("offset")
        parts = owner.get("components") or {0: owner}
        if type(start) is not int or start < 0 or owner.get("getter") or owner.get("setter"):
            raise ValueError("Pre-base field order lacks disjoint native storage")
        for offset, item in parts.items():
            info = MEMORY.get(item["storage"])
            if type(offset) is not int or offset < 0 or not info or item.get("getter") or item.get("setter"):
                raise ValueError("Pre-base field order lacks a native component width")
            source_ranges.append((start + offset, start + offset + (1 << info[1])))
    ranges = sorted(source_ranges)
    if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
        raise ValueError("Pre-base field order overlaps native storage")
    for at, line in enumerate(lines):
        temp = TEMP.fullmatch(line)
        store = None if temp else STORE.fullmatch(line)
        expr = temp[2] if temp else store[3]
        refs = set(SSA.findall(expr))
        if not refs <= definitions.keys():
            raise ValueError("Pre-base field order reads an unbound value")
        pure_number = _scalar(expr, numbers) or (store is not None and not store[2] and _enum_literal(expr, owners.get(store[1])))
        if allow_factories and store is not None and not store[2]:
            pure_number = pure_number or _enum_scalar(expr, owners[store[1]], numbers)
        # Bare strings here are already-resolved IL2CPP literal loads. Their metadata guard
        # ran before the prefix, so using a literal cannot run user code or read a mutable cell.
        literal_string = allow_factories and STRING.fullmatch(expr) is not None
        if not pure_number and not literal_string and expr not in definitions and expr != "null":
            potential.append(at)
        if temp:
            name = temp[1]
            if name in definitions:
                raise ValueError("Repeated pre-base SSA definition")
            if pure_number or _primitive_result(expr):
                numbers.add(name)
            if NUMBER.fullmatch(expr) or expr in constants or expr in ("true", "false", "null"):
                constants.add(name)
            definitions[name] = at
            tagged.append((name, refs))
        else:
            members[at] = {store[1]}
            before_store[at] = len(potential)
            tagged.append((None, refs))
    # Trace each store's operands backwards. Only literal constants may be duplicated
    # into separate initializers. Every other evaluation retains a single owner.
    for at in reversed(range(len(tagged))):
        name, refs = tagged[at]
        if name is not None:
            destinations = uses[name]
            if not destinations or len(destinations) > 1 and name not in constants:
                raise ValueError("Pre-base field order shares or drops a nonliteral value")
            members[at] = destinations
        for ref in refs:
            uses[ref].update(members[at])
    groups = {field: [] for field in order}
    for at in range(len(lines)):
        for field in members[at]:
            groups[field].append(at)
    effects = set(potential)
    seen = []
    for field in order:
        indices = groups[field]
        if (not allow_factories and not any((m := STORE.fullmatch(lines[i])) and m[2] for i in indices)
                and sum(i in effects for i in indices) > 1):
            raise ValueError("Pre-base field order has multiple observable scalar evaluations")
        for at in indices:
            if at in effects:
                seen.append(at)
            if at in before_store and before_store[at] != len(seen):
                raise ValueError("Pre-base field order crosses an observable evaluation")
    if seen != potential:
        raise ValueError("Pre-base field order changes observable evaluations")
    return [(owners[field], [lines[i] for i in groups[field]]) for field in order]


def partition(lines, fields, *, schedule=False):
    """Each initializer may only consume values defined inside its own original group."""
    if not schedule and not any((match := STORE.fullmatch(line)) and match[2] for line in lines):
        return None
    owners = {f["target"]: f for f in fields.values() if "target" in f}
    groups, pending, seen, interleaved = [], [], set(), False
    for line in lines:
        if TEMP.fullmatch(line):
            pending.append(line)
            continue
        match = STORE.fullmatch(line)
        if not match or match[1] not in owners:
            raise ValueError("Pre-base component initialization contains an independent effect")
        name = match[1]
        if not groups or groups[-1][0] != name:
            if name in seen:
                # LLVM may interleave the component stores of several value fields. The scheduler
                # regroups them by data dependence and rejects any reordered observable evaluation.
                interleaved = True
            else:
                groups.append((name, []))
                seen.add(name)
        if not interleaved:
            groups[-1][1].extend([*pending, line])
        pending.clear()
    if pending:
        raise ValueError("Unused values after pre-base component stores")
    indices = [owners[name].get("metadataFieldIndex") for name, _ in groups]
    if any(type(i) is not int or i < 0 for i in indices) or len(set(indices)) != len(indices):
        raise ValueError("Pre-base stores differ from the field declaration order")
    if schedule or interleaved or indices != sorted(indices):
        return _scheduled_groups(lines, owners, [name for _, (name, _) in sorted(zip(indices, groups))],
                                 allow_factories=schedule)
    return [(owners[name], group) for name, group in groups]


def component(field, lines):
    """Render a private static value factory, retaining each original evaluation exactly once."""
    if not any((store := STORE.fullmatch(line)) and store[2] for line in lines):
        return None
    layout = field.get("components") or {}
    members = {
        v["target"]
        for v in layout.values()
        if v.get("target") and not v.get("getter") and not v.get("sourceFieldReadonly")
    }
    if (
        not members
        or len(members) != len(layout)
        or not re.fullmatch(r"[A-Za-z_]\w*(?:\.\w+)*", field.get("type", ""))
    ):
        raise ValueError("Pre-base struct components or type are unproved")
    body, assigned, defined, used = [], set(), set(), set()
    for line in lines:
        temp = TEMP.fullmatch(line)
        store = STORE.fullmatch(line)
        expr = temp[2] if temp else store[3]
        uses = set(re.findall(r"\bgrea\w+", expr))
        if not uses <= defined or re.search(r"\b(?:this|base)\b|(?<![\w.])@\w+|[;{}]", expr):
            raise ValueError("Pre-base component initializer reads external instance or temporary state")
        used.update(uses)
        if temp:
            if temp[1] in defined:
                raise ValueError("Repeated pre-base SSA definition")
            defined.add(temp[1])
            body.append(line)
        else:
            if store[1] != field["target"] or store[2] not in members - assigned:
                raise ValueError("Pre-base component store differs from registered layout")
            assigned.add(store[2])
            body.append("value.@" + store[2] + " = " + expr + ";")
    if assigned != members or used != defined:
        raise ValueError("Incomplete pre-base component initialization")
    return dict(
        name=field["target"],
        expression="GreaInitializeField" + str(field["metadataFieldIndex"]) + "()",
        metadataFieldIndex=field["metadataFieldIndex"],
        resultType=field["type"],
        componentInitialization=body,
        sourceLines=lines,
    ), defined
