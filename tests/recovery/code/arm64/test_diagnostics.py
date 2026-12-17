"""First blockers and repair estimates over synthetic AArch64 methods and ledgers."""

import gzip
import hashlib
import json
from types import SimpleNamespace

import pytest

from grea.commands.interface import route
from grea.recovery.code.arm64.corpus import annotate_closure, closed_methods, scan
from grea.recovery.code.arm64.diagnostics import DiagnosticLowerer, blocker
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.report import report

from .test_methods import Layout, definition


def test_first_blocker_uses_lowerer_order_and_visits_independent_sibling():
    layout = Layout()
    layout.assembly, layout.names = ["Fixture"], [("", "Example")]
    layout.methods = [dict(definition(idx=i), token=f"0x0600000{i+1}") for i in range(6)]
    layout.methods[5]["returnTypeIndex"] = None

    def kind(index):
        if index is None:
            raise Gap("unsupported registered signature type")
        return index

    layout.kind = layout.signature_kind = kind
    # The branch at 0x1004 visits SVC first. UDF blocks the sibling at
    # a lower RVA; BR behind UDF has no proven input state.
    image = bytes.fromhex("1f000071 80000054 00000000 00001fd6 c0035fd6 010000d4")
    image += bytes.fromhex("c0035fd6 00000000 00000000 ffffffff c0035fd6")
    layout.method_address = lambda method: [0x1000, 0x1018, 0x101c, 0, 0x1024, 0x1028][method["index"]]
    elf = SimpleNamespace(data=image, extents={0x1000: (0, 24), 0x1018: (24, 4),
                                               0x101c: (28, 6), 0x1024: (36, 4), 0x1028: (40, 4)})
    rows, candidates, _ = scan(layout, elf, {"Fixture"}, None)
    first = rows[0]["firstBlocker"]
    assert rows[0]["status"] == "unsupported"
    assert rows[0]["reason"] == first["reason"] == "instruction svc"
    assert (first["rva"], first["mnemonic"], first["pattern"]) == (0x1014, "svc", "svc #imm")
    assert [(b["reasonCode"], b["rva"], b["pattern"]) for b in rows[0]["additionalBlockers"]] == [
        ("instruction.udf", 0x1008, "udf #imm"),
    ]
    assert rows[1]["status"] == "generated"
    assert set(candidates) == {1}
    assert rows[2]["firstBlocker"]["stage"] == "method-extent"
    assert rows[3]["firstBlocker"]["reasonCode"] == "no-direct-body"
    assert rows[4]["firstBlocker"] == blocker("incomplete ARM64 decode", "decode", rva=0x1024)
    assert rows[5]["firstBlocker"] == blocker("unsupported registered signature type", "signature")


def test_rejected_loop_reports_the_instruction_that_failed():
    code = [(0x1000, "nop", ""), (0x1004, "mov", "w1, w2"),
            (0x1008, "cbnz", "w0, #0x1000"), (0x100c, "ret", "")]
    lower = DiagnosticLowerer(Layout(), 0, definition(), code, {}, (), null_helper=lambda _: False)
    assert lower.lower() == []
    assert lower.blockers == [blocker("unbound register", "instruction", code[1])]


def test_closure_first_blocker_uses_actual_call_order():
    layout = Layout()
    layout.assembly, layout.names = ["Fixture"], [("", "Example")]
    layout.methods = [dict(definition(idx=i), token=f"0x0600000{i+1}") for i in range(3)]
    layout.method_address = lambda method: [0x1000, 0x2000, 0x3000][method["index"]]
    # stp; bl 0x3000; bl 0x2000; ldp; ret. Both callee bodies fail.
    image = bytes.fromhex("fd7bbfa9 ff070094 fe030094 fd7bc1a8 c0035fd6 010000d4 010000d4")
    elf = SimpleNamespace(data=image, extents={0x1000: (0, 20), 0x2000: (20, 4), 0x3000: (24, 4)})
    rows, candidates, sites = scan(layout, elf, {"Fixture"}, None)
    annotate_closure(rows[0], candidates, closed_methods(candidates), sites)
    assert rows[0]["status"] == "unsupported"
    assert rows[0]["missingCallee"] == 1  # Original closure witness remains compatible.
    assert rows[0]["firstBlocker"] == blocker("callee outside generated closure", "closure",
                                               (0x1004, "bl", "#0x3000"), callee=2)
    assert rows[0]["additionalBlockers"][0]["calleeMethodIndex"] == 1
    assert rows[0]["observedCallees"] == [1, 2]
    assert "callees" not in rows[0]


