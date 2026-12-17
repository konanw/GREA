"""A selected constructor body must not displace a fresh proxy's native binding."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64 import host_allocation
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.report import report
from grea.recovery.io import sha

from .test_delegate_construction import request_with_constructor
from .test_open_boundary import ledger, ledger_like


def host_request(tmp_path, monkeypatch):
    request, _ = request_with_constructor(tmp_path, monkeypatch)
    spec = json.loads(request.read_text())
    spec["methodIndices"] = [0, 2]
    binary = bytearray((tmp_path / "binary").read_bytes())
    raw = bytearray((tmp_path / "metadata").read_bytes())
    methods, types = (struct.unpack_from("<I", raw, 8 + i * 8)[0] for i in (5, 19))
    # Reuse the guarded allocation, but give the class a non-delegate base
    # and a direct void constructor taking one object.
    struct.pack_into("<i", raw, types + 16, -1)
    struct.pack_into("<4H", raw, methods + 64 + 24, 0x1806, 0, 65535, 1)
    struct.pack_into("<2I", binary, 0x1100 + 17 * 4, 0xaa1f03e2, 0xaa1f03e3)
    struct.pack_into("<I", binary, 0x2731, 12)
    struct.pack_into("<III", binary, 0x1180, 0xb4000041, 0xd65f03c0, 0xd65f03c0)
    # The registered engine chain is tested separately in test_guarded_allocations.
    monkeypatch.setattr(host_allocation, "engine_instance", lambda layout, owner: owner == 0)
    for key, data in (("binary", binary), ("metadata", raw)):
        (tmp_path / key).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


def test_host_site_keeps_its_own_boundary(tmp_path, monkeypatch):
    request, pin = host_request(tmp_path, monkeypatch)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    caller, ctor = ledger(run)
    assert ctor["status"] == "generated", ctor
    assert caller.get("openCallees") == [dict(methodIndex=2, hostConstructor=True)], caller
    assert "HostConstructorMethodDef_2(v1, null)" in (run / caller["source"]).read_text()
    report(run, tmp_path / "report")


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn and .NET")
def test_host_constructor_identity_and_failure(tmp_path, monkeypatch):
    request, pin = host_request(tmp_path, monkeypatch)
    run, suite, out = tmp_path / "run", tmp_path / "suite.json", tmp_path / "diff"
    recover(request, pin, run, closure="open")
    step = dict(method=0, args=[])
    key = "HostConstructorMethodDef_2"
    throwing = dict(step, boundaryOutcomes={key: [dict(exception="InvalidOperationException")]})
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, typedHeap=True, steps=[step, step, throwing])])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    rows = ledger_like(out / "arm64.jsonl")
    assert [len(r["boundary"]) for r in rows] == [1, 1, 1]
    assert rows[-1]["exception"] == "InvalidOperationException"
