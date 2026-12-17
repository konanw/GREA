"""Require live, exact writable storage for a direct struct receiver."""

from dataclasses import replace
import json
import os
import struct

import pytest

from grea.recovery.code.arm64.array_elements import ArrayData
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer, ManagedAddress, Value
from grea.recovery.code.arm64.receiver_storage import writable_receiver
from grea.recovery.io import sha
from .test_address_arguments import fixture
from .test_global_memory import record_fixture, SLOT
from .test_methods import definition
from .test_open_boundary import ledger, ledger_like
from .test_unused_arguments import default_request


def test_array_receiver_reuses_length_proof():
    layout, targets, _ = fixture()
    lower = Lowerer(layout, 0, definition(), [], targets, ())
    array = Value(ReferenceVector(5), "@data", 64, nonnull=True, minimum_length=1)
    for base in (replace(array, minimum_length=0), replace(array, nonnull=False)):
        with pytest.raises(Gap):
            writable_receiver(lower, Value(ArrayData(base, 5), "", 64), 5, Frame())
    source = Value(ArrayData(array, 5), "", 64)
    assert writable_receiver(lower, source, 3, Frame()) == source
    result = writable_receiver(lower, source, 5, Frame())
    assert result.kind == ManagedAddress(5, "ref") and result.text == "@data[(int)(0u)]"


def test_out_receiver_requires_every_member_on_this_path():
    layout, targets, _ = fixture()
    lower = Lowerer(layout, 0, definition(), [], targets, ())
    frame = Frame()
    source = Value(ManagedAddress(5, "out"), "@result", 64)
    for leaf in layout.value_record(5).leaves:
        assert writable_receiver(lower, source, 5, frame) == source
        frame.writes.add((source.text, leaf.offset))
    assert writable_receiver(lower, source, 5, frame).kind == ManagedAddress(5, "ref")


def test_static_receiver_requires_mutable_exact_record():
    layout = record_fixture()
    layout.types[0]["methodCount"] = 0
    lower = Lowerer(layout, 0, definition(), [], {}, ())
    storage = Value("static-storage", "", 64, address=0, literal_slot=SLOT)
    result = writable_receiver(lower, storage, 2, Frame())
    assert result.text == "Example_T0.@__GreaStatic_0" and result.kind == ManagedAddress(2, "ref")
    assert lower.global_memory.static_fields == {(SLOT, 0, 0)}
    with pytest.raises(Gap):
        writable_receiver(lower, storage, 3, Frame())
    readonly = record_fixture()
    readonly.types[0]["methodCount"] = 0
    readonly.descriptor = lambda i: [(0, 0x120000), (2, 0x110030), (0, 0x80010)][i]
    with pytest.raises(Gap):
        writable_receiver(Lowerer(readonly, 0, definition(), [], {}, ()), storage, 2, Frame())


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn and .NET")
def test_unrelated_x0_requires_all_path_non_observation(tmp_path):
    # One branch returns -w1 and the other returns a constant, both kill the stale x0.
    request, _ = default_request(tmp_path, 0x528000e0, instance=True)
    spec = json.loads(request.read_text())
    path = request.parent / spec["binary"]["path"]
    binary = bytearray(path.read_bytes())
    struct.pack_into("<I", binary, 0x1104, 0x528000a0)
    struct.pack_into("<5I", binary, 0x1120, 0x34000061, 0x4b0103e0, 0xd65f03c0, 0x528000e0, 0xd65f03c0)
    struct.pack_into("<I", binary, 0x2731, 20)
    path.write_bytes(binary)
    spec["binary"]["sha256"] = sha(binary)
    request.write_text(json.dumps(spec))
    pin = sha(request.read_bytes())
    run, suite, out = tmp_path / "run", tmp_path / "suite.json", tmp_path / "diff"
    recover(request, pin, run, closure="open")
    row, = ledger(run)
    assert row["openCallees"] == [dict(methodIndex=1, unusedReceiver=True)]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, steps=[dict(method=0, args=[])] * 3)])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    assert all(r["boundary"][0]["args"] == ["unobservable", "3"] for r in ledger_like(out / "arm64.jsonl"))


@pytest.mark.parametrize("instruction,private,valid", [
    ("bl", True, True), ("b", True, False), ("bl", False, False),
])
def test_mutable_indirect_receiver_requires_whole_parameter(instruction, private, valid):
    from types import SimpleNamespace
    from grea.recovery.code.arm64.address_arguments import value_receiver

    layout, targets, entries = fixture()
    _, caller, _ = entries["ByValueGetter"]
    lower = Lowerer(layout, 0, caller, [(0x2000, instruction, "#0x10cc")], targets, ())
    lower.bindings = SimpleNamespace(open_closure=True)
    # A write through x0 rules out the existing readonly getter proof.
    layout.elf.extents[0x10cc] = (len(layout.elf.data), 8)
    layout.elf.data += struct.pack("<II", 0xb900041f, 0xd65f03c0)
    value = Value(ManagedAddress(5, "byval"), "@p0" if private else "@p0.@field", 64)
    args = lower, targets[0x10cc], 0x10cc, value, Frame(), [], {}
    if valid:
        assert value_receiver(*args, pc=0x2000) == "@p0"
        assert "mutable-indirect-parameter" in lower.features
    else:
        with pytest.raises(Gap):
            value_receiver(*args, pc=0x2000)