def row(index, status="unsupported", first=None, extra=(), callees=()):
    result = dict(methodIndex=index, assembly="Fixture", typeIndex=0, token=f"0x{0x06000001 + index:x}", status=status)
    if first is not None:
        result.update(firstBlocker=first, reason=first["reason"], additionalBlockers=list(extra))
    if callees:
        result["observedCallees"] = callees
    return result


def write_run(path, rows, binary="1"):
    path.mkdir()
    ledger = path / "methods.jsonl"
    ledger.write_text("".join(f"{json.dumps(item)}\n" for item in rows))
    receipt = dict(profile="il2cpp-arm64-v29", selectedMethods=len(rows), blockerDiagnosticsVersion=1,
                   binarySha256=binary*64, metadataSha256="2"*64, methodsLedger=ledger.name,
                   methodsLedgerSha256=hashlib.sha256(ledger.read_bytes()).hexdigest())
    (path / "recovery.json").write_text(json.dumps(receipt))
    return path


def test_report_cli_compares_legacy_gzip_and_propagates_repair_sets(tmp_path, capsys):
    svc = blocker("instruction svc", "instruction", (0x1000, "svc", "#0"))
    jump = blocker("loop or backward branch", "instruction", (0x1004, "b", "#0x1000"))
    closure = blocker("callee outside generated closure", "closure", (0x2000, "bl", "#0x1000"), callee=0)
    rows = [
        row(0, first=svc, extra=[jump], callees=[1]),
        row(1, first=closure, callees=[0, 2]),
        row(2, first=svc),
        row(3, "generated"),
        row(4, first=svc, callees=[99]),
        row(5, first=closure, callees=[2]),
    ]
    after = write_run(tmp_path / "run", rows)
    before = tmp_path / "legacy.jsonl.gz"
    with gzip.open(before, "wt", encoding="utf-8") as file:
        for i in range(len(rows)):
            old = row(i)
            if i == 4:
                old["reason"] = "unbound register"
            file.write(json.dumps(old) + "\n")
    output = tmp_path / "report"
    assert route(["code", "recover-arm64-report", "--baseline", str(before), "--run", str(after),
                  "--output", str(output)]) == 0
    assert json.loads(capsys.readouterr().out)["exit_code"] == 0
    result = json.loads((output / "diagnostics.json").read_text())
    assert result["baseline"]["firstBlockers"]["legacyMissingReason"] == 5
    assert result["baseline"]["repairEstimates"] is None
    assert result["run"]["firstBlockers"]["byMnemonic"] == {"bl": 2, "svc": 3}
    assert result["run"]["byAssembly"]["Fixture"]["firstBlockersByReason"]["instruction.svc"] == 3
    estimate = result["run"]["repairEstimates"]
    assert estimate["estimatedGeneratedIfFixedAlone"] == {"instruction.svc": 2}
    assert estimate["unknownOrUnavailableMethods"] == 1
    assert estimate["observedMinimalRepairSets"] == [
        {"reasonCodes": ["instruction.svc"], "methods": 2},
        {"reasonCodes": ["instruction.svc", "loop-or-backward-branch"], "methods": 2},
        {"reasonCodes": ["dependency-outside-selection", "instruction.svc"], "methods": 1},
    ]
    assert result["comparison"]["newlyGeneratedMethods"] == 1
    assert not result["comparison"]["sourceHashesVerified"]
    assert {"from": {"status": "unsupported", "reasonCode": "legacy-reason-missing"},
            "to": {"status": "generated", "reasonCode": None}, "methods": 1} in result["comparison"]["reasonMigrations"]
    assert {"from": {"status": "unsupported", "reasonCode": "unbound-register"},
            "to": {"status": "unsupported", "reasonCode": "instruction.svc"},
            "methods": 1} in result["comparison"]["reasonMigrations"]


