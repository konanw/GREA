import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotnet_sdk import require_sdk
from grea.common import GreaError
from grea.host.provider_tools import resolve
from grea.recovery.sources.compiled import ParseError
from grea.recovery.unity.unity_code_candidate import prepare_candidate
from grea.recovery.unity.unity_code_sources import inspect


FIXTURE = """namespace GreaRecoveryFixture.Economy {
    public static class PriceMath {
        public static int AddNonNegative(int left, int right) {
            var sum = left + right;
            if (sum < 0) return 0;
            return sum;
        }
    }
    public sealed class OrderCalculator {
        public int Sum(int[] quantities) {
            if (quantities == null) return 0;
            var total = 0;
            for (var i = 0; i < quantities.Length; i++) {
                total = PriceMath.AddNonNegative(total, quantities[i]);
            }
            return total;
        }
        public bool CanAfford(int total, int balance) => total <= balance;
    }
    public interface IOrderRule {
        bool Allow(int value);
    }
}
"""


def ilspy():
    """`grea system run-tool` installs ILSpy on first use; the tests do not download it themselves."""
    try:
        return resolve("ilspy", install=False)
    except GreaError:
        raise unittest.SkipTest("ILSpy is not installed")


class UnityCodeCandidateTests(unittest.TestCase):
    def _compile_fixture(self, root: Path) -> tuple[Path, str]:
        source = root / "OrderModule.cs"
        assembly = root / "OrderModule.dll"
        source.write_text(FIXTURE, encoding="utf-8")
        require_sdk().compile(assembly, source, target="library")
        return assembly, hashlib.sha256(assembly.read_bytes()).hexdigest()

    def test_exact_report_generates_isolated_csharp_and_target_compiles_and_behaves_as_expected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            assembly, source_hash = self._compile_fixture(root)
            source_result = inspect(assembly, root / "source-report", expected_sha256=source_hash,
                                    family="mono", provider=ilspy())
            source_report = Path(source_result["report"])
            report_hash = hashlib.sha256(source_report.read_bytes()).hexdigest()
            body_method_ids = [row["methodId"] for row in json.loads(source_report.read_text(encoding="utf-8"))["methods"]
                               if row["name"] in {"Sum", "CanAfford", "AddNonNegative"}]
            result = prepare_candidate(source_report, root / "candidate", expected_report_sha256=report_hash,
                                       method_ids=body_method_ids)
            report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "draft_closed")
            self.assertFalse(report["sourceCodeExecuted"])
            self.assertFalse(report["originalAssemblyExecuted"])
            self.assertEqual(report["implementedMethods"], 0)
            self.assertTrue(report["closure"]["closedForObservedCalls"])
            self.assertTrue(report["closure"]["allMethodsHaveBodies"])
            source_files = [str(root / "candidate" / row["candidatePath"]) for row in report["candidateFiles"]]
            self.assertEqual(len(source_files), 2)

            target = root / "candidate-built.dll"
            require_sdk().compile(target, *source_files, target="library")

            harness = root / "BehaviorCheck.cs"
            harness.write_text("""using GreaRecoveryFixture.Economy;
class BehaviorCheck {
    static int Main() {
        var calculator = new OrderCalculator();
        if (calculator.Sum(new[] { 1, 2, 3 }) != 6) return 1;
        if (calculator.Sum(null) != 0) return 2;
        if (!calculator.CanAfford(6, 6) || calculator.CanAfford(7, 6)) return 3;
        if (PriceMath.AddNonNegative(-2, 1) != 0) return 4;
        return 0;
    }
}
""", encoding="utf-8")
            harness_dll = root / "BehaviorCheck.dll"
            require_sdk().compile(harness_dll, harness, references=[target])
            require_sdk().run(harness_dll)  # Exits with the number of the first difference.

    def test_report_hash_is_required_and_metadata_only_methods_stay_drafts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            assembly, source_hash = self._compile_fixture(root)
            result = inspect(assembly, root / "source-report", expected_sha256=source_hash,
                             family="mono", provider=ilspy())
            report_path = Path(result["report"])
            with self.assertRaisesRegex(ParseError, "UNITY_CANDIDATE_REPORT_HASH"):
                prepare_candidate(report_path, root / "wrong-report-hash", expected_report_sha256="0" * 64)
            report_hash = hashlib.sha256(report_path.read_bytes()).hexdigest()
            source_report_doc = json.loads(report_path.read_text(encoding="utf-8"))
            source_row = next(row for row in source_report_doc["outputs"] if row.get("role") == "decompiled-source")
            source_path = report_path.parent / source_row["path"]
            exact_source = source_path.read_bytes()
            source_path.write_bytes(exact_source + b"// altered after decompilation\n")
            with self.assertRaisesRegex(ParseError, "UNITY_CANDIDATE_INPUT_CHANGED"):
                prepare_candidate(report_path, root / "changed-decompiler-source", expected_report_sha256=report_hash)
            source_path.write_bytes(exact_source)
            candidate = prepare_candidate(report_path, root / "incomplete-candidate", expected_report_sha256=report_hash)
            candidate_doc = json.loads(Path(candidate["report"]).read_text(encoding="utf-8"))
            self.assertEqual(candidate["status"], "draft_incomplete")
            self.assertGreater(len(candidate_doc["closure"]["methodsWithoutBodies"]), 0)
            self.assertEqual(candidate_doc["implementedMethods"], 0)

    def test_provider_is_explicit_or_configured_and_never_guessed_from_adjacent_checkout(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            assembly, source_hash = self._compile_fixture(root)
            with patch.dict("os.environ", {"GREA_RECOVERY_ILSPY_PROVIDER": ""}):
                with self.assertRaisesRegex(ParseError, "UNITY_CODE_PROVIDER_REQUIRED"):
                    inspect(assembly, root / "no-provider", expected_sha256=source_hash, family="mono", provider=None)


if __name__ == "__main__":
    unittest.main()
