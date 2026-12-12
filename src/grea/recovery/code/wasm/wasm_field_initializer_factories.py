"""Project an already typed, straight-line constructor prefix into static field factories."""

import re

from .wasm_component_initializers import STORE, TEMP, component, partition
from .wasm_state_ir_values import csharp_type


STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
LOCAL = re.compile(r"(?<![\w.@])grea\w+\b")
FRAME = re.compile(r"(grea(?:FrameWord|Slot)\d+) = (.+);")
PACKED = re.compile(r"ulong (greaPacked\d+) = (.+);")
MUTATION = re.compile(r"(grea\w+)(?:(?:\[\d+\](?:\.@\w+)*|\.@\w+) = .+|\.@\w+\(.*\));")


def _expression(expression, defined):
    tokens = STRING.sub('""', expression)
    tokens = re.sub(r"([,{]\s*)@\w+(?= = )", r"\1", tokens)
    if (not set(LOCAL.findall(tokens)) <= defined
            or re.search(r"\b(?:this|base|ref|in|out)\b|(?<![\w.])@\w+|;", tokens)):
        raise ValueError("Pre-base factory reads external instance, parameter or local state")


def _entry(field, lines, statements, result):
    index = field["metadataFieldIndex"]
    name = field["target"]
    return dict(name=name, expression=f"GreaInitializeField{index}()", metadataFieldIndex=index,
                valueInitialization=[*statements, f"return {result};"], sourceLines=lines)


def _factory(field, lines, frame_types):
    """Each temporary belongs to this factory. Keep evaluations and writes in source order."""
    defined, fresh = set(), set()
    statements = []
    for line in lines[:-1]:
        if temp := TEMP.fullmatch(line) or PACKED.fullmatch(line):
            name, expression = temp.groups()
            _expression(expression, defined)
            if name in defined:
                raise ValueError("Repeated pre-base factory local")
            defined.add(name)
            if (re.fullmatch(r"grea(?:Object|Array)\d+", name) and expression.startswith("new ")
                    or expression in fresh):
                fresh.add(name)
        elif frame := FRAME.fullmatch(line):
            name, expression = frame.groups()
            _expression(expression, defined)
            if name not in frame_types:
                raise ValueError("Pre-base factory frame word lacks a private typed cell")
            if name not in defined:
                line = f"{frame_types[name]} {line}"
                defined.add(name)
        elif mutation := MUTATION.fullmatch(line):
            if mutation[1] not in fresh:
                raise ValueError("Pre-base factory mutation lacks a newly constructed receiver")
            _expression(line[:-1], defined)
        else:
            raise ValueError("Pre-base factory contains an independent effect")
        statements.append(line)
    result = STORE.fullmatch(lines[-1])[3]
    _expression(result, defined)
    return _entry(field, lines, statements, result), defined


def _collapse_mutations(lines, owners, frame_types):
    """Keep contiguous field-local construction opaque to the field-order scheduler."""
    collapsed, pending, factories = [], [], {}
    for line in lines:
        pending.append(line)
        store = STORE.fullmatch(line)
        if store is None:
            continue
        if any(not TEMP.fullmatch(row) for row in pending[:-1]):
            if store[2] or store[1] not in owners:
                raise ValueError("Pre-base factory has no whole destination field")
            field = owners[store[1]]
            factory, defined = _factory(field, pending, frame_types)
            if store[1] in factories:
                raise ValueError("Repeated pre-base factory destination")
            factories[store[1]] = factory, defined
            collapsed.append(f"this.@{store[1]} = {factory['expression']};")
        else:
            collapsed.extend(pending)
        pending = []
    if pending:
        raise ValueError("Pre-base factory has effects after its last field store")
    return collapsed, factories


def field_factories(lines, fields, owner_index, frame_types):
    owners = {f["target"]: f for f in fields.values() if f.get("target")}
    for line in lines:
        if store := STORE.fullmatch(line):
            field = owners.get(store[1], {})
            index = field.get("metadataFieldIndex")
            if (type(owner_index) is not int or field.get("declaringTypeIndex") != owner_index
                    or type(index) is not int or index < 0 or not csharp_type(field.get("type", ""))
                    or any(field.get(flag) for flag in ("sourceExplicitLayout", "targetApiAdapter",
                           "getter", "setter", "accessViaSourceSetter", "callSetter", "eventBackingField"))):
                raise ValueError("Pre-base factory destination lacks a direct owner field")
    collapsed, factories = _collapse_mutations(lines, owners, frame_types)
    result, moved = [], set()
    for field, group in partition(collapsed, fields, schedule=True):
        name = field["target"]
        if name in factories:
            entry, defined = factories[name]
            if len(group) != 1:
                raise ValueError("Pre-base factory destination has another store")
        elif value := component(field, group):
            entry, defined = value
        elif len(group) == 1:
            expression = STORE.fullmatch(group[0])[3]
            _expression(expression, set())
            entry, defined = dict(name=name, expression=expression), set()
        else:
            entry, defined = _factory(field, group, {})
        if moved & defined & frame_types.keys():
            raise ValueError("Pre-base factory frame word crosses a field store")
        moved.update(defined)
        result.append(entry)
    if not result:
        raise ValueError("Pre-base factory has no destination field")
    return result, moved