def test_report_checks_run_identity_and_receipt_before_creating_output(tmp_path):
    after = write_run(tmp_path / "run", [row(0, "generated")])
    baseline = write_run(tmp_path / "before", [row(0, "generated")], binary="3")
    target = tmp_path / "report"
    with pytest.raises(ValueError, match="source identities differ"):
        report(after, target, baseline)
    (after / "methods.jsonl").write_text("")
    with pytest.raises(ValueError, match="ledger SHA-256 differs"):
        report(after, target)
    assert not target.exists()


def test_continued_scan_suppresses_missing_state_and_visits_forward_successors():
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

    from grea.recovery.code.arm64.blocker_scan import BlockerScan

    # ADC clobbers w1, CBZ uses it, ADC is on fall-through, and MOV uses w1
    # again on the taken branch. Both paths reach an independently unsupported SBC.
    data = bytes.fromhex("0100001a 61000034 0200001a 02000014 e003012a 0000005a c0035fd6")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    decoded = list(decoder.disasm(data, 0x1000))
    code = [(inst.address, inst.mnemonic, inst.op_str) for inst in decoded]
    args = Layout(), 0, definition(), code, {}, ()
    first = DiagnosticLowerer(*args)
    first.lower()
    assert [site["rva"] for site in first.blockers] == [0x1000]
    continued = BlockerScan(*args, decoded=decoded)
    continued.collect()
    assert {site["rva"] for site in continued.blockers} == {0x1000, 0x1008, 0x1014}
    assert "unproven-state-after-blocker" in continued.limits


def test_nested_leaf_rejection_uses_the_callers_blocker_and_checkpoint():
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

    from grea.recovery.code.arm64.blocker_scan import BlockerScan
    from grea.recovery.code.arm64.lowering import Lowerer

    layout, method = Layout(), definition()
    leaf = [(0x3000, "nop", ""), (0x3004, "nop", ""), (0x3008, "svc", "#0")]
    bindings = SimpleNamespace(emit=lambda *_: Lowerer(layout, 0, method, leaf, {}, ()).lower())
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    decoded = list(decoder.disasm(bytes.fromhex("00040094 c0035fd6"), 0x1000))
    code = [(inst.address, inst.mnemonic, inst.op_str) for inst in decoded]
    args = layout, 0, method, code, {}, (), bindings
    expected = blocker("instruction svc", "instruction", code[0])

    primary = DiagnosticLowerer(*args)
    primary.lower()
    assert primary.blockers == [expected]

    continued = BlockerScan(*args, decoded=decoded)
    continued.collect()
    assert continued.blockers == [expected]
    assert "unresolved-call-effects" in continued.limits


