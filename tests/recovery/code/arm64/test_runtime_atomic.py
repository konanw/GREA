"""Atomic calls require a complete exclusive loop and a writable reference field."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.image import Image, RuntimeFunctions
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import ManagedAddress, Value, integer
from grea.recovery.code.arm64.runtime_atomic import emit_compare_exchange
from grea.recovery.code.arm64.scalar_addressing import RebasedAddress
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, make_run
from .test_raise_boundary import fixture
from .test_receiver_classes import fixture as class_fixture


def binary():
    raw = bytearray(elf_fixture())
    # A self-typed field, argument and result. Compare against null, returning
    # the old reference. The helper has an FDE but no MethodDef.
    struct.pack_into("<I", raw, 0x2418, 0x12 << 16)
    struct.pack_into("<Q", raw, 0x2388, 0x4180)
    struct.pack_into("<3I", raw, 0x1100, 0xaa1f03e2, 0x91004000, 0x14000006)
    struct.pack_into("<I", raw, 0x2720, 12)
    struct.pack_into("<10I", raw, 0x1120, 0xaa0003e8, 0xc85ffd00, 0xeb02001f, 0x54000081,
                     0xc809fd01, 0x35ffff89, 0x14000002, 0xd5033f5f, 0xd5033bbf, 0xd65f03c0)
    struct.pack_into("<I", raw, 0x2731, 40)
    return bytes(raw)


@pytest.mark.parametrize("fault", [None, *range(10), "reloc", "handler", "writable"])
def test_recognize_only_exact_atomic_body(fault):
    raw = bytearray(binary())
    if isinstance(fault, int):
        struct.pack_into("<I", raw, 0x1120 + fault * 4, 0xd503201f)
    if fault == "writable":
        struct.pack_into("<I", raw, 68, 7)
    image = Image(bytes(raw))
    if fault == "reloc":
        image.relocations[0x411c] = 0
    if fault == "handler":
        image.exception_tables[0x4120] = None
    role = RuntimeFunctions(image).role(0x4120)
    assert role == ("compareExchangeReference" if fault is None else None)


@pytest.mark.parametrize("fault", [None, "unaligned", "unknown", "readonly", "initonly", "partial", "aliased",
                                   "scalar", "empty"])
def test_atomic_operands_require_one_aligned_field_and_full_references(fault):
    lower, _ = fixture()
    base = Value(0, "owner", 64, nonnull=fault != "unknown")
    location = RebasedAddress(base, 57 if fault == "unaligned" else 56)
    if fault == "readonly":
        location = ManagedAddress("object", "in", (base, 56))
    if fault == "initonly":
        lower.layout.descriptor = lambda _: (0, 0x120020)
    if fault == "aliased":
        lower.layout.field_map = lambda _: {56: None}
    value = Value(0, "" if fault == "empty" else "item", 64, defined_low=32 if fault == "partial" else 0)
    if fault == "scalar":
        value = integer(1, 64)
    regs = dict(g0=Value(location, "", 64), g1=value, g2=integer(0, 64))
    lines = []
    if fault:
        with pytest.raises(Gap):
            emit_compare_exchange(lower, 0x1000, 0x1100, regs, lines)
        assert not lines
    else:
        emit_compare_exchange(lower, 0x1000, 0x1100, regs, lines)
        assert "Interlocked.CompareExchange(ref owner.@trace, item, null)" in lines[0]
        assert regs["g0"].kind == "object" and "g1" not in regs


def test_exact_nominal_guard_requires_a_published_class_and_a_proven_base():
    lower, frame, regs = class_fixture()
    lower.code[7] = 0x101c, "cmp", "x9, x8"
    lines = lower.path(7, regs, None, 0, frame)
    assert "GetType() == typeof(Leaf_T2)" in lines[0]
    assert "((Leaf_T2)(@arg)).@number" in lines[2]
    assert lower.receiver_bases == {2: 1, 1: 0}
    lower.layout.signature_registration.parent = lambda owner: "object"
    with pytest.raises(Gap):
        lower.path(7, regs, None, 0, frame)
    frame.initialized = set()
    with pytest.raises(Gap):
        lower.path(7, regs, None, 0, frame)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_atomic_success_then_failed_comparison_return_original_reference(tmp_path):
    request, pin = make_run(tmp_path, binary())
    run = tmp_path / "closed"
    recover(request, pin, run)
    row = json.loads((run / "methods.jsonl").read_text().splitlines()[0])
    assert "atomic-reference-compare-exchange" in row.get("features", ()), row
    objects = {key: dict(typeIndex=0, fields={"0": None}) for key in ("owner", "item")}
    steps = [dict(method=0, receiver="owner", args=[{"object": name}]) for name in ("item", "owner")]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=True,
                                     sequences=[dict(objects=objects, steps=steps)])))
    out = tmp_path / "diff"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()))
    assert result["status"] == "matched", result
    first, second = map(json.loads, (out / "arm64.jsonl").read_text().splitlines())
    assert first["result"] != second["result"]
    assert first["objects"] == second["objects"]
