"""Bind address-suite entry values without boxing by-value records as heap receivers."""

import re

from .behavior_records import record_description
from .closed_values import closed_value
from .layout import Gap


def inline_record(cases, kind, *, result=False, heap=False):
    """Keep previously supported address fixtures, including their HFA result format."""
    layout = cases.layout
    if not closed_value(layout, kind):
        if not isinstance(kind, int) or layout.bits[kind] & 3 != 1:
            return None
        record = layout.value_record(kind)
        if record.register_layout:
            if result and record.hfa:
                return None
            if not result and not heap and (record.hfa or record.size > 16):
                return None
    shape = record_description(layout, kind, namespace=cases.namespace)
    if not set(shape["fieldIndices"]) <= cases.projected_fields:
        raise Gap("Root record lacks a complete managed field projection")
    return shape


def root_references(args, binding):
    """Find all named objects reachable from a root, including record leaves."""
    for i, (value, kind) in enumerate(zip(args, binding["args"])):
        if kind == "record":
            for leaf in binding["argumentRecords"][str(i)]["leaves"]:
                if leaf["kind"].startswith("ref:") and value[leaf["key"]] is not None:
                    yield value[leaf["key"]]
        elif isinstance(kind, dict):
            if kind["abi"] != "slot":
                yield value["object"]
            elif kind["kind"].startswith("ref:") and value["value"] is not None:
                yield value["value"]
        elif kind.startswith("ref:") and value is not None:
            yield value


def root_arguments(cases, binding, inputs, objects):
    """A named ref/out slot is local to one invocation, independent of its pointee."""
    slots, args = {}, []
    for i, (kind, value) in enumerate(zip(binding["args"], inputs, strict=True)):
        if not isinstance(kind, dict) or kind["abi"] != "slot":
            record = binding.get("argumentRecords", {}).get(str(i))
            args.append(cases.fixture_value(value, kind, objects, record))
            continue
        if kind["kind"] == "int" and isinstance(value, str):
            # Old ref-int steps supply only initial bits, always with independent storage.
            label, initial = i, value
        elif (isinstance(value, dict) and value.keys() == {"slot", "value"} and
              isinstance(value["slot"], str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value["slot"])):
            label, initial = value["slot"], value["value"]
        else:
            raise ValueError("Expected a named byref slot and its initial value")
        initial = cases.fixture_value(initial, kind["kind"], objects)
        first, shape, bits = slots.setdefault(label, (i, kind, initial))
        if shape != kind or bits != initial:
            raise ValueError("Aliased slots require identical element types and initial values")
        args.append(dict(slot=first, value=initial))
    return args