def test_report_emits_per_method_continued_reasons_and_rankings(tmp_path):
    local = blocker("instruction udiv", "instruction", (0x1000, "udiv", "w0, w0, w0"))
    continued = blocker("instruction madd", "instruction", (0x1004, "madd", "w0, w0, w0, w0"))
    closure = blocker("callee outside generated closure", "closure", callee=0)
    run = write_run(tmp_path / "run", [
        row(0, first=local) | {"continuedBlockers": [continued], "blockerScanLimits": ["unproven-state-after-blocker"]},
        row(1, first=closure, callees=[0]),
        row(2, first=continued),
        row(3, "generated"),
        row(4, first=local, extra=[continued]),
    ])
    receipt = run / "recovery.json"
    receipt.write_text(json.dumps(json.loads(receipt.read_text()) | {"blockerScanVersion": 1}))
    out = tmp_path / "profile"
    report(run, out)
    profile = json.loads((out / "diagnostics.json").read_text())["run"]["blockerProfile"]
    methods = [json.loads(line) for line in (out / profile["ledger"]).read_text().splitlines()]
    pair = ["instruction.madd", "instruction.udiv"]
    assert methods[1] == dict(methodIndex=1, status="unsupported", reasonCodes=pair,
                              scanLimits=["unproven-state-after-blocker"])
    assert methods[3]["reasonCodes"] == []
    assert profile["observedSingleReason"] == {"instruction.madd": 1}
    assert profile["observedTwoReasonCombinations"] == [{"reasonCodes": pair, "methods": 3}]
    assert profile["twoReasonCombinationsWithoutRecordedLimits"] == [{"reasonCodes": pair, "methods": 1}]
    assert profile["topCombinations"][0] == {"reasonCodes": pair, "methods": 3}
    assert profile["methodsWithoutRecordedLimits"] == 2


def _scan_flags(hex_code):
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

    from grea.recovery.code.arm64.blocker_scan import BlockerScan

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    decoded = list(decoder.disasm(bytes.fromhex(hex_code + " c0035fd6"), 0x1000))
    code = [(inst.address, inst.mnemonic, inst.op_str) for inst in decoded]
    scan = BlockerScan(Layout(), 0, definition(), code, {}, (), decoded=decoded)
    scan.collect()
    return scan


def test_failed_comparison_chain_only_explains_its_own_dependent_reads():
    # ADC is unsupported. CMP on the missing w1 feeds CCMP and CSET, and
    # the invalidated CSET destination must not become a known return value.
    scan = _scan_flags("0100001a 3f000071 24a8407a e0179f1a")
    assert [site["mnemonic"] for site in scan.blockers] == ["adc"]
    assert {"unproven-comparison-inputs", "unproven-state-after-blocker"} <= scan.limits
    # A call kills NZCV even if a rejected producer precedes it.
    call = _scan_flags("0100001a 3f000071 00040094 e0179f1a")
    assert any(site["reasonCode"] == "unbound-conditional-select-flags" for site in call.blockers)
    assert "unproven-comparison-inputs" not in call.limits


def test_failed_flags_must_have_the_same_producer_on_every_edge():
    # ADC / CMP / CBZ / NOP or FCMP / CSET. Only the NOP preserves the unique CMP.
    same = _scan_flags("0100001a 3f000071 40000034 1f2003d5 e0179f1a")
    assert [site["mnemonic"] for site in same.blockers] == ["adc"]
    assert "unproven-comparison-inputs" in same.limits
    mixed = _scan_flags("0100001a 3f000071 40000034 0820201e e0179f1a")
    assert any(site["mnemonic"] == "cset" for site in mixed.blockers)
    assert "unproven-comparison-inputs" not in mixed.limits


def test_forward_probe_joins_keep_independent_failures_without_expanding_diamonds():
    # Rejected ADC, then repeated CBZ / ADD diamonds, then unsupported SBC.
    scan = _scan_flags("0100001a " + "40000034 00040011 " * 24 + "0000005a")
    assert [site["mnemonic"] for site in scan.blockers] == ["adc", "sbc"]
    assert scan.steps == len(scan.code)
    assert not {"branch-depth", "control-flow-expansion-limit"} & scan.limits


def test_probe_keeps_distinct_flags_when_a_join_uses_them():
    # ADC fails. Only one successor defines NZCV. Both reach CSET.
    scan = _scan_flags("0100001a 40000034 1f000071 e0179f1a")
    assert [site["mnemonic"] for site in scan.blockers] == ["adc", "cset"]
