"""Zero initialization of fully projected primitive records in an SZARRAY."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior_allocations import HeapCases
from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Value, integer
from grea.recovery.code.arm64.runtime_allocations import emit_allocation, vector_record

from .test_aggregate_abi import RegisteredLayout


def test_record_vector_projects_all_fields_and_validates_heap_width():
    layout = RegisteredLayout()
    lower = SimpleNamespace(layout=layout, fields=set(), types=set(), features=set(), locals=0,
                            local_prefix="v", call_bindings=[])
    kind = ReferenceVector(4)
    regs = {"g0": Value("metadata-array-class", "", 64, address=kind), "g1": integer(3, 32)}
    lines = []
    emit_allocation(lower, 4, 8, "arrayNew", regs, lines)
    assert lines == ["var v1 = new Mixed_T4[3];"]
    assert lower.fields == set(layout.members[4])
    assert regs["g0"].kind == kind and regs["g0"].vector_length == 3
    cases = SimpleNamespace(layout=layout, type_name=layout.type_name)
    spec = HeapCases(cases, ()).type(kind)
    assert spec["width"] == 16
    assert [leaf["offset"] for leaf in spec["record"]["leaves"]] == [0, 4, 8]


@pytest.mark.parametrize("element", [6, 7, 9])
def test_vector_requires_nonoverlapping_naturally_aligned_fields_without_padding(element):
    with pytest.raises(Gap):
        vector_record(RegisteredLayout(), element)


def test_enum_vector_has_exact_underlying_width_and_typed_writes():
    from grea.recovery.code.arm64.lowering import Lowerer
    from .test_methods import definition

    layout = RegisteredLayout(with_holder=True)
    lower = Lowerer(layout, 0, definition(result="void", inputs=()), [], {}, ())
    kind = ReferenceVector(13)
    regs = {"g0": Value("metadata-array-class", "", 64, address=kind), "g1": integer(1, 32)}
    lines = []
    emit_allocation(lower, 4, 8, "arrayNew", regs, lines)
    regs["g2"] = integer(7, 32)
    lower.memory("str", "w2, [x0, #0x20]", regs, lines, frame=None)
    assert lines[0] == "var v1 = new Mode_T13[1];"
    assert "(Mode_T13)" in lines[1]
    spec = HeapCases(SimpleNamespace(layout=layout, type_name=layout.type_name), ()).type(kind)
    assert spec == dict(element="Mode_T13", width=4, size=32)
    layout.members[13] = (layout.members[4][1],)
    with pytest.raises(Gap):
        emit_allocation(lower, 4, 8, "arrayNew",
                        {"g0": Value("metadata-array-class", "", 64, address=kind), "g1": integer(1, 32)}, [])

def test_nested_vector_records_keep_every_path_and_reject_references():
    from grea.recovery.code.arm64.layout import Field

    layout = RegisteredLayout(with_holder=True)
    cases = SimpleNamespace(layout=layout, type_name=layout.type_name)
    spec = HeapCases(cases, ()).type(ReferenceVector(2))
    assert [leaf["path"] for leaf in spec["record"]["leaves"]] == [
        ["First", "A"], ["First", "B"], ["Second", "A"], ["Second", "B"]]
    layout.members[1] = (Field(111, 1, "A", 13, 0), Field(112, 1, "B", "int", 4))
    assert vector_record(layout, 2).size == 16
    layout.members[1] = (Field(111, 1, "A", "object", 0),)
    with pytest.raises(Gap):
        vector_record(layout, 2)
