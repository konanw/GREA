"""Native all-path proofs, including implicit reads at other calls and exits."""

import json
import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.image import RuntimeFunctions
from grea.recovery.code.arm64.unused_arguments import UnusedArguments
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, make_run, metadata_fixture
from .test_open_boundary import ledger, ledger_like


def proof(code, *, nested=(), exceptions=(), count=2):
    def method(n):
        return dict(flags=16, implementationFlags=0, genericContainerIndex=-1,
                    declaringType=0, parameterCount=n, returnTypeIndex="int")

    bodies = {0x100: code, 0x200: nested}
    layout = SimpleNamespace(types=[dict(genericContainerIndex=-1)], elf=SimpleNamespace(exception_tables=exceptions),
                             parameters=lambda m, _: [("int", "p")] * m["parameterCount"],
                             signature_kind=lambda k: k, scalar=lambda k: k, is_ref=lambda k: False)
    runtime = SimpleNamespace(instructions=lambda addr, limit: bodies.get(addr), destination=RuntimeFunctions.destination)
    return UnusedArguments(layout, {0x100: method(2), 0x200: method(count)}, runtime)


RET = ("ret", "")
ZERO = ("mov", "w1, wzr")


@pytest.mark.parametrize("read", [
    ("cmp", "x1, x0"), ("ldr", "w1, [x1]"), ("ldp", "x1, x2, [x1]"),
    ("movk", "w1, #1"), ("str", "w1, [sp]"), ("add", "w1, w1, #1"),
    ("cbnz", "w1, #0x10c"), ("blr", "x8"), ("svc", "#0"),
])
def test_a_single_read_or_unknown_successor_blocks_default(read):
    code = [("cbz", "x0, #0x108"), ZERO, read, RET]
    assert not proof(code).proven(0x100, 1)


def test_full_w_write_kills_x_and_all_live_paths_must_be_proven():
    code = [("cbz", "x0, #0x10c"), ZERO, ("str", "x1, [sp]"), RET]
    assert proof(code).proven(0x100, 1)
    assert not proof(code, exceptions={0x100}).proven(0x100, 1)
    assert not proof([RET]).proven(0x100, 0)  # implicit result
    assert not proof([("cbz", "x0, #0x108"), ZERO]).proven(0x100, 1)
    assert proof([("cbnz", "x0, #0x100"), RET]).proven(0x100, 1)


def test_nested_argument_context_and_post_call_reads_are_not_clobbers():
    call = ("bl", "#0x200")
    assert proof([call, RET], count=0).proven(0x100, 1)
    assert not proof([call, RET], count=1).proven(0x100, 1)  # MethodInfo
    assert not proof([call, RET], nested=[("mov", "w0, w1"), RET]).proven(0x100, 1)
    assert proof([call, RET], nested=[ZERO, RET]).proven(0x100, 1)
    assert not proof([call, ("mov", "w0, w1"), RET], nested=[RET]).proven(0x100, 1)
    assert not proof([call, RET], nested=[call, RET]).proven(0x100, 1)


def default_request(tmp_path, first, *, instance=False, floating=False, loop=False):
    binary = bytearray(elf_fixture())
    struct.pack_into("<5I", binary, 0x1100, *([0xd503201f] * 4), 0x14000004)
    if instance:
        struct.pack_into("<I", binary, 0x1100, 0x52800061)  # MOV W1,#3
    if loop:
        # No incoming W0. The callee must ignore it on all three trips.
        struct.pack_into("<7I", binary, 0x1100, 0xa9bf7bf3, 0x52800073, 0x94000006,
                         0x71000673, 0x54ffffc1, 0xa8c17bf3, 0xd65f03c0)
        struct.pack_into("<I", binary, 0x2700 + 20 + 12, 28)
    struct.pack_into("<2I", binary, 0x1120, first, 0xd65f03c0)
    struct.pack_into("<I", binary, 0x2700 + 20 + 17 + 12, 8)
    request, _ = make_run(tmp_path, binary)
    raw = bytearray(metadata_fixture())
    start, _ = struct.unpack_from("<II", raw, 8 + 5 * 8)
    struct.pack_into("<4H", raw, start + 24, 16, 0, 0, 0)
    struct.pack_into("<i", raw, start + 32 + 8, 0)
    if instance:
        struct.pack_into("<H", raw, start + 32 + 24, 0)
    start, _ = struct.unpack_from("<II", raw, 8 + 10 * 8)
    struct.pack_into("<i", raw, start + 12 + 8, int(floating))
    (tmp_path / "metadata.dat").write_bytes(raw)
    spec = json.loads(request.read_text())
    spec["methodIndices"] = [0]
    spec["metadata"]["sha256"] = sha(raw)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("first, allowed", [(0x528000e0, True), (0x11000400, False)])
