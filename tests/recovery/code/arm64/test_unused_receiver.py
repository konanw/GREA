"""The missing instance operand must be dead on every native entry path."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64 import unused_arguments
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.unused_receiver import overwritten_before_read
from grea.recovery.io import sha

from .test_open_boundary import ledger, ledger_like, request_with_call


@pytest.mark.parametrize("last", [
    ("movk", "w0, #1"), ("ldr", "x0, [x0]"), ("cmp", "w0, #0"), ("str", "w0, [sp]"),
    ("cbnz", "x0, #0x1004"), ("bl", "#0x2000"), ("ret", ""), ("b", "#0x1000"),
    ("b", "#0x2000"), ("add", "x1, x2, x0"), ("br", "x9"), ("svc", "#0"),
])
def test_reject_one_path_using_the_receiver_or_escaping_before_definition(last):
    code = [("cbz", "x1, #0x1008"), ("mov", "w0, w1"), last, ("mov", "x0, x1")]
    assert not overwritten_before_read(code, 0x1000)
    code[2] = "ldr", "x0, [x2]"
    assert overwritten_before_read(code, 0x1000)


def unused_call(tmp_path):
    request, _ = request_with_call(tmp_path)
    spec = json.loads(request.read_text())
    metadata = tmp_path / "metadata.dat"
    raw = bytearray(metadata.read_bytes())
    start = struct.unpack_from("<I", raw, 8 + 5 * 8)[0]
    struct.pack_into("<H", raw, start + 32 + 24, 0)  # Instance method with an int in w1.
    metadata.write_bytes(raw)
    binary = tmp_path / "libil2cpp.so"
    data = bytearray(binary.read_bytes())
    # Clobber the caller's receiver. The callee overwrites w0 before reading it.
    struct.pack_into("<I", data, 0x1104, 0xAA1F03E0)
    struct.pack_into("<II", data, 0x1120, 0x2A0103E0, 0xD65F03C0)
    struct.pack_into("<I", data, 0x2700 + 20 + 17 + 12, 8)
    binary.write_bytes(data)
    spec["metadata"]["sha256"] = sha(raw)
    spec["binary"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


def without_self(monkeypatch):
    """A caller with no instance of the declaring class keeps the static boundary."""
    monkeypatch.setattr(unused_arguments, "self_receiver", lambda *args: None)


def test_dead_receiver_names_the_current_instance(tmp_path):
    request, pin = unused_call(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run)
    caller = ledger(run)[0]
    assert caller["closure"] == "closed" and "unread-self-receiver" in caller["features"]
    assert caller["callBindings"][0]["unusedArguments"] == [0]
    assert "this.Identity_M1(@delta)" in (run / caller["source"]).read_text()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn and .NET")
@pytest.mark.parametrize("observe", [False, True])
def test_dead_receiver_body_call_matches_the_native_null_receiver(tmp_path, observe):
    request, pin = unused_call(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run)
    steps = [dict(method=0, receiver="self", args=[bits]) for bits in ("80000000", "1", "0")]
    sequence = dict(objects={"self": dict(typeIndex=0, fields={"0": "0"})}, steps=steps)
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[sequence]) | ({"observeCallees": [1]} if observe else {})))
    out = tmp_path / "verified"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    first = ledger_like(out / "arm64.jsonl")[0]
    assert first["result"] == "80000000"
    if observe:
        # The recorder never compares a register that the body cannot read.
        assert first["boundary"] == [{"callee": "MethodDef_1", "args": ["unobservable", "80000000"]}]


def test_only_open_product_can_omit_the_dead_receiver(tmp_path, monkeypatch):
    without_self(monkeypatch)
    request, pin = unused_call(tmp_path)
    recover(request, pin, tmp_path / "strict")
    assert ledger(tmp_path / "strict")[0]["status"] == "unsupported"
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    caller = ledger(run)[0]
    assert caller["openCallees"] == [{"methodIndex": 1, "withoutReceiver": True}]
    assert "WithoutReceiverMethodDef_1(@delta)" in (run / caller["source"]).read_text()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn and .NET")
def test_unused_receiver_keeps_argument_register_and_throw(tmp_path, monkeypatch):
    without_self(monkeypatch)
    request, pin = unused_call(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    key = "WithoutReceiverMethodDef_1"
    steps = [dict(method=0, receiver="self", args=[bits], boundaryOutcomes={key: [outcome]})
             for bits, outcome in [("80000000", {"return": "3"}), ("1", {"exception": "InvalidOperationException"}), ("0", {})]]
    sequence = dict(objects={"self": dict(typeIndex=0, fields={"0": "0"})}, steps=steps)
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[sequence])))
    out = tmp_path / "verified"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    first, second, _ = ledger_like(out / "arm64.jsonl")
    assert first["boundary"] == [{"callee": key, "args": ["80000000"]}]
    assert first["result"] == "3"
    assert second["exception"] == "InvalidOperationException"
