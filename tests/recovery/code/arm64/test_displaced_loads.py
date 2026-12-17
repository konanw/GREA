"""The native path through a linker load island must still perform the load."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, make_run
from .test_open_boundary import ledger


def island(tmp_path, back=0x17ffffc0):
    binary = bytearray(elf_fixture())
    # B 0x4200; ADD X2,X2,X1; STR X2,[X0,#16]; MOV X0,X2; RET
    struct.pack_into("<5I", binary, 0x1100, 0x14000040, 0x8b010042, 0xf9000802, 0xaa0203e0, 0xd65f03c0)
    struct.pack_into("<2I", binary, 0x1200, 0xf9400802, back)  # LDR X2,[X0,#16]; B 0x4104
    struct.pack_into("<I", binary, 0x2418, 10 << 16)  # Int64
    return make_run(tmp_path, binary)


def test_only_the_exact_return_pc_is_a_load(tmp_path):
    request, pin = island(tmp_path, 0x17ffffc2)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open", diagnose_all_blockers=True)
    row = ledger(run)[0]
    assert "displacedLoads" not in row
    assert row["reason"] == "unbound or shared direct call"


def test_island_is_lowered_as_a_checked_field_read(tmp_path):
    request, pin = island(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run)
    row = ledger(run)[0]
    assert row["status"] == "generated"
    assert row["displacedLoads"] == [dict(pc=0x4100, rva=0x4200, sha256=sha(
        (tmp_path / "libil2cpp.so").read_bytes()[0x1200:0x1208]))]
    assert "field-read" in row["features"] and row["fields"] == [0]


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_unicorn_executes_the_original_island(tmp_path):
    request, pin = island(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run)
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(
        objects={"counter": dict(typeIndex=0, fields={"0": "1200000001"})},
        steps=[dict(method=0, receiver="counter", args=[v]) for v in ("1", "ffffffffffffffff", "77")])])))
    result = verify(request, pin, run, tmp_path / "diff", suite=suite, expected_suite=sha(suite.read_bytes()))
    assert result["status"] == "matched"