def test_missing_input_needs_a_full_definition_before_any_read(tmp_path, first, allowed):
    request, pin = default_request(tmp_path, first)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    caller, = ledger(run)
    if allowed:
        assert caller["callBindings"][0]["unusedArguments"] == [0]
        assert "Identity_M1(default)" in (run / caller["source"]).read_text()
    else:
        assert caller["reason"] == "unbound register"


@pytest.mark.parametrize("first, allowed", [(0x528000e0, True), (0x11000400, False)])
def test_loop_implicit_input_requires_a_dead_argument_proof(tmp_path, first, allowed):
    request, pin = default_request(tmp_path, first, loop=True)
    run = tmp_path / "loop"
    recover(request, pin, run, closure="open")
    caller, = ledger(run)
    if not allowed:
        assert caller["reason"] == "unproven loop-carried register"
        return
    assert {"structured-loop", "unused-call-argument"} <= set(caller["features"])
    assert caller["callBindings"][0]["unusedArguments"] == [0]
    if os.environ.get("GREA_TEST_ARM64_HOST") == "1":
        suite = tmp_path / "loop.json"
        outcomes = [{"return": bits} for bits in ("7", "ffffffff", "42")]
        steps = [dict(method=0, args=[], boundaryOutcomes={"MethodDef_1": outcomes[i:] + outcomes[:i]})
                 for i in range(3)]
        suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
        result = verify(request, pin, run, tmp_path / "check", suite=suite,
                        expected_suite=sha(suite.read_bytes()), boundary=True)
        assert result["status"] == "matched" and result["boundaryCalls"] == 9


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("instance,floating", [(False, False), (True, False), (False, True)])
def test_boundary_records_non_observation_and_keeps_the_outcome(tmp_path, instance, floating):
    request, pin = default_request(tmp_path, 0x528000e0, instance=instance, floating=floating)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    key = "UnusedReceiverMethodDef_1" if instance else "MethodDef_1"
    steps = [dict(method=0, args=[], boundaryOutcomes={key: [outcome]})
             for outcome in ({"return": "7"}, {"return": "ffffffff"}, {"exception": "IOException"})]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "check"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched"
    rows = ledger_like(out / "arm64.jsonl")
    expected = ["unobservable", "3"] if instance else ["unobservable"]
    assert [row["boundary"][0]["args"] for row in rows] == [expected] * 3
    assert [row["result"] for row in rows] == ["7", "ffffffff", None]
    assert rows[-1]["exception"] == "IOException"


def test_only_open_mode_can_call_an_instance_without_a_receiver(tmp_path):
    request, pin = default_request(tmp_path, 0x528000e0, instance=True)
    strict, opened = tmp_path / "strict", tmp_path / "opened"
    recover(request, pin, strict)
    assert ledger(strict)[0]["reason"] == "unbound register"
    recover(request, pin, opened, closure="open")
    caller, = ledger(opened)
    assert caller["openCallees"] == [dict(methodIndex=1, unusedReceiver=True)]
    assert "OpenCalls.UnusedReceiverMethodDef_1(default," in (opened / caller["source"]).read_text()


def test_partial_x_reference_requires_all_path_non_observation():
    from grea.recovery.code.arm64.lowering import Value
    from grea.recovery.code.arm64.unused_arguments import default_argument

    lower = SimpleNamespace(layout=SimpleNamespace(is_ref=lambda kind: kind == "object"),
                            receivers=SimpleNamespace(unused=proof([ZERO, RET])))
    regs = {"g1": Value("uint", "@arg", 32, high_unknown=True)}
    assert default_argument(lower, 0x100, "object", "x1", regs)
    assert not default_argument(lower, 0x100, "int", "w1", regs)
    assert not default_argument(lower, 0x100, "long", "x1", regs)
    lower.receivers.unused = proof([("cbz", "x0, #0x108"), ZERO, ("ldr", "w1, [x1]"), RET])
    assert not default_argument(lower, 0x100, "object", "x1", regs)


def test_hidden_method_info_position_is_separate_from_explicit_arguments():
    for code, valid in [([ZERO, RET], True), ([("cbz", "x0, #0x108"), ZERO, ("cmp", "w1, #0"), RET], False),
                        ([("bl", "#0x200"), RET], False), ([("ldr", "x0, [x1]"), RET], False)]:
        unused = proof(code, count=1)
        unused.targets[0x100]["parameterCount"] = 1
        assert unused.unused_method_info(0x100, 1) is valid
        assert not unused.unused_method_info(0x100, 0)
        assert not unused.proven(0x100, 1)


def test_landing_pad_is_an_extra_live_successor():
    def with_handler(handler):
        check = proof([("bl", "#0x200"), ZERO, RET, handler, RET], count=0)
        # LSDA: call at +0, size 4, landing pad +12.
        check.layout.elf = SimpleNamespace(exception_tables={0x100: 1}, offset=lambda addr, size: 0,
                                           data=bytes.fromhex("ff9c06010400040c00") + bytes(16))
        return check

    assert with_handler(ZERO).proven(0x100, 1)
    assert not with_handler(("mov", "w0, w1")).proven(0x100, 1)
    broken = with_handler(ZERO)
    broken.layout.elf.data = bytes(20)
    assert not broken.proven(0x100, 1)


@pytest.mark.parametrize("code,allowed", [
    ([("fmov", "s0, w1"), ("str", "q0, [sp]")], True),
    ([("mov", "v0.s[1], w1"), ("str", "q0, [sp]")], False),
    ([("fadd", "s0, s0, s1")], False),
    ([("fmov", "x1, d0")], False),
    ([("mov", "w1, v0.s[0]")], False),
    ([("cbz", "w0, #0x108"), ("fmov", "d0, xzr"), ("fcmp", "s0, s2")], False),
])
def test_floating_argument_checks_the_whole_register_bank(code, allowed):
    check = proof([*code, RET])
    check.layout.parameters = lambda m, resolve: [("float", "v")]
    assert check.proven(0x100, 0, bank="v") is allowed
    assert not check.proven(0x100, 0)


def test_stack_argument_uses_the_incoming_sp_and_rejects_aliases():
    def unread(op, args):
        check = proof([("sub", "sp, sp, #0x10"), (op, args), ("add", "sp, sp, #0x10"), RET])
        check.targets[0x100]["parameterCount"] = 10
        return check.proven(0x100, 8, bank="stack")

    assert unread("ldr", "x0, [sp, #0x10]")
    assert not unread("ldr", "w0, [sp, #0x1c]")
    assert not unread("ldp", "x1, x2, [sp, #0x10]")
    assert not unread("mov", "x9, sp")
    assert not unread("bl", "#0x200")


def test_forwarded_hidden_context_and_tail_result_require_nested_body():
    call = ("bl", "#0x200")
    assert proof([call, RET], count=1, nested=[ZERO, RET]).proven(0x100, 1)
    assert not proof([call, RET], count=1, nested=[("ldr", "w1, [x1]"), RET]).proven(0x100, 1)
    tail = ("b", "#0x200")
    assert proof([tail], nested=[("mov", "w0, #4"), RET]).proven(0x100, 0)
    assert not proof([tail], nested=[RET]).proven(0x100, 0)
    assert not proof([tail], nested=[("b", "#0x100")]).proven(0x100, 0)
    assert not proof([RET], nested=[RET], count=8).unused_method_info(0x200, 8)


def test_shared_bounds_include_hidden_context_and_do_not_kill_live_values(monkeypatch):
    from grea.recovery.code.arm64.shared_calls import SharedCalls, SharedSignature

    call = ("bl", "#0x300")

    def check(code, signatures):
        unused = proof(code)
        unused.runtime.role = lambda _: None
        unused.layout.globals = SimpleNamespace(runtime=SimpleNamespace(entry=lambda _: False))
        unused.layout.signature_registration = SimpleNamespace(bodies={0x300: list(enumerate(signatures))})
        monkeypatch.setattr(SharedCalls, "signature", lambda self, target, spec: signatures[spec])
        return unused.proven(0x100, 1)

    monkeypatch.setattr("grea.recovery.code.arm64.runtime_class_init.is_init_wrapper", lambda *_: False)
    empty = SharedSignature(None, (), "int")
    assert check([call, RET], [empty])
    assert not check([call, RET], [empty, None])
    assert not check([call, RET], [empty, SharedSignature(None, ("int",), "int")])
    assert not check([call, ("mov", "w0, w1"), RET], [empty])


def test_dead_explicit_parameter_after_omitted_receiver(tmp_path):
    request, _ = default_request(tmp_path, 0x528000e0, instance=True)
    spec = json.loads(request.read_text())
    path = request.parent / spec["binary"]["path"]
    binary = bytearray(path.read_bytes())
    struct.pack_into("<I", binary, 0x1100, 0xaa1f03e0)  # x0 is null, w1 has no definition.
    path.write_bytes(binary)
    spec["binary"]["sha256"] = sha(binary)
    request.write_text(json.dumps(spec))
    pin = sha(request.read_bytes())
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    caller, = ledger(run)
    call, = caller["callBindings"]
    assert call["dispatch"] == "open-without-receiver" and call["unusedArguments"] == [0]
    if os.environ.get("GREA_TEST_ARM64_HOST") == "1":
        suite = tmp_path / "suite.json"
        steps = [dict(method=0, args=[], boundaryOutcomes={call["openBoundary"]: [outcome]})
                 for outcome in ({"return": "7"}, {"return": "ffffffff"}, {"exception": "IOException"})]
        suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
        out = tmp_path / "diff"
        result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
        assert result["status"] == "matched"
        rows = ledger_like(out / "arm64.jsonl")
        assert [row["boundary"][0]["args"] for row in rows] == [["unobservable"]] * 3
        assert [row["result"] for row in rows] == ["7", "ffffffff", None]
        assert rows[-1]["exception"] == "IOException"
